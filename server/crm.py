"""Мини-CRM: отметки активности игрока (user_days), связь и версия клиента (devices.last_seen/version), источник
регистрации и обезличенный счёт гостей сайта.

Гость: ключ визита — sha256(соль_дня + адрес + User-Agent)[:16]. Соль случайная, одна на сутки UTC (kv
visit_salt: переживает перезапуск — площадка засыпает после 30 мин тишины), при смене суток заменяется новой; сырые
строки visits прошлых суток сворачиваются в traffic_daily и удаляются (первым хитом новых суток или ночной задачей) —
ключ живёт не дольше ~48 ч, адрес и User-Agent не пишутся никуда. В ночную копию базы ни visits, ни соль не идут
(backup.make). DNT: 1 / Sec-GPC: 1, боты и запросы с cookie сессии (это игрок, не гость) не считаются.

Горячий путь: визит — одна запись (UPSERT в visits), соль берётся из памяти; отметка игрока и устройства —
запись раз в сутки (устройство — раз в час) на процесс, повтор отсекает множество в памяти."""
import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse

DAY = 86400
KEEP_DAYS = 90
BOT = re.compile(r"bot|crawl|spider|slurp|preview|curl|wget|python|httpclient|okhttp|go-http|java/|headless|"
                 r"monitor|uptime|facebookexternalhit|scan", re.I)
DOMAIN = re.compile(r"^[a-z0-9.-]{1,80}$")
UTM = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
SOURCE = re.compile(r"^(utm:[a-z0-9_.-]{1,40}|ref:[a-z0-9.-]{1,80})$")
INTERNAL = "(internal)"
STATUSES = ("new", "contacted", "active", "tester", "churned")
NOTE_MAX = 2000

_lock = threading.Lock()
_seen = {"day": None, "keys": set()}   # отметки, уже записанные в эти сутки
_salts = {}                            # путь базы -> (день, соль)


def _db_path(db):
    path = getattr(db, "path", None)  # LazyDB знает путь, у sqlite3.Connection спрашиваем базу
    if path is None:
        row = db.execute("PRAGMA database_list").fetchone()
        path = row[2] if row else ""
    return path


def _once(key, now):
    """True, если ключ в эти сутки ещё не встречался (и запоминает его)."""
    day = now // DAY
    with _lock:
        if _seen["day"] != day or len(_seen["keys"]) > 200000:
            _seen["day"], _seen["keys"] = day, set()
        if key in _seen["keys"]:
            return False
        _seen["keys"].add(key)
        return True


def _forget(key):
    with _lock:
        _seen["keys"].discard(key)


def _busy(e):
    """Только «база занята»: остальные OperationalError (нет таблицы или столбца) — настоящая поломка."""
    text = str(e).lower()
    return "locked" in text or "busy" in text


def mark_user(db, user_id, kind, now=None):
    """Отметка «игрок был сегодня на сайте / в клиенте» (kind: site | client): одна запись в сутки."""
    now = int(now if now is not None else time.time())
    key = ("u", _db_path(db), user_id, kind)
    if not _once(key, now):
        return False
    col = "client" if kind == "client" else "site"
    try:
        # имя столбца — из двух констант выше, не из запроса
        db.execute("INSERT INTO user_days(user_id, day, %s) VALUES (?, ?, 1) "
                   "ON CONFLICT(user_id, day) DO UPDATE SET %s=1" % (col, col), (user_id, now // DAY))
    except sqlite3.OperationalError as e:
        if not _busy(e):
            raise  # поломка схемы не должна молча обнулять сводку
        _forget(key)  # база занята дольше busy_timeout: отметка второстепенна, ответ не роняем — повтор потом
        return False
    return True


def version_of(data):
    """Версия клиента из тела запроса, которое клиент уже шлёт (match_end, события статистики), или None."""
    if not isinstance(data, dict):
        return None
    for field in ("client_version", "version", "to"):
        v = data.get(field)
        if type(v) is str and re.fullmatch(r"[0-9A-Za-z.+-]{1,20}", v):
            return v
    return None


def touch_device(db, token_hash, version=None, now=None):
    """devices.last_seen (не чаще раза в час на устройство) и версия клиента (сразу, если сменилась)."""
    now = int(now if now is not None else time.time())
    key = ("d", _db_path(db), token_hash, now // 3600, version)
    if not _once(key, now):
        return False
    try:
        db.execute("UPDATE devices SET last_seen=?, version=COALESCE(?, version) WHERE token_hash=?",
                   (now, version, token_hash))
    except sqlite3.OperationalError as e:
        if not _busy(e):
            raise
        _forget(key)  # база занята: как в mark_user
        return False
    return True


# ---------- гости сайта ----------

def section(path):
    """Раздел каркаса сайта для счёта гостей или None (не страница сайта)."""
    if path in ("/", "/en", "/index.html"):
        return "/"
    if path in ("/terms", "/privacy"):
        return path
    for prefix in ("/u/", "/s/", "/join/"):
        if path.startswith(prefix):
            return prefix.rstrip("/")
    return None


def host_of(url):
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    host = host[4:] if host.startswith("www.") else host
    return host if DOMAIN.fullmatch(host) else ""


def referrer(referer, own_host):
    """Домен источника без пути: '' — прямой заход, INTERNAL — свой сайт."""
    host = host_of(referer or "")
    if host and host == own_host:
        return INTERNAL
    return host


def short_host(host, limit=40):
    """Домен для гостевой статистики: не длиннее limit — левые метки отбрасываются (sub.sub.example.com →
    example.com), одна метка длиннее — ''. Иначе каждый выдуманный длинный поддомен — своя строка навсегда."""
    while len(host) > limit and "." in host:
        host = host.split(".", 1)[1]
    return host if len(host) <= limit else ""


def utm_of(query):
    v = urllib.parse.parse_qs(query or "").get("utm_source", [""])[0]
    return v.lower() if UTM.fullmatch(v) else ""


def source_of(referer, query, own_host):
    """Источник для регистрации: 'utm:<x>', 'ref:<домен>' (внешний) или ''."""
    utm = utm_of(query)
    if utm:
        return "utm:" + utm
    ref = referrer(referer, own_host)
    return "ref:" + ref if ref and ref != INTERNAL else ""


def countable(headers):
    """Считать ли запрос гостем: без DNT/GPC, не бот, без cookie сессии."""
    if headers.get("DNT", "").strip() == "1" or headers.get("Sec-GPC", "").strip() == "1":
        return False
    ua = headers.get("User-Agent", "")
    if not ua or BOT.search(ua):
        return False
    return "sid=" not in headers.get("Cookie", "").replace(" ", "")


def _salt(db, day):
    """(день, соль) текущих суток: из памяти, иначе из kv; новые сутки — новая соль, прошлые сутки свёрнуты и стёрты.
    Соль назад не откатывается: запрос, взявший время до полуночи, а соль — после смены суток, получает текущие
    сутки (иначе kv получил бы соль прошлого дня, следующий хит — ещё одну новую, и уникальные дня удвоились бы)."""
    path = _db_path(db)
    with _lock:
        hit = _salts.get(path)
    if hit and hit[0] >= day:
        return hit
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone()
        stored = json.loads(row[0]) if row else {}
        if type(stored.get("day")) is int and stored["day"] >= day and isinstance(stored.get("salt"), str):
            hit = (stored["day"], stored["salt"])
        else:
            hit = (day, secrets.token_hex(16))
            db.execute("INSERT INTO kv(key, value) VALUES ('visit_salt', ?) ON CONFLICT(key) DO UPDATE SET "
                       "value=excluded.value", (json.dumps({"day": hit[0], "salt": hit[1]}),))
            _rollover(db, day)
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    with _lock:
        cur = _salts.get(path)
        if cur is None or cur[0] <= hit[0]:
            _salts[path] = hit
    return hit


def visit_key(salt, addr, ua):
    return hashlib.sha256(("%s\n%s\n%s" % (salt, addr, ua)).encode("utf-8", "replace")).hexdigest()[:16]


def count_visit(db, sec, addr, ua, referer, query, own_host, now=None):
    """Хит каркаса сайта гостем: одна строка visits на (сутки, ключ, раздел), повторы увеличивают n."""
    now = int(now if now is not None else time.time())
    day, salt = _salt(db, now // DAY)
    db.execute("INSERT INTO visits(day, hash, section, ref, utm, n) VALUES (?, ?, ?, ?, ?, 1) "
               "ON CONFLICT(day, hash, section) DO UPDATE SET n = visits.n + 1",
               (day, visit_key(salt, addr, ua), sec, short_host(referrer(referer, own_host)), utm_of(query)))


def _rollover(db, today):
    """Внутри транзакции: сырые визиты прошлых суток → traffic_daily (прибавлением: если за свёрнутые сутки
    вдруг появилась строка, сводка не затирается), сами строки удаляются."""
    days = [r[0] for r in db.execute("SELECT DISTINCT day FROM visits WHERE day < ?", (today,)).fetchall()]
    for day in days:
        rows = [("all", "") + tuple(db.execute(
            "SELECT SUM(n), COUNT(DISTINCT hash) FROM visits WHERE day=?", (day,)).fetchone())]
        for kind, col in (("section", "section"), ("ref", "ref"), ("utm", "utm")):
            rows += [(kind,) + tuple(r) for r in db.execute(
                "SELECT %s, SUM(n), COUNT(DISTINCT hash) FROM visits WHERE day=? GROUP BY %s" % (col, col), (day,))
                if kind != "utm" or r[0]]
        db.executemany("INSERT INTO traffic_daily(day, kind, key, visits, uniques) VALUES (?, ?, ?, ?, ?) "
                       "ON CONFLICT(day, kind, key) DO UPDATE SET visits = traffic_daily.visits + excluded.visits, "
                       "uniques = traffic_daily.uniques + excluded.uniques", [(day,) + r for r in rows])
    db.execute("DELETE FROM visits WHERE day < ?", (today,))


def prune(db, now=None):
    """Ночная уборка (usage_rollup) и открытие /admin: визиты прошлых суток свёрнуты и стёрты, соль прошлых суток
    стёрта, user_days старше 90 дней удалены. Нужна, когда после полуночи гостей не было (иначе свёртку делает первый
    визит суток)."""
    now = int(now if now is not None else time.time())
    today = now // DAY
    db.execute("BEGIN IMMEDIATE")
    try:
        _rollover(db, today)
        row = db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone()
        day = json.loads(row[0]).get("day") if row else None
        if row and not (type(day) is int and day >= today):
            db.execute("DELETE FROM kv WHERE key='visit_salt'")
        db.execute("DELETE FROM user_days WHERE day < ?", (today - KEEP_DAYS,))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    with _lock:
        hit = _salts.get(_db_path(db))
        if hit and hit[0] < today:  # соль прошлых суток больше не нужна
            _salts.pop(_db_path(db), None)


# ---------- источник и статус ----------

def signup_source(db, user_id, invite, src):
    """Источник нового аккаунта: invite:<заметка> (вошёл по приглашению), utm:/ref: со ссылки входа, иначе direct."""
    value = None
    if invite:
        row = db.execute("SELECT note FROM invites WHERE code=? AND used_by=?", (invite, user_id)).fetchone()
        if row is not None:
            value = "invite:" + (row["note"] or "")[:60]
    if value is None:
        value = src if src and SOURCE.fullmatch(src) else "direct"
    db.execute("UPDATE users SET source=? WHERE id=? AND source IS NULL", (value, user_id))


def set_status(db, user_id, status):
    if status not in STATUSES:
        return False
    return db.execute("UPDATE users SET crm_status=? WHERE id=?", (status, user_id)).rowcount == 1


def add_note(db, user_id, text, now=None):
    text = text.strip()[:NOTE_MAX] if isinstance(text, str) else ""
    if not text:
        return False
    db.execute("INSERT INTO admin_notes(user_id, t, text) VALUES (?, ?, ?)",
               (user_id, int(now if now is not None else time.time()), text))
    return True


def match_counts(matches, created):
    """(матчей в снимке, из них сыгранных после входа) для users.matches / users.new_matches."""
    ms = [m for m in matches or [] if isinstance(m, dict)]
    return len(ms), sum(1 for m in ms if type(m.get("t")) is int and m["t"] >= created)


def save_match_counts(db, account_id, matches):
    row = db.execute("SELECT created FROM users WHERE account_id=?", (account_id,)).fetchone()
    if row is not None and matches is not None:
        n, new = match_counts(matches, row["created"])
        db.execute("UPDATE users SET matches=?, new_matches=? WHERE account_id=?", (n, new, account_id))
