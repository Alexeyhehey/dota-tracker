"""Аккаунты: видимость профиля, пул героев, ограничения частоты, тариф-заглушка, выгрузка и удаление данных."""
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import time
import zipfile

from . import jobs
from .texts import LANGS  # noqa: F401 — языки аккаунта те же, что у страниц сервера

VISIBILITY = ("public", "link", "private")
DEFAULT_VISIBILITY = "private"  # новый аккаунт закрыт; открыть или дать ссылку игрок решает сам в кабинете
ROLES = (1, 2, 3)          # lane_role каталога: 1 керри, 2 мид, 3 хард
POSITIONS = (1, 2, 3, 4, 5)  # позиция героя в пуле: 4 частичная, 5 полная поддержка (в базе — столбец role)
AUTO_POOL = 5              # столько героев набирает авто-пул
PURGE_AFTER = 7 * 86400    # через столько после запроса данные стираются
EXPORT_TTL = 86400         # столько живёт архив выгрузки
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
TOO_OFTEN = "Слишком много запросов. Подождите немного и попробуйте снова.\n"


def entitlements(user):
    """Что доступно игроку по тарифу. Пока всё бесплатно: один набор для всех."""
    return {"plan": "free", "pool_size": 8, "ai_per_day": 5}


# ---------- ограничения частоты ----------

def allow(db, key, n, per_sec, now=None):
    """Счётчик в окне per_sec секунд: True, пока запросов по ключу не больше n. Истёкшие окна удаляются."""
    now = int(now if now is not None else time.time())
    db.execute("DELETE FROM limits WHERE reset <= ?", (now,))
    db.execute("INSERT INTO limits(key, n, reset) VALUES (?, 1, ?) ON CONFLICT(key) DO UPDATE SET n = n + 1",
               (key, now + per_sec))
    return db.execute("SELECT n FROM limits WHERE key=?", (key,)).fetchone()[0] <= n


def limit_secret(db):
    """Секрет сервера для отпечатков адресов: случайный, создаётся при первом обращении и лежит в kv."""
    db.execute("INSERT OR IGNORE INTO kv(key, value) VALUES ('limit_secret', ?)", (secrets.token_hex(32),))
    return db.execute("SELECT value FROM kv WHERE key='limit_secret'").fetchone()[0]


def addr_key(db, kind, addr):
    """Ключ счётчика по адресу: HMAC с секретом сервера, поэтому адрес нельзя восстановить перебором;
    строка живёт до конца окна."""
    mac = hmac.new(bytes.fromhex(limit_secret(db)), str(addr).encode(), hashlib.sha256).hexdigest()
    return kind + ":" + mac[:16]


# ---------- видимость ----------

def can_read(owner, viewer=None, share=None):
    """Можно ли показать профиль owner. viewer — пользователь по сессии или токену устройства,
    share — share_token из адреса /s/<token>/. Удалённый профиль видит только сам владелец."""
    if owner is None:
        return False
    if viewer is not None and viewer["id"] == owner["id"]:
        return True
    if owner["deleted"]:
        return False
    if owner["visibility"] == "public":
        return True
    if owner["visibility"] == "link":
        return bool(share) and bool(owner["share_token"]) and secrets.compare_digest(share, owner["share_token"])
    return False


def update_settings(db, user, data):
    """PUT /api/me/settings: visibility, lang, email. Возвращает текст ошибки или None."""
    fields = {}
    if "visibility" in data:
        if data["visibility"] not in VISIBILITY:
            return "bad visibility"
        fields["visibility"] = data["visibility"]
        if data["visibility"] == "link" and not user["share_token"]:
            fields["share_token"] = secrets.token_urlsafe(16)
    if "lang" in data:
        if data["lang"] not in LANGS:
            return "bad lang"
        fields["lang"] = data["lang"]
    if "email" in data:
        email = data["email"]
        if email in (None, ""):
            email = None
        elif type(email) is not str or len(email) > 254 or not EMAIL.match(email):
            return "bad email"
        fields["email"] = email
    if not fields:
        return "nothing to change"
    db.execute("UPDATE users SET %s WHERE id=?" % ", ".join(k + "=?" for k in fields), (*fields.values(), user["id"]))
    return None


# ---------- каталог и пул героев ----------

def player_dir(cfg, account_id):
    return os.path.join(cfg.data, str(int(account_id)))


def catalog_index(cfg):
    """index.json текущей версии каталога или None (каталога нет или он битый)."""
    root = os.path.join(cfg.data, "_catalog")
    try:
        with open(os.path.join(root, "current.json"), encoding="utf-8") as f:
            version = json.load(f)["version"]
        with open(os.path.join(root, version, "index.json"), encoding="utf-8") as f:
            index = json.load(f)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return index if isinstance(index, dict) and isinstance(index.get("heroes"), dict) else None


BUILD_MIN_COST = 2000      # ядро сборки — предмет от 2000 золота (как ядро матча в каталоге)
ITEM_KEY = re.compile(r"^[a-z0-9_]{1,64}$")
_items = {}                # путь -> (mtime_ns, {ключ предмета: стоимость})


def pool(db, user_id):
    """Пул игрока по порядку: [{hero_id, role, pos, source, build}]; pos — позиция 1–5, role — тот же номер для
    старого сайта (столбец pos в таблице — порядок в списке, позиция героя лежит в role); build — ядро сборки,
    выбранное игроком, или None (авто)."""
    return [{**dict(r), "pos": r["role"]} for r in db.execute(
        "SELECT hero_id, role, source, build FROM user_heroes WHERE user_id=? ORDER BY pos", (user_id,))]


def manual_pool(db, user_id):
    """Свой список для конфига игрока или None, если пул автоматический."""
    rows = [p for p in pool(db, user_id) if p["source"] == "manual"]
    return [{"hero_id": p["hero_id"], "pos": p["pos"], "role": p["role"], "build": p["build"]} for p in rows] or None


def item_costs(cfg):
    """Стоимость предметов из справочника OpenDota (constants/items в общем кэше сбора) или {} — его ещё нет."""
    path = os.path.join(cfg.data, "_cache", "constants%2Fitems.json")
    try:
        stamp = os.stat(path).st_mtime_ns
        hit = _items.get(path)
        if hit and hit[0] == stamp:
            return hit[1]
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    costs = {k: v.get("cost") for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}
    _items[path] = (stamp, costs)
    return costs


def catalog_cores(cfg, hero_id):
    """Ядра вариантов сборки героя в текущем пакете каталога (roles.<r>.core и roles.<r>.builds[].core)."""
    root = os.path.join(cfg.data, "_catalog")
    try:
        with open(os.path.join(root, "current.json"), encoding="utf-8") as f:
            version = json.load(f)["version"]
        with open(os.path.join(root, version, "heroes", "%d.json" % int(hero_id)), encoding="utf-8") as f:
            pack = json.load(f)
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    cores = set()
    for role in (pack.get("roles") or {}).values() if isinstance(pack, dict) else ():
        if not isinstance(role, dict):
            continue
        cores.add(role.get("core"))
        cores.update(b.get("core") for b in role.get("builds") or [] if isinstance(b, dict))
    return {c for c in cores if isinstance(c, str)}


def build_ok(cfg, hero_id, item):
    """Годится ли предмет ядром сборки: есть в справочнике предметов и стоит от 2000; справочника нет —
    годятся только ядра вариантов из пакета героя."""
    if type(item) is not str or not ITEM_KEY.match(item):
        return False
    cost = item_costs(cfg).get(item)
    if type(cost) in (int, float):
        return cost >= BUILD_MIN_COST
    return item in catalog_cores(cfg, hero_id)


def set_pool(db, user, items, index, build_ok=None):
    """PUT /api/me/heroes: свой список (до pool_size героев каталога). Пустой список — снова авто.
    Элемент — {hero_id, pos 1–5 | null, build: ключ предмета | null}; старый {hero_id, role 1–3} читается как
    pos = role; без build — авто. build_ok(hero_id, item) проверяет ядро сборки (иначе «bad build»).
    Возвращает текст ошибки или None."""
    if not isinstance(items, list) or len(items) > entitlements(user)["pool_size"]:
        return "bad heroes"
    clean, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            return "bad heroes"
        hid, pos, role = item.get("hero_id"), item.get("pos"), item.get("role")
        if pos is not None and role is not None and pos != role:
            return "bad heroes"
        if pos is None and role is not None:
            if type(role) is not int or role not in ROLES:
                return "bad heroes"
            pos = role
        if type(hid) is not int or hid in seen or (pos is not None and (type(pos) is not int or pos not in POSITIONS)):
            return "bad heroes"
        if index is None or str(hid) not in index["heroes"]:
            return "hero not in catalog"
        build = item.get("build")
        if build is not None and (build_ok is None or not build_ok(hid, build)):
            return "bad build"
        seen.add(hid)
        clean.append((hid, pos, build))
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("DELETE FROM user_heroes WHERE user_id=?", (user["id"],))
        db.executemany("INSERT INTO user_heroes(user_id, hero_id, role, pos, source, build) "
                       "VALUES (?, ?, ?, ?, 'manual', ?)",
                       [(user["id"], hid, role, pos, build) for pos, (hid, role, build) in enumerate(clean)])
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return None


def save_auto_pool(cfg, db, account_id):
    """После sync: героев, которых collect.py выбрал из каталога, записывает в пул как auto.
    Свой список игрока не трогает; без каталога (collect работал по-старому) пул не меняется."""
    user = db.execute("SELECT id FROM users WHERE account_id=?", (account_id,)).fetchone()
    if user is None:
        return
    try:
        with open(os.path.join(player_dir(cfg, account_id), "config.json"), encoding="utf-8") as f:
            conf = json.load(f)
    except (OSError, ValueError):
        return
    if not conf.get("catalog_version") or not isinstance(conf.get("heroes"), dict):
        return
    rows = []
    for pos, (hid, hc) in enumerate(list(conf["heroes"].items())[:AUTO_POOL]):
        role = hc.get("lane_role") if isinstance(hc, dict) else None
        rows.append((user["id"], int(hid), role if role in ROLES else None, pos))
    db.execute("BEGIN IMMEDIATE")
    try:
        # свой список проверяется в той же транзакции: кабинет мог сохранить его, пока шёл collect
        if db.execute("SELECT 1 FROM user_heroes WHERE user_id=? AND source='manual' LIMIT 1",
                      (user["id"],)).fetchone():
            db.execute("COMMIT")
            return
        db.execute("DELETE FROM user_heroes WHERE user_id=? AND source='auto'", (user["id"],))
        db.executemany("INSERT INTO user_heroes(user_id, hero_id, role, pos, source) VALUES (?, ?, ?, ?, 'auto')", rows)
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


# ---------- удаление ----------

def request_delete(db, user, now):
    """Помечает аккаунт к удалению, закрывает все сессии и устройства, ставит purge через 7 дней."""
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("UPDATE users SET deleted=? WHERE id=?", (now, user["id"]))
        db.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
        db.execute("UPDATE devices SET revoked=1 WHERE user_id=?", (user["id"],))
        db.execute("DELETE FROM device_codes WHERE user_id=?", (user["id"],))
        jobs.enqueue(db, "purge", str(user["account_id"]), delay=PURGE_AFTER, now=now)
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def undelete(db, user_id, now=None):
    """Снимает пометку и отменяет ждущий purge. True, если пометка была и 7 дней ещё не прошли."""
    now = int(now if now is not None else time.time())
    row = db.execute("SELECT account_id, deleted FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None or not row["deleted"] or row["deleted"] <= now - PURGE_AFTER:
        return False
    db.execute("UPDATE users SET deleted=NULL WHERE id=?", (user_id,))
    db.execute("DELETE FROM jobs WHERE kind='purge' AND key=? AND state='queued'", (str(row["account_id"]),))
    return True


def purge(cfg, db, account_id, run=None, now=None):
    """Задача purge: через 7 дней после запроса стирает каталог игрока, выгрузку и его строки в базе.
    Пометку сняли или срок не вышел — ничего не делает."""
    now = int(now if now is not None else time.time())
    user = db.execute("SELECT * FROM users WHERE account_id=?", (account_id,)).fetchone()
    if user is None or not user["deleted"] or user["deleted"] > now - PURGE_AFTER:
        return False
    shutil.rmtree(player_dir(cfg, account_id), ignore_errors=True)
    try:
        os.unlink(export_path(cfg, account_id))
    except FileNotFoundError:
        pass
    limit_keys = ["sync:%d" % account_id, "export:%d" % account_id, "match_end:%d" % account_id,
                  "sync_day:%d" % account_id] + [
        "match_end:" + r[0][:16] for r in db.execute("SELECT token_hash FROM devices WHERE user_id=?", (user["id"],))]
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("DELETE FROM votes WHERE user_id=?", (user["id"],))
        db.execute("DELETE FROM user_heroes WHERE user_id=?", (user["id"],))
        db.execute("DELETE FROM events WHERE account_id=?", (account_id,))
        db.execute("DELETE FROM usage WHERE user_id=?", (user["id"],))
        # дни активности и заметки администратора ушли бы и каскадом, но удаление не должно зависеть от
        # PRAGMA foreign_keys соединения
        db.execute("DELETE FROM user_days WHERE user_id=?", (user["id"],))
        db.execute("DELETE FROM admin_notes WHERE user_id=?", (user["id"],))
        # код приглашения остаётся погашенным, но ни за кем: id без AUTOINCREMENT достанется следующему новому
        # игроку, и тот иначе вошёл бы по старой ссылке как «свой» (tests/backend/test_beta.py)
        db.execute("UPDATE invites SET used_by=0 WHERE used_by=?", (user["id"],))
        # все задачи игрока, кроме самого purge (он сейчас идёт и закроется очередью)
        db.execute("DELETE FROM jobs WHERE (key=? OR key GLOB ?) AND kind != 'purge'", (str(account_id), "%d:*" % account_id))
        db.execute("DELETE FROM jobs WHERE kind='purge' AND key=? AND state != 'running'", (str(account_id),))
        db.executemany("DELETE FROM limits WHERE key=?", [(k,) for k in limit_keys])
        db.execute("DELETE FROM users WHERE id=?", (user["id"],))  # сессии, устройства, коды — каскадом
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return True


# ---------- выгрузка ----------

def export_path(cfg, account_id):
    return os.path.join(cfg.data, "_exports", "%d.zip" % int(account_id))


def export_state(cfg, db, account_id, now=None):
    """{"ready": время готовности, "until": до когда можно скачать, "queued": новый архив в очереди};
    готовый архив и новая задача не мешают друг другу. Нет ни того, ни другого — None."""
    now = int(now if now is not None else time.time())
    try:
        ready = int(os.path.getmtime(export_path(cfg, account_id)))
    except OSError:
        ready = None
    state = {}
    if db.execute("SELECT 1 FROM jobs WHERE kind='export' AND key=? AND state IN ('queued', 'running')",
                  (str(account_id),)).fetchone():
        state["queued"] = True
    if ready and ready > now - EXPORT_TTL:
        state.update(ready=ready, until=ready + EXPORT_TTL)
    return state or None


def export(cfg, db, account_id, run=None):
    """Задача export: zip с файлами каталога игрока и его строками базы (account.json)."""
    user = db.execute("SELECT * FROM users WHERE account_id=?", (account_id,)).fetchone()
    if user is None or user["deleted"]:
        return
    rows = {
        "user": dict(user),
        "heroes": pool(db, user["id"]),
        "votes": [dict(r) for r in db.execute("SELECT * FROM votes WHERE user_id=?", (user["id"],))],
        "events": [dict(r) for r in db.execute("SELECT * FROM events WHERE account_id=?", (account_id,))],
        "devices": [dict(r) for r in db.execute(
            "SELECT rowid AS id, name, created, revoked, last_seen, version FROM devices WHERE user_id=?",
            (user["id"],))],
        # всё, что о нём хранится: статистика, дни активности, заметки администратора (прозрачность)
        "usage": [dict(r) for r in db.execute("SELECT day, kind, props FROM usage WHERE user_id=? ORDER BY id",
                                              (user["id"],))],
        "days": [dict(r) for r in db.execute("SELECT day, site, client FROM user_days WHERE user_id=? ORDER BY day",
                                             (user["id"],))],
        "admin_notes": [dict(r) for r in db.execute("SELECT t, text FROM admin_notes WHERE user_id=? ORDER BY t, id",
                                                    (user["id"],))],
    }
    path = export_path(cfg, account_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    folder = player_dir(cfg, account_id)
    with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("account.json", json.dumps(rows, ensure_ascii=False, indent=1))
        for base, _dirs, files in os.walk(folder):
            for name in files:
                full = os.path.join(base, name)
                z.write(full, os.path.join("data", os.path.relpath(full, folder)))
    os.replace(path + ".tmp", path)


def cleanup(cfg, db, now=None):
    """Для планировщика: старые архивы выгрузки удаляет, просроченным удалениям ставит purge."""
    now = int(now if now is not None else time.time())
    folder = os.path.join(cfg.data, "_exports")
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            full = os.path.join(folder, name)
            try:
                if os.path.getmtime(full) < now - EXPORT_TTL:
                    os.unlink(full)
            except OSError:
                pass
    for r in db.execute("SELECT account_id FROM users WHERE deleted IS NOT NULL AND deleted <= ?",
                        (now - PURGE_AFTER,)).fetchall():
        jobs.enqueue(db, "purge", str(r[0]), now=now)
