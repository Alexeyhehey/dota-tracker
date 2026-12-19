"""HTTP-сервер: вход через Steam, сессии, страницы и данные игроков, статический сайт из docs/."""
import gzip
import hashlib
import hmac
import html
import io
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import select
import socket
import threading
import time
import urllib.parse
from collections import OrderedDict
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from . import db as dbm
from . import accounts, admin, beta, budget, crm, devices, jobs, landing, pipeline, quota, steam, texts, usage

ROOT = Path(__file__).resolve().parent.parent
SESSION_TTL = 30 * 86400
MAX_BODY = 64 * 1024
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".txt": "text/plain; charset=utf-8",
         ".woff2": "font/woff2", ".webp": "image/webp"}
JSON = "application/json; charset=utf-8"
DATA_FILES = ("index", "const", "bench", "ai", "ai_inputs", "draft", "votes")  # и p<account_id> самого игрока
CLIENT_PATHS = ("/api/v1/device/start", "/api/v1/device/poll", "/api/v1/device/revoke", "/api/v1/client/match_end",
                "/api/v1/client/me", "/api/v1/client/usage")
USER_PATH = re.compile(r"^/u/(\d{1,10})(/.*)?$")
SHARE_PATH = re.compile(r"^/s/([A-Za-z0-9_-]{8,64})(/.*)?$")
STATUS_PATH = re.compile(r"^/api/u/(\d{1,10})/status$")
JOIN_PATH = re.compile(r"^/join/([A-Za-z0-9_-]{8,32})$")
ADMIN_PLAYER = re.compile(r"^/admin/players/(\d{1,10})$")
ADMIN_PLAYER_POST = re.compile(r"^/admin/players/(\d{1,10})/(status|note|seat|ban)$")
CATALOG_PATH = re.compile(r"^/catalog/(v\d{1,6})/(index|heroes/\d{1,4})\.json$")
JOIN_TTL = 7 * 86400  # столько код приглашения ждёт входа через Steam в cookie
VOTE_VALUES = ("A", "B", "=")
VOTE_EXPS = frozenset({"e1", "e2"})  # прошлые эксперименты A/B (prompts/experiment.json — текущий)
# куда вернуть после переключателя языка: только путь этого сайта (не //чужой.сайт и не /\чужой.сайт)
BACK = re.compile(r"/(?![/\\])[!-\[\]-~]{0,300}")  # только видимый ASCII без «\\»: заголовок Location — latin-1, управляющие символы в нём недопустимы
WHO = '<!--who-->'  # место строки «Вы вошли как …» в шапке
# Заголовки безопасности (send). Страницы сервера (/link, /admin, 404, /join, главная гостя) — без скриптов и
# инлайн-стилей; каркас сайта — та же политика, что в <meta> docs/index.html (на GitHub Pages работает только meta),
# плюс то, чего meta не умеет (frame-ancestors). Тест TestSecurityHeaders ловит style= и <script> на страницах.
NO_FRAMES = "frame-ancestors 'none'"
SERVER_CSP = ("default-src 'none'; img-src 'self' https://avatars.steamstatic.com https://cdn.cloudflare.steamstatic.com; "
              "style-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; " + NO_FRAMES)
HSTS = "max-age=31536000"
REFERRER = "strict-origin-when-cross-origin"
REQUEST_DEADLINE = 15  # секунд на весь запрос (строка, заголовки, тело), а не на одно чтение сокета
MAX_CONN = 64          # одновременных соединений; лишним — 503 сразу, без потока


def _site_csp():
    """CSP каркаса сайта: содержимое <meta> из docs/index.html + запрет рамок (в meta frame-ancestors не работает)."""
    with open(ROOT / "docs" / "index.html", encoding="utf-8") as f:
        meta = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', f.read()).group(1)
    return meta.rstrip("; ") + "; " + NO_FRAMES


SITE_CSP = _site_csp()


def rate_addr(addr):
    """Адрес для лимитов «по адресу»: IPv6 сводится к сети /64 (столько обычно выдают одному абоненту — иначе
    владелец /64 обходит любой лимит сменой адреса), IPv4 и IPv4 внутри IPv6 (::ffff:a.b.c.d) — как есть."""
    try:
        ip = ipaddress.ip_address(str(addr).split("%", 1)[0])
    except ValueError:
        return str(addr)
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


class DeadlineReader(io.RawIOBase):
    """Сокет для rfile со сроком на весь запрос: перед каждым recv таймаут = остаток срока. Обычный
    timeout сокета действует на одно чтение, и клиент, шлющий по байту раз в 9 с, держал поток сколько угодно.
    После чтения таймаут возвращается к base — запись ответа медленному клиенту срок запроса не обрывает."""

    def __init__(self, sock, base):
        self.sock, self.base, self.deadline = sock, base, time.monotonic() + REQUEST_DEADLINE

    def readable(self):
        return True

    def readinto(self, b):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("request deadline")
        self.sock.settimeout(min(left, self.base))
        try:
            return self.sock.recv_into(b)
        finally:
            self.sock.settimeout(self.base)


PAGE = ('<!doctype html><html lang="%s"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">%s<title>%s</title>'
        '<link rel="stylesheet" href="' + landing.STYLE + '"></head><body><header class="top"><a class="brand" href="/">DotaImprove</a>'
        + WHO + '%s</header><main><h1>DotaImprove</h1>%s</main></body></html>')
SETUP_URL = landing.SETUP_URL
GZIP_TYPES = ("text/", "application/json", "image/svg")
# index.html ссылается на скрипт и стили относительно (так он работает и на GitHub Pages под /dota-tracker/). Под
# /u/<id>/ и /s/<токен>/ сервер делает адреса абсолютными: иначе у каждого профиля свой адрес кэша app.js и style.css.
ABSOLUTE = ((b'src="app.js?v=', b'src="/app.js?v='), (b'href="style.css?v=', b'href="/style.css?v='))
# Свой /u/<id>/ без снимка матчей: метка для app.js — не просить index/const/p<id>.json, которых ещё нет (иначе
# шесть 404 и исключение в консоли на каждом заходе новичка), а сразу рисовать каркас (согласие, очередь, поиск).
NO_SNAPSHOT = ((b'<main id="app"', b'<main id="app" data-snapshot="none"'),)


class FileCache:
    """Тело файла, его ETag и сжатое тело в памяти: без них каждый ответ 200 заново сжимал файл (app.js — 5 мс CPU,
    снимок игрока — 5 мс), а каждый 304 читал и хэшировал его. Ключ — путь и (mtime_ns, размер, inode); файл,
    изменённый меньше FRESH назад, не кэшируется (как «racy» файлы в git: две записи за один такт часов дали бы
    тот же mtime). Потолок — limit байт (тела + сжатые), старые вытесняются первыми. Потоки HTTP — под замком."""
    FRESH = 2 * 10 ** 9  # нс

    class Entry:
        __slots__ = ("path", "stamp", "body", "etag", "gz")

        def __init__(self, path, stamp, body):
            self.path, self.stamp, self.body, self.gz = path, stamp, body, None
            self.etag = 'W/"%s"' % hashlib.sha256(body).hexdigest()[:16]

    def __init__(self, limit=16 * 1024 * 1024):
        self.limit, self.size, self.items, self.lock = limit, 0, OrderedDict(), threading.Lock()

    def get(self, path):
        """Entry файла; OSError — файла нет или он не читается."""
        st = os.stat(path)
        stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        with self.lock:
            hit = self.items.get(path)
            if hit is not None and hit.stamp == stamp:
                self.items.move_to_end(path)
                return hit
        with open(path, "rb") as f:
            entry = self.Entry(path, stamp, f.read())
        if len(entry.body) != st.st_size or time.time_ns() - st.st_mtime_ns < self.FRESH:
            return entry  # файл меняется прямо сейчас: отдаём, но не запоминаем
        with self.lock:
            self._drop(path)
            if len(entry.body) <= self.limit // 4:
                self.items[path] = entry
                self.size += len(entry.body)
                self._trim()
        return entry

    def gzip(self, entry):
        """Сжатое тело (тот же уровень 5, что и без кэша); считается один раз на версию файла."""
        gz = entry.gz
        if gz is None:
            gz = gzip.compress(entry.body, 5)
            with self.lock:
                if entry.gz is None:
                    entry.gz = gz
                    if self.items.get(entry.path) is entry:  # вытесненный или незапомненный не считается
                        self.size += len(gz)
                        self._trim()
        return gz

    def _drop(self, path):
        old = self.items.pop(path, None)
        if old is not None:
            self.size -= len(old.body) + len(old.gz or b"")

    def _trim(self):
        while self.size > self.limit and self.items:
            _, old = self.items.popitem(last=False)
            self.size -= len(old.body) + len(old.gz or b"")


class LazyDB:
    """Соединение с базой открывается при первом обращении: статике и 304 оно не нужно (connect — 0,6–2 мс)."""

    def __init__(self, path):
        self.path, self.db = path, None

    def __getattr__(self, name):
        if self.db is None:
            self.db = dbm.connect(self.path)
        return getattr(self.db, name)

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None


def page(lang, head, body, title=None, back=None):
    """Служебная страница сервера; внизу всегда ссылка «На главную» (вошедшего главная переводит в кабинет).
    title — смысловая часть заголовка вкладки («… — DotaImprove»); back — адрес этой страницы: с ним в шапке
    переключатель RU/EN (POST /api/lang вернёт игрока сюда же); "" — переключатель без адреса (вернёт по Referer)."""
    full = "%s — DotaImprove" % html.escape(title) if title else "DotaImprove"
    return PAGE % (lang, head, full, "" if back is None else lang_switch(lang, back), body + home_link(lang))


def lang_switch(lang, back):
    """Переключатель RU/EN служебной страницы — без скрипта: форма POST /api/lang ставит ту же cookie lang, что
    и переключатель сайта (её читает texts.pick), у вошедшего меняет и язык аккаунта, затем 303 назад на back.
    back едет в адресе формы, а не скрытым полем: страница 404 одинакова для любого адреса (закрытый профиль
    неотличим от несуществующего), поэтому там back пустой и возврат идёт по Referer."""
    buttons = "".join('<button class="lang-btn" name="lang" value="%s" lang="%s" aria-pressed="%s">%s</button>' % (
        code, code, "true" if code == lang else "false", code.upper()) for code in texts.LANGS)
    action = "/api/lang" + ("?" + urllib.parse.urlencode({"back": back}) if back else "")
    return '<form class="lang-switch" method="post" action="%s" role="group" aria-label="%s">%s</form>' % (
        html.escape(action, quote=True), texts.tr(lang, "lang.label"), buttons)


def link_ask(lang, note="", value="", back=None):
    """Привязка клиента: одно поле кода и кнопка «Привязать» (POST /api/device/approve). Код из адреса
    (/link?code=, /auth/steam?device=) сюда не подставляется: ссылку с готовым кодом мог прислать чужой, запустивший
    свой клиент (фишинг кодом устройства, RFC 8628 §5.4) — игрок вводит код сам из окна клиента. Имя приложения —
    фиксированное, а не присланное клиентом. note — ошибка (id="code-err"), value — введённое игроком в этой же
    форме (после ошибки не стирается). Шрифт поля 16 px (style.css): мельче iOS приближает страницу при фокусе."""
    described = "code-hint code-warn code-err" if note else "code-hint code-warn"
    invalid = ' aria-invalid="true"' if note else ""
    return page(lang, "", '<p>%s</p><form class="code-form" method="post" action="/api/device/approve"><p>'
                '<label for="code">%s</label><input id="code" name="code" value="%s" required autocomplete="off" '
                'autocapitalize="characters" spellcheck="false" maxlength="12" placeholder="XXXX-XXXX" '
                'aria-describedby="%s"%s></p><p class="muted" id="code-hint">%s</p><p class="muted" id="code-warn">'
                '%s</p>%s<p><button class="btn">%s</button></p></form>' % (
                    texts.tr(lang, "link.ask") % texts.tr(lang, "link.app"), texts.tr(lang, "link.enter"),
                    html.escape(value[:12], quote=True), described, invalid, texts.tr(lang, "link.hint"),
                    texts.tr(lang, "link.warn"), note, texts.tr(lang, "link.button")), texts.tr(lang, "link.title"), back)


def error_note(text, ident="code-err"):
    """Ошибка на служебной странице: цвет проигрыша из стилей сайта и role="alert" (читалка объявит её сразу)."""
    return '<p class="loss" role="alert" id="%s">%s</p>' % (ident, text)


def home_link(lang):
    """Тихая ссылка «На главную» под текстом служебной страницы: вошедшего главная переводит в кабинет."""
    return '<p class="home-link"><a href="/">%s</a></p>' % texts.tr(lang, "nav.home")


def join_bad_page(lang, back=None):
    """Ссылка приглашения не подошла (неизвестный, погашенный или неверный по виду код): объяснение, а не общий 404."""
    return page(lang, "", "<p>%s</p>" % texts.tr(lang, "join.bad"), texts.tr(lang, "join.title"), back)


def not_found_page(lang, back=None):
    return page(lang, "", "<h2>%s</h2><p>%s</p>" % (texts.tr(lang, "notfound.h"), texts.tr(lang, "notfound.text")),
                texts.tr(lang, "notfound.h"), back)


def waiting_page(lang, error):
    return page(lang, '<meta http-equiv="refresh" content="10">', "<h2>%s</h2><p>%s</p>%s" % (
        texts.tr(lang, "wait.h"), texts.tr(lang, "wait.text"), error), texts.tr(lang, "wait.h"))


def import_failed_page(lang, error):
    return page(lang, "", "<h2>%s</h2>%s<p>%s</p><p><a class=\"btn\" href=\"/auth/steam\">%s</a></p>" % (
        texts.tr(lang, "fail.h"), error, texts.tr(lang, "fail.text"), texts.tr(lang, "fail.retry")),
        texts.tr(lang, "fail.h"))


def who(u, lang="ru", cabinet=True):
    """Строка шапки «Вы вошли как …», ссылка в кабинет и кнопка выхода (обычная форма: работает и без скриптов)."""
    link = '<a class="cabinet" href="/u/%d/">%s</a>' % (u["account_id"], texts.tr(lang, "nav.cabinet")) if cabinet else ""
    return ('<span class="who">%s</span>%s<form class="who" method="post" action="/api/logout"><button>%s</button>'
            '</form>' % (texts.tr(lang, "who") % html.escape(u["name"] or str(u["account_id"])), link,
                         texts.tr(lang, "logout")))


def device_code(raw):
    code = devices.normalize(raw)
    return code if len(code) == 8 and all(ch in devices.ALPHABET for ch in code) else ""


def config(env=os.environ):
    cache = ROOT / ".cache" / "server"
    return SimpleNamespace(
        base_url=env.get("DT_BASE_URL", "http://127.0.0.1:8080").rstrip("/"),
        host=env.get("DT_HOST", "127.0.0.1"),  # площадка с собственным HTTPS-прокси задаёт свой адрес, например ::
        port=int(env.get("DT_PORT") or env.get("PORT") or 8080), db=env.get("DT_DB", str(cache / "dota.db")),
        data=env.get("DT_DATA", str(cache / "data")), site=ROOT / "docs",
        admins={int(s) for s in env.get("DT_ADMIN_STEAM_IDS", "").replace(" ", "").split(",") if s},
        # За HTTPS-прокси площадки адрес клиента приходит в X-Forwarded-For; без прокси заголовку не верим.
        trust_proxy=env.get("DT_TRUST_PROXY", "") == "1",
        # секрет будильника для /admin/health (заголовок Authorization: Bearer); пусто — путь отвечает 404
        health_token=env.get("DT_HEALTH_TOKEN", ""),
        # тестовый вход без Steam — только для локальной проверки; любое непустое значение, кроме «0», включает его,
        # и тогда dev_login_guard не даст серверу стартовать нигде, кроме 127.0.0.1/::1 с локальным DT_BASE_URL
        dev_login=env.get("DT_DEV_LOGIN", "") not in ("", "0"))


DEV_LOGIN_HOSTS = ("127.0.0.1", "::1")  # адреса, на которых серверу с тестовым входом разрешено слушать
DEV_LOGIN_BASE = ("localhost", "127.0.0.1", "::1")  # и хосты DT_BASE_URL
DEV_LOGIN_FILE = ROOT / "tests" / "fixtures" / "dev_login.json"
DEV_LOGIN_HEADER = "X-DotaImprove-Dev-Login"
DEV_LOGIN_BAR = '<div class="dev-login-bar" role="note">Тестовый вход / test login</div>'.encode()


class DevLoginRefused(RuntimeError):
    """DT_DEV_LOGIN включён на сервере, который слышно не только с этой машины: старт запрещён."""


def dev_login_guard(cfg):
    """None — тестового входа нет; иначе SteamID64 тестового игрока. Флаг при host не 127.0.0.1/::1 или DT_BASE_URL
    не на localhost, или DT_TRUST_PROXY=1 — DevLoginRefused: выложенный сервер с этим флагом впустил бы кого угодно в чужой аккаунт."""
    if not getattr(cfg, "dev_login", False):
        return None
    host = getattr(cfg, "host", "127.0.0.1")
    try:
        base = urllib.parse.urlsplit(getattr(cfg, "base_url", ""))
        base_host = base.hostname
    except ValueError:  # «http://[::1» и прочее неразборное
        base, base_host = urllib.parse.urlsplit(""), None
    if getattr(cfg, "trust_proxy", False):  # за прокси сервер слышно снаружи: туннель наружу тестовому входу запрещён
        raise DevLoginRefused("DT_DEV_LOGIN: задан DT_TRUST_PROXY=1 (сервер за прокси), тестовый вход разрешён "
                              "только без прокси и туннелей")
    if host not in DEV_LOGIN_HOSTS:
        raise DevLoginRefused(f"DT_DEV_LOGIN: сервер слушает {host!r}, тестовый вход разрешён только на 127.0.0.1 или ::1")
    if base.scheme not in ("http", "https") or base_host not in DEV_LOGIN_BASE or base.username or base.password:
        raise DevLoginRefused(f"DT_DEV_LOGIN: DT_BASE_URL={getattr(cfg, 'base_url', '')!r} не локальный адрес, "
                              "тестовый вход разрешён только для http://127.0.0.1, http://localhost, http://[::1]")
    try:
        with open(DEV_LOGIN_FILE, encoding="utf-8") as f:
            steam_id = int(json.load(f)["steam_id"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise DevLoginRefused(f"DT_DEV_LOGIN: нет тестового игрока в {DEV_LOGIN_FILE}: {e}") from None
    if not steam.CLAIMED.match("https://steamcommunity.com/openid/id/%d" % steam_id):
        raise DevLoginRefused(f"DT_DEV_LOGIN: в {DEV_LOGIN_FILE} не SteamID64")
    return steam_id


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def login(db, steam_id, now, admins=(), cfg=None, lang="ru", invite=None, source=None):
    """Создаёт или обновляет пользователя, открывает сессию; возвращает токен для cookie.
    Роль admin — только у Steam ID из DT_ADMIN_STEAM_IDS. Вход в 7 дней после запроса на удаление отменяет его;
    позже — удаление уже обещано: данные стираются сразу, и вход начинает аккаунт с нуля.
    Место в бете: admin, код приглашения invite или открытый набор (beta.grant); сбор ставится, только если есть
    место и согласие с условиями (beta.can_sync)."""
    role = "admin" if steam_id in admins else "player"
    old = db.execute("SELECT deleted, banned FROM users WHERE steam_id=?", (steam_id,)).fetchone()
    if old and old["banned"]:
        return None  # вход заблокирован администратором: ни сессии, ни отметок

    if cfg is not None and old and old["deleted"] and old["deleted"] <= now - accounts.PURGE_AFTER:
        accounts.purge(cfg, db, steam.account_id(steam_id), now=now)
        old = None
    # язык задаётся при первом входе (по cookie или языку браузера); дальше его меняет только сам игрок
    # видимость — только у новой строки: умолчание столбца ('public') осталось от миграции 4, профиль закрыт сразу
    db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, role, lang, visibility) "
               "VALUES (?, ?, ?, ?, ?, ?, ?) "
               "ON CONFLICT(steam_id) DO UPDATE SET last_seen=excluded.last_seen, role=excluded.role",
               (steam_id, steam.account_id(steam_id), now, now, role, lang if lang in texts.LANGS else "ru",
                accounts.DEFAULT_VISIBILITY))
    uid = db.execute("SELECT id FROM users WHERE steam_id=?", (steam_id,)).fetchone()[0]
    if accounts.undelete(db, uid, now):
        beta.after_undelete(db, uid, now)  # место, только если оно ещё есть
    beta.grant(db, uid, now, admin=role == "admin", code=invite)
    if old is None:  # новый аккаунт: откуда пришёл (приглашение, utm/ref со ссылки входа или direct)
        crm.signup_source(db, uid, invite, source)
    crm.mark_user(db, uid, "site", now)
    if beta.can_sync(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()):
        jobs.enqueue(db, "sync", str(steam.account_id(steam_id)), now=now)
    db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions(token_hash, user_id, expires) VALUES (?, ?, ?)",
               (_hash(token), uid, now + SESSION_TTL))
    return token


def user_of(db, token, now):
    """Пользователь по токену сессии или None (нет сессии, неверный токен, срок вышел)."""
    if not token:
        return None
    u = db.execute("SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                   "WHERE s.token_hash=? AND s.expires > ? AND u.banned IS NULL", (_hash(token), now)).fetchone()
    if u and u["last_seen"] < now - 3600:  # по этой отметке планировщик решает, кого опрашивать
        db.execute("UPDATE users SET last_seen=? WHERE id=?", (now, u["id"]))
    if u:
        crm.mark_user(db, u["id"], "site", now)  # день активности на сайте: запись раз в сутки на процесс
    return u


def status(db, account_id):
    """Состояние сбора игрока: время последнего сбора, ждёт ли задача, причина сбоя простыми словами."""
    synced = db.execute("SELECT MAX(t) FROM events WHERE account_id=? AND kind='synced'", (account_id,)).fetchone()[0]
    job = db.execute("SELECT state, error FROM jobs WHERE kind='sync' AND key=? ORDER BY id DESC LIMIT 1",
                     (str(account_id),)).fetchone()
    followup = db.execute("SELECT 1 FROM jobs WHERE kind='followup' AND key GLOB ? "
                          "AND state IN ('queued', 'running') LIMIT 1", (f"{account_id}:*",)).fetchone()
    error = code = None
    retry = bool(job and job["state"] == "queued")
    if job and job["state"] != "done" and job["error"]:
        if job["error"] == budget.REASON:  # дневной бюджет OpenDota: задача отложена до следующих суток
            code, retry = "budget", False
        else:
            code = "source" if "OpenDota" in job["error"] else "failed"
        error = texts.tr("ru", "err." + code) + (texts.tr("ru", "err.retry") if retry else "")
    # error — готовый русский текст (для старых страниц), error_code и retry — для сайта на любом языке
    return {"synced": synced, "queued": bool(job and job["state"] in ("queued", "running")),
            "followup": followup is not None, "error": error, "error_code": code, "retry": retry and code is not None}


def gsi_ok(db, u):
    """Когда клиент впервые увидел игру (событие gsi_ok: первый game_link или overlay_match; иначе первый overlay_match в сырой статистике) или None:
    шаг «Dota настроена» в кабинете."""
    t = db.execute("SELECT MIN(t) FROM events WHERE account_id=? AND kind='gsi_ok'", (u["account_id"],)).fetchone()[0]
    if t is None:
        day = db.execute("SELECT MIN(day) FROM usage WHERE user_id=? AND kind='overlay_match'", (u["id"],)).fetchone()[0]
        t = day * usage.DAY if day is not None else None
    return t


def pool_view(cfg, db, u):
    """Пул для кабинета: элементы accounts.pool плюс build_auto — ядро, которое выбрал сбор (из снимка), если
    сборка героя не своя."""
    items = accounts.pool(db, u["id"])
    heroes = (pipeline.snapshot(cfg, u["account_id"]) or {}).get("heroes") if items else None
    heroes = heroes if isinstance(heroes, dict) else {}
    for p in items:
        h = heroes.get(str(p["hero_id"]))
        b = h.get("build") if isinstance(h, dict) else None
        auto = isinstance(b, dict) and isinstance(b.get("core"), str) and b.get("source") != "manual"
        p["build_auto"] = b["core"] if auto else None
    return items


def client_me(cfg, db, u):
    """GET/POST /api/v1/client/me (builds-contract.md, раздел 4): пул игрока со сборкой и целью на следующую
    игру по каждому герою — цель usage.goal_of последнего матча героя, текст флага на языке игрока."""
    snap = pipeline.snapshot(cfg, u["account_id"]) or {}
    heroes = snap.get("heroes") if isinstance(snap.get("heroes"), dict) else {}
    matches = [m for m in snap.get("matches") or [] if isinstance(m, dict) and usage._int(m.get("id"))
               and usage._num(m.get("t")) and usage.ordinary(m)]  # цель — по последней обычной игре, не по Turbo
    out = []
    for p in accounts.pool(db, u["id"]):
        h = heroes.get(str(p["hero_id"]))
        h = h if isinstance(h, dict) else {}
        b = h.get("build")
        build = ({k: b.get(k) for k in ("core", "timing", "catalog")}
                 if isinstance(b, dict) and isinstance(b.get("core"), str) else None)
        goal = None
        last = max((m for m in matches if m.get("hero") == p["hero_id"]), key=lambda m: m["t"], default=None)
        if last is not None:
            personal = next((g.get("target") for g in h.get("goals") or []
                             if isinstance(g, dict) and g.get("key") == "d"), None)
            goal = usage.goal_of(last, personal)
            if goal:
                flag = next((f for f in last.get("flags") or [] if isinstance(f, dict)
                             and f.get("id") == goal["rule_id"]), {})
                text = flag.get("text_en") if u["lang"] == "en" and flag.get("text_en") else flag.get("text")
                goal = dict(goal, text=text if isinstance(text, str) else None, match_id=last["id"])
        out.append({"hero_id": p["hero_id"], "pos": p["pos"], "role": p["role"], "source": p["source"],
                    "build": build, "goal": goal})
    version = snap.get("catalog_version")
    if not isinstance(version, str):
        version = (accounts.catalog_index(cfg) or {}).get("version")
    # consent_needed/seat/queue: клиент показывает «прими условия на сайте» или «ты в листе ожидания» — без них
    # у игрока, который не заходит на сайт, сбор после выкладки беты встал бы молча
    return {"account_id": u["account_id"], "name": u["name"], "lang": u["lang"], "catalog_version": version,
            "consent_needed": not u["consent_version"], **beta.state(db, u), "heroes": out}


def is_admin(cfg, u):
    """Роль admin действует, только пока Steam ID есть в DT_ADMIN_STEAM_IDS: проверка на каждом запросе."""
    return u is not None and u["role"] == "admin" and u["steam_id"] in cfg.admins


def me(cfg, db, u, now):
    """Ответ GET /api/me для вошедшего игрока."""
    share = "/s/%s/" % u["share_token"] if u["visibility"] == "link" and u["share_token"] else None
    pool = pool_view(cfg, db, u)
    return {"account_id": u["account_id"], "steam_id": str(u["steam_id"]), "name": u["name"], "avatar": u["avatar"],
            "admin": is_admin(cfg, u), "visibility": u["visibility"], "share": share, "lang": u["lang"],
            "email": u["email"], "plan": u["plan"], "limits": accounts.entitlements(u), "deleted": u["deleted"],
            # pool[i].build — своя сборка (null — авто), pool[i].build_auto — что выбрал сбор
            "pool": pool, "export": accounts.export_state(cfg, db, u["account_id"], now),
            "gsi_ok": gsi_ok(db, u),
            "consent": u["consent_version"], "consent_current": beta.CONSENT_VERSION, "beta": beta.state(db, u),
            "devices": [dict(r) for r in db.execute(
                "SELECT rowid AS id, name, created FROM devices WHERE user_id=? AND revoked=0 "
                "ORDER BY created DESC, rowid DESC", (u["id"],))]}


_patches = {}  # путь пакета героя -> его patches (версии каталога неизменяемы, файл не перечитывается)


def hero_patches(cfg, version, hid):
    """patches пакета героя _catalog/<версия>/heroes/<id>.json или None (каталог v1, пакета нет)."""
    path = os.path.join(cfg.data, "_catalog", version, "heroes", "%s.json" % hid)
    if path not in _patches:
        try:
            with open(path, encoding="utf-8") as f:
                value = json.load(f).get("patches")
        except (OSError, ValueError, AttributeError):
            return None
        if len(_patches) > 4000:
            _patches.clear()
        _patches[path] = value if isinstance(value, list) and all(type(x) is str for x in value) else None
    return _patches[path]


def catalog(cfg):
    """GET /api/catalog: какие герои есть в каталоге и в каком они состоянии; каталога нет — пустой список.
    patches — по каким патчам посчитаны ориентиры героя (из индекса или пакета; у каталога v1 поля нет)."""
    index = accounts.catalog_index(cfg)
    if index is None:
        return {"version": None, "heroes": {}}
    keep = ("name", "level", "roles", "main_role", "patches")
    heroes = {hid: {k: v[k] for k in keep if k in v} for hid, v in index["heroes"].items() if isinstance(v, dict)}
    version = index.get("version")
    if isinstance(version, str) and re.fullmatch(r"v\d{1,6}", version):
        for hid, entry in heroes.items():
            if "patches" not in entry and re.fullmatch(r"\d{1,4}", hid):
                patches = hero_patches(cfg, version, hid)
                if patches:
                    entry["patches"] = patches
    return {"version": version, "heroes": heroes}


def vote_exps():
    """Известные эксперименты A/B: прошлые и текущий из prompts/experiment.json — другой exp в /api/vote — 400."""
    try:
        with open(os.path.join(ROOT, "prompts", "experiment.json"), encoding="utf-8") as f:
            current = json.load(f).get("id")
    except (OSError, ValueError, AttributeError):
        current = None
    return VOTE_EXPS | ({current} if isinstance(current, str) and 0 < len(current) <= 40 else set())


def votes(db, user_id):
    """Голоса A/B: свои (по матчу — самый свежий) и счёт по всем пользователям сервера."""
    mine = {str(r["match_id"]): {"value": r["value"], "exp": r["exp"]} for r in db.execute(
        "SELECT match_id, value, exp FROM votes WHERE user_id=? ORDER BY t, rowid", (user_id,))}
    totals = {}
    for r in db.execute("SELECT exp, value, COUNT(*) n FROM votes GROUP BY exp, value"):
        totals.setdefault(r["exp"], dict.fromkeys(VOTE_VALUES, 0))[r["value"]] = r["n"]
    return {"votes": mine, "totals": totals}


def etag_matches(header, etag):
    """If-None-Match: список меток через запятую или «*»; сравнение слабое — приставка W/ не учитывается."""
    tags = {t.strip().removeprefix("W/") for t in header.split(",") if t.strip()}
    return "*" in tags or etag.removeprefix("W/") in tags


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # одно чтение или запись сокета; на весь запрос — REQUEST_DEADLINE (DeadlineReader)
    server_version = "DotaImprove"
    sys_version = ""  # без версии Python в заголовке Server

    def version_string(self):
        return self.server_version

    def setup(self):
        super().setup()
        self.reader = DeadlineReader(self.connection, self.timeout)
        self.rfile = io.BufferedReader(self.reader, self.rbufsize if self.rbufsize > 0 else io.DEFAULT_BUFFER_SIZE)

    def handle_one_request(self):
        self.reader.deadline = time.monotonic() + REQUEST_DEADLINE  # срок — на каждый запрос соединения
        super().handle_one_request()

    def parse_request(self):
        """С тестовым входом — только запросы с Host из DT_BASE_URL (127.0.0.1:порт, localhost:порт, [::1]:порт):
        страница чужого сайта с DNS rebinding иначе дошла бы до локального сервера под тестовым игроком."""
        if not super().parse_request():
            return False
        if getattr(self.server, "dev_login", False):
            want = urllib.parse.urlsplit(self.server.cfg.base_url).netloc.lower()
            if (self.headers.get("Host") or "").strip().lower() != want:
                self.close_connection = True
                self.send(400, b"bad host")
                return False
        return True

    def log_request(self, code="-", size="-"):  # путь без параметров: в них openid.* и state
        self.server.log(f"{self.command} {urllib.parse.urlsplit(self.path).path} {code}")

    def log_message(self, fmt, *args):
        self.server.log(fmt % args)

    def send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=(), entry=None):
        """Ответ; entry — запись FileCache с этим же телом: сжатое берётся из неё. HEAD — те же заголовки без тела."""
        # каркас сайта (docs/index.html; его 304 тоже — заголовки 304 заменяют сохранённые) — по телу до сжатия
        site = ctype.startswith("text/html") and (code == 304 or entry is not None or b"app.js?v=" in body)
        # Тексты сжимаем: снимок игрока 185 КБ уходит как 25 КБ, скрипт сайта — в четыре раза меньше.
        if getattr(self.server, "dev_login", False):  # тестовый вход: метка в каждом ответе и полоса на страницах сервера
            headers = [*headers, (DEV_LOGIN_HEADER, "1")]
            if (entry is None and ctype.startswith("text/html") and b'/app.js' not in body
                    and b'app.js?v=' not in body):  # каркас сайта рисует полосу сам (app.js, me.dev_login)
                at = body.find(b">", body.find(b"<body")) + 1 if b"<body" in body else 0
                if at:
                    body = body[:at] + DEV_LOGIN_BAR + body[at:]
        if (len(body) > 1024 and "gzip" in self.headers.get("Accept-Encoding", "")
                and ctype.startswith(GZIP_TYPES)):
            body = self.server.files.gzip(entry) if entry is not None else gzip.compress(body, 5)
            headers = [*headers, ("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding")]
        self.send_response(code)
        headers = [*headers, *self.extra]
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy", SITE_CSP if site else SERVER_CSP)
        else:
            self.send_header("Content-Security-Policy", NO_FRAMES)
        if not any(k == "Referrer-Policy" for k, _ in headers):  # закрытый профиль ставит свой no-referrer
            self.send_header("Referrer-Policy", REFERRER)
        if self.server.cfg.base_url.startswith("https://"):
            self.send_header("Strict-Transport-Security", HSTS)
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        if self.visit_section and code in (200, 304) and ctype.startswith("text/html"):
            self.wfile.flush()
            self.count_visit()

    def send_file(self, body, ctype, cache="no-cache", entry=None):
        """Файл с меткой содержимого: браузер с той же меткой получает 304 без тела. Метка слабая (W/): сжатый
        и несжатый ответ — одно содержимое в разной упаковке, и сравнение If-None-Match по стандарту слабое."""
        etag = entry.etag if entry is not None else 'W/"%s"' % hashlib.sha256(body).hexdigest()[:16]
        headers = [("Cache-Control", cache), ("ETag", etag)]
        if etag_matches(self.headers.get("If-None-Match", ""), etag):
            return self.send(304, ctype=ctype, headers=headers)
        self.send(200, body, ctype, headers, entry)

    def not_found(self):
        """404: странице — короткая страница со ссылкой на главную, данным и API — текст, как раньше. Тело одно на все
        причины (нет такого игрока, профиль закрыт, не админ): закрытое неотличимо от несуществующего."""
        path = urllib.parse.urlsplit(self.path).path
        ext = os.path.splitext(path.rsplit("/", 1)[-1])[1].lower()
        if path.startswith(("/api/", "/admin/health")) or ext not in ("", ".html"):
            return self.send(404, b"not found\n")
        self.send(404, not_found_page(self.lang(), "").encode(), TYPES[".html"], [("Cache-Control", "no-store")])

    def cookie(self, name, value, max_age):
        c = f"{name}={value}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}"
        return ("Set-Cookie", c + ("; Secure" if self.server.cfg.base_url.startswith("https://") else ""))

    def redirect(self, url, headers=()):
        self.send(302, headers=[("Location", url), *headers])

    def json(self, obj):
        self.send(200, json.dumps(obj).encode(), JSON, [("Cache-Control", "no-store")])

    def lang(self, user=None):
        """Язык страницы: аккаунт, иначе cookie lang от переключателя сайта, иначе язык браузера."""
        return texts.pick(user, self.token("lang"), self.headers.get("Accept-Language"))

    def token(self, name):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c[name].value if name in c else ""

    def do_GET(self):
        self.extra, self.cache_scope = (), ""
        url = urllib.parse.urlsplit(self.path)
        db = LazyDB(self.server.cfg.db)
        # раздел для счёта гостей: считается только ответ 200/304 text/html (каркас сайта, главная, ожидание),
        # редиректы, 404, данные и статика — нет
        self.visit_section, self.visit_db = crm.section(url.path), db
        try:
            if url.path == "/auth/steam":
                state = secrets.token_urlsafe(16)
                query = urllib.parse.parse_qs(url.query)
                # после входа — на /link (привязка клиента); сам код дальше не едет: игрок вводит его из окна клиента
                to_link = "1" if query.get("link") == ["1"] or device_code(query.get("device", [""])[0]) else ""
                lang = query.get("lang", [""])[0]  # язык страницы, с которой пришли: для нового аккаунта
                # источник регистрации: src со ссылки главной (её Referer/utm), иначе utm/внешний Referer самого
                # входа; едет в той же cookie login_state (после точки) — новой cookie нет
                src = query.get("src", [""])[0]
                if not crm.SOURCE.fullmatch(src):
                    src = crm.source_of(self.headers.get("Referer"), url.query, self.own_host())
                # тестовый вход (только локальный сервер, dev_login_guard): сразу назад в тот же callback, что у Steam,
                # без openid.* — проверку подписи заменяет тестовый игрок; ?dev=cancel — как «Отмена» в Steam
                target = (steam.return_url(self.server.cfg.base_url, state)
                          + ("&openid.mode=cancel" if query.get("dev") == ["cancel"] else "")
                          if getattr(self.server, "dev_login", False) else steam.login_url(self.server.cfg.base_url, state))
                self.redirect(target,
                              [self.cookie("login_state", state + ("." + src if src else ""), 600),
                               self.cookie("login_device", to_link, 600),
                               self.cookie("login_lang", lang if lang in texts.LANGS else "", 600)])
            elif url.path == "/auth/steam/callback":
                self.callback(db, urllib.parse.parse_qs(url.query))
            elif url.path == "/api/me":
                now = int(time.time())
                u = user_of(db, self.token("sid"), now)
                if u is not None and u["beta"] is None and not u["deleted"] and beta.fill(db, now):
                    u = db.execute("SELECT * FROM users WHERE id=?", (u["id"],)).fetchone()  # место из очереди
                out = {"user": None if u is None else me(self.server.cfg, db, u, now)}
                if getattr(self.server, "dev_login", False):
                    out["dev_login"] = True
                self.json(out)
            elif url.path == "/api/me/heroes":
                u = user_of(db, self.token("sid"), int(time.time()))
                if u is None:
                    return self.send(401, b"login required\n")
                self.json({"heroes": pool_view(self.server.cfg, db, u)})
            elif url.path == "/api/me/export.zip":
                self.download(db)
            elif url.path == "/api/catalog":
                self.json(catalog(self.server.cfg))
            elif url.path == "/api/votes":
                u = user_of(db, self.token("sid"), int(time.time()))
                if u is None:
                    return self.send(401, b"login required\n")
                self.json(votes(db, u["id"]))
            elif url.path in ("/", "/en"):
                self.home(db, url)
            elif USER_PATH.match(url.path):
                account_id, rest = USER_PATH.match(url.path).groups()
                owner = db.execute("SELECT * FROM users WHERE account_id=?", (int(account_id),)).fetchone()
                if not accounts.can_read(owner, self.viewer(db)):
                    return self.not_found()  # закрытый профиль неотличим от несуществующего
                self.player(db, owner, rest, "/u/%d/" % owner["account_id"])
            elif SHARE_PATH.match(url.path):
                share, rest = SHARE_PATH.match(url.path).groups()
                owner = db.execute("SELECT * FROM users WHERE share_token=?", (share,)).fetchone()
                if owner is None or not accounts.can_read(owner, self.viewer(db), share):
                    return self.not_found()
                self.player(db, owner, rest, "/s/%s/" % share)
            elif STATUS_PATH.match(url.path):
                owner = db.execute("SELECT * FROM users WHERE account_id=?",
                                   (int(STATUS_PATH.match(url.path).group(1)),)).fetchone()
                if not accounts.can_read(owner, self.viewer(db)):
                    return self.not_found()
                self.json(status(db, owner["account_id"]))
            elif url.path == "/link":
                # ?code= (даже пустой) — пришёл из клиента: гостю кнопка входа; parse_qs без keep_blank_values его теряет
                self.link(db, urllib.parse.parse_qs(url.query, keep_blank_values=True).get("code", [None])[0])
            elif url.path == "/admin":
                u = user_of(db, self.token("sid"), int(time.time()))
                if not is_admin(self.server.cfg, u):
                    return self.not_found()  # страницу оператора чужим не показываем вовсе
                body = page("ru", "", admin.page(db, base_url=self.server.cfg.base_url, cfg=self.server.cfg),
                            texts.tr("ru", "admin.title")).replace(WHO, who(u, cabinet=False))  # только по-русски
                self.send(200, body.encode(), TYPES[".html"], [("Cache-Control", "no-store"),
                                                                ("X-Robots-Tag", "noindex")])
            elif url.path == "/admin/players" or ADMIN_PLAYER.match(url.path):
                self.admin_players(db, url)
            elif url.path == "/admin/health":
                self.health(db)
            elif url.path in ("/terms", "/privacy"):
                self.static("/", absolute=True)  # условия и конфиденциальность рисует сайт (#/terms, #/privacy)
            elif url.path.startswith("/join/"):  # неверный по виду код — тоже «приглашение не найдено», не общий 404
                m = JOIN_PATH.match(url.path)
                self.join(db, m.group(1) if m else None)
            elif CATALOG_PATH.match(url.path):
                self.catalog_file(url.path)
            elif url.path == "/healthz":
                db.execute("SELECT 1").fetchone()  # база жива; длину очереди видит только будильник (/admin/health)
                body = "ok\n"
                if url.query == "headers=1":
                    # служебное: запросившему — только его собственные заголовки прокси (выбор правила адреса клиента)
                    body += "".join(f"{k}: {self.headers.get(k, '-')}\n" for k in
                                    ("X-Forwarded-For", "X-Real-IP", "Forwarded", "X-Forwarded-Proto"))
                    body += f"peer: {self.client_address[0]}\naddr: {self.addr()}\n"
                self.send(200, body.encode(), headers=[("Cache-Control", "no-store")])
            else:
                self.static(url.path)
        finally:
            db.close()

    def admin_players(self, db, url):
        """/admin/players и /admin/players/<account_id>: только role=admin, иначе 404 (как /admin)."""
        u = user_of(db, self.token("sid"), int(time.time()))
        if not is_admin(self.server.cfg, u):
            return self.not_found()
        m = ADMIN_PLAYER.match(url.path)
        if m:
            inner = admin.card_html(self.server.cfg, db, int(m.group(1)))
            if inner is None:
                return self.not_found()
        else:
            inner = admin.players_html(self.server.cfg, db, {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()})
        body = page("ru", "", inner, texts.tr("ru", "admin.title")).replace(WHO, who(u, cabinet=False))
        self.send(200, body.encode(), TYPES[".html"], [("Cache-Control", "no-store"), ("X-Robots-Tag", "noindex")])

    def health(self, db):
        """GET /admin/health для будильника: под секретом DT_HEALTH_TOKEN (Bearer). Секрета нет или он не тот — 404,
        как у несуществующего пути."""
        secret = self.server.cfg.health_token
        if not secret or not hmac.compare_digest(self.bearer().encode(), secret.encode()):
            return self.not_found()
        now = int(time.time())
        oldest = db.execute("SELECT MIN(run_at) FROM jobs WHERE state='queued' AND run_at <= ?", (now,)).fetchone()[0]
        self.json({"failed_24h": db.execute("SELECT COUNT(*) FROM jobs WHERE state='failed' AND finished >= ?",
                                            (now - 86400,)).fetchone()[0],
                   "queued": db.execute("SELECT COUNT(*) FROM jobs WHERE state='queued'").fetchone()[0],
                   "oldest_queued_age": now - oldest if oldest is not None else 0,
                   **budget.health(db, now)})

    def join(self, db, code):
        """Ссылка приглашения /join/<код>: каркас сайта («Тебя пригласили»). Вошедшему — место сразу (и первый сбор,
        если согласие уже есть), гостю — код ждёт входа через Steam в cookie (7 дней). code=None — адрес не похож на
        код приглашения: тот же ответ 404, что и неизвестному коду, cookie не ставится."""
        now = int(time.time())
        u = user_of(db, self.token("sid"), now)
        row = db.execute("SELECT used_by FROM invites WHERE code=?", (code,)).fetchone() if code else None
        if row is None or row["used_by"] not in (None, u and u["id"]):
            # код неизвестен или погашен другим: не каркас «Тебя пригласили» (место всё равно не дадут), а объяснение
            lang = self.lang(u)
            body = join_bad_page(lang, self.path)
            if u is not None:
                body = body.replace(WHO, who(u, lang))
            return self.send(404, body.encode(), TYPES[".html"], [("Cache-Control", "no-store")])
        if u is not None:
            beta.grant(db, u["id"], now, code=code)
            u = db.execute("SELECT * FROM users WHERE id=?", (u["id"],)).fetchone()
            if beta.can_sync(u) and not db.execute("SELECT 1 FROM events WHERE account_id=? AND kind='synced' "
                                                   "LIMIT 1", (u["account_id"],)).fetchone():
                jobs.enqueue(db, "sync", str(u["account_id"]), now=now)
        else:
            self.extra = [self.cookie("join", code, JOIN_TTL)]
        self.static("/", absolute=True)

    def catalog_file(self, path):
        """Неизменяемая версия каталога для сборки клиента: /catalog/v<N>/index.json и /heroes/<id>.json."""
        version, rest = CATALOG_PATH.match(path).groups()
        full = os.path.join(self.server.cfg.data, "_catalog", version, *rest.split("/")) + ".json"
        try:
            entry = self.server.files.get(full)
        except OSError:
            return self.not_found()
        self.send_file(entry.body, JSON, "public, max-age=31536000, immutable", entry)

    def home(self, db, url):
        """Главная гостя. /en — всегда английская (её видят поиск и превью ссылок: они не шлют Accept-Language),
        / — по аккаунту, cookie lang и языку браузера. Cookie lang ставит только явный выбор в переключателе
        (/?lang=ru, /en?lang=en), сам заход на /en её не трогает. Язык нового аккаунта при входе с главной
        передаёт ссылка /auth/steam?lang=…"""
        u = user_of(db, self.token("sid"), int(time.time()))
        if u:
            return self.redirect("/u/%d/" % u["account_id"])
        chosen = urllib.parse.parse_qs(url.query).get("lang", [""])[0]  # явный выбор в переключателе RU/EN
        if url.path == "/en" and chosen == "ru":
            return self.redirect("/?lang=ru")
        lang = "en" if url.path == "/en" else chosen if chosen in texts.LANGS else self.lang()
        headers = [("Vary", "Cookie") if url.path == "/en" else ("Vary", "Accept-Language, Cookie")]
        if chosen in texts.LANGS and self.token("lang") != chosen:
            headers.append(self.lang_cookie(chosen))
        cfg = self.server.cfg
        src = crm.source_of(self.headers.get("Referer"), url.query, self.own_host())
        body = landing.page(lang, cfg.base_url, landing.example_url(cfg, db), cfg.site, src, beta.is_open(db))
        self.send(200, body.encode(), TYPES[".html"], headers)

    def lang_cookie(self, lang):
        """Cookie выбора языка без HttpOnly: переключатель в docs/app.js перезаписывает её из document.cookie,
        а HttpOnly-cookie скрипт перезаписать не может."""
        c = f"lang={lang}; SameSite=Lax; Path=/; Max-Age=31536000"
        return ("Set-Cookie", c + ("; Secure" if self.server.cfg.base_url.startswith("https://") else ""))

    def addr(self):
        """Адрес клиента — только как ключ счётчика частоты."""
        # Прокси alwaysdata (проверено 09.12.2026 через /healthz?headers=1) кладёт настоящий адрес в X-Real-IP и
        # перезаписывает присланный клиентом; X-Forwarded-For он не ставит и пропускает как есть — ему не верим.
        if self.server.cfg.trust_proxy:
            real = self.headers.get("X-Real-IP", "").strip()
            if real:
                return real
        return self.client_address[0]

    def limit_key(self, db, kind):
        """Ключ лимита «по адресу»: HMAC адреса, IPv6 — его сети /64 (rate_addr)."""
        return accounts.addr_key(db, kind, rate_addr(self.addr()))

    def own_host(self):
        return crm.host_of(self.server.cfg.base_url)

    def count_visit(self):
        """Гость на каркасе сайта (crm.count_visit) — после ответа, чтобы запись не задерживала страницу. Сбой
        записи только в журнал: счёт гостей не должен ломать сайт."""
        sec, self.visit_section = self.visit_section, None
        if not sec or self.command != "GET" or not crm.countable(self.headers):
            return
        try:
            crm.count_visit(self.visit_db, sec, self.addr(), self.headers.get("User-Agent", ""),
                            self.headers.get("Referer"), urllib.parse.urlsplit(self.path).query, self.own_host())
        except Exception as e:  # noqa: BLE001
            self.server.log("visit: %s" % type(e).__name__)

    def too_often(self):
        self.send(429, accounts.TOO_OFTEN.encode(), headers=[("Retry-After", "60")])

    def viewer(self, db):
        """Кто смотрит: пользователь по сессии или по токену устройства; иначе None."""
        return user_of(db, self.token("sid"), int(time.time())) or devices.user_of(db, self.bearer())

    def download(self, db):
        """Архив выгрузки: только владельцу под его входом и только 24 часа."""
        u = user_of(db, self.token("sid"), int(time.time()))
        if u is None:
            return self.send(401, b"login required\n")
        state = accounts.export_state(self.server.cfg, db, u["account_id"])
        if not state or not state.get("ready"):
            return self.not_found()
        with open(accounts.export_path(self.server.cfg, u["account_id"]), "rb") as f:
            body = f.read()
        self.send(200, body, "application/zip", [
            ("Cache-Control", "no-store"),
            ("Content-Disposition", 'attachment; filename="dotaimprove-%d.zip"' % u["account_id"])])

    def callback(self, db, query):
        if not accounts.allow(db, self.limit_key(db, "login"), 10, 60):
            return self.too_often()
        state, (mine, _, src) = query.get("state", [""])[0], self.token("login_state").partition(".")
        params = {k: v[0] for k, v in query.items() if k.startswith("openid.")}
        try:
            if len(query.get("state", ())) != 1 or not mine or not hmac.compare_digest(state.encode(), mine.encode()):
                raise steam.LoginError("state")
            if any(len(v) != 1 for k, v in query.items() if k.startswith("openid.")):
                raise steam.LoginError("повтор параметра")
            if params.get("openid.mode") == "cancel":  # игрок нажал «Отмена» в Steam
                return self.cancelled()
            if getattr(self.server, "dev_login", False):  # только локальный сервер (dev_login_guard в make_server)
                sid = self.server.dev_steam_id
            else:
                sid = steam.verify(params, self.server.cfg.base_url, db, self.server.opener, state=state)
        except steam.LoginError:
            return self.send(403, (texts.tr(self.lang(), "login.failed") + "\n").encode())
        chosen = self.token("login_lang")
        token = login(db, sid, int(time.time()), self.server.cfg.admins, self.server.cfg,
                      chosen if chosen in texts.LANGS else self.lang(), invite=self.token("join") or None,
                      source=src if crm.SOURCE.fullmatch(src) else None)
        if token is None:  # вход заблокирован администратором
            lang = self.lang()
            body = page(lang, "", error_note(texts.tr(lang, "login.banned"), "login-err"), texts.tr(lang, "login.title"))
            return self.send(403, body.encode(), TYPES[".html"], [("Cache-Control", "no-store")])
        self.redirect("/link" if self.token("login_device") else "/", [self.cookie("sid", token, SESSION_TTL),
                      self.cookie("login_state", "", 0), self.cookie("login_device", "", 0),
                      self.cookie("login_lang", "", 0), self.cookie("join", "", 0)])

    def cancelled(self):
        """Вход отменён в Steam: короткая страница с кнопкой «Войти снова» (код устройства ещё в cookie).
        Код 403, как у любого несостоявшегося входа: сессии нет."""
        lang = self.token("login_lang")
        lang = lang if lang in texts.LANGS else self.lang()
        again = "/auth/steam?" + urllib.parse.urlencode({"lang": lang, **({"link": "1"} if self.token("login_device") else {})})
        body = page(lang, "", '<p>%s</p><p><a class="btn" href="%s">%s</a></p>' % (
            texts.tr(lang, "login.cancelled"), html.escape(again), texts.tr(lang, "login.again")),
            texts.tr(lang, "login.title"))
        self.send(403, body.encode(), TYPES[".html"], [("Cache-Control", "no-store")])

    def link(self, db, code):
        """Страница привязки клиента; без входа — сначала вход. code — из адреса (клиент открывает /link?code=…):
        None — заход без кода. Код только решает, показать ли гостю кнопку входа; в поле он не подставляется
        (link_ask) — игрок вводит его сам из окна клиента."""
        now = int(time.time())
        u = user_of(db, self.token("sid"), now)
        back = "/link"
        if u is None:
            lang = self.lang()
            title = texts.tr(lang, "link.title")
            if code is not None:
                body = page(lang, "", '<p><a class="btn" href="/auth/steam?link=1">%s</a></p>' % texts.tr(
                    lang, "link.login"), title, back)
            else:  # заход без кода: объясняем, откуда берётся эта страница
                body = page(lang, "", "<p>%s</p>" % texts.tr(lang, "link.guest"), title, back)
            return self.send(200, body.encode(), TYPES[".html"], [("Cache-Control", "no-store")])
        lang = self.lang(u)
        self.send(200, link_ask(lang, back=back).replace(WHO, who(u, lang)).encode(), TYPES[".html"],
                  [("Cache-Control", "no-store")])

    def bearer(self):
        kind, _, token = self.headers.get("Authorization", "").partition(" ")
        return token.strip() if kind.lower() == "bearer" else ""

    def body(self):
        """Тело запроса как dict (JSON или форма) или None: слишком большое либо не разобралось."""
        size = self.headers.get("Content-Length") or "0"
        if not (size.isascii() and size.isdigit()) or int(size) > MAX_BODY:
            return None
        raw = self.rfile.read(int(size))
        try:
            if self.headers.get("Content-Type", "").startswith("application/json"):
                data = json.loads(raw or b"{}")
            else:
                data = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
        except (ValueError, RecursionError):  # [[[[… в пределах MAX_BODY: глубина, а не размер
            return None
        return data if isinstance(data, dict) else None

    def client_api(self, path, db, now):
        """Запросы настольного клиента: без cookie, поэтому без проверки Origin; вход — токен устройства."""
        data = self.body()
        if data is None:
            return self.send(400, b"bad request\n")
        if path in ("/api/v1/device/start", "/api/v1/device/poll") and not self.headers.get(
                "Content-Type", "").startswith("application/json"):  # простой кросс-сайтовый POST формы — мимо
            return self.send(415, b"json required\n")
        if path == "/api/v1/device/start":
            if not accounts.allow(db, self.limit_key(db, "device_start"), 5, 600, now):
                return self.too_often()
            out = devices.start(db, data.get("name"), now, self.limit_key(db, "device_pending"))
            if out is None:
                return self.send(429, b"too many codes\n")
            return self.json(dict(out, verify_url=self.server.cfg.base_url + "/link"))
        if path == "/api/v1/device/poll":
            code_key = "device_poll:" + devices._hash(str(data.get("device_code", "")))[:16]
            if not (accounts.allow(db, code_key, devices.POLL_PER_MIN, 60, now)
                    and accounts.allow(db, self.limit_key(db, "device_poll"), 120, 60, now)):
                return self.too_often()
            state, token = devices.poll(db, data.get("device_code", ""), now)
            if token:
                quota.trim_devices(db, devices._hash(token))  # не больше quota.MAX_DEVICES у аккаунта
            return self.json({"status": state, "token": token} if token else {"status": state})
        u = devices.user_of(db, self.bearer())
        if u is None:
            return self.send(401, b"device token required\n")
        # клиент на связи: день активности игрока (раз в сутки) и last_seen/версия устройства (раз в час или при
        # смене версии); версия — из полей, которые клиент уже шлёт (неудачное обновление версию не меняет)
        failed_update = data.get("kind") == "client_update" and data.get("ok") is not True
        crm.mark_user(db, u["id"], "client", now)
        crm.touch_device(db, devices._hash(self.bearer()), None if failed_update else crm.version_of(data), now)
        if path == "/api/v1/client/usage":
            return self.client_usage(db, u, data, now)
        if path == "/api/v1/client/me":
            return self.json(client_me(self.server.cfg, db, u))
        if path == "/api/v1/device/revoke":
            devices.revoke(db, self.bearer())
            return self.json({"ok": True})
        match_id = data.get("match_id")  # /api/v1/client/match_end
        if type(match_id) is not int or not 0 < match_id < 2 ** 53:
            return self.send(400, b"bad match_id\n")
        if not accounts.allow(db, quota.match_end_key(u["account_id"]), quota.MATCH_END_PER_HOUR, 3600, now):
            return self.too_often()
        db.execute("UPDATE users SET last_seen=? WHERE id=?", (now, u["id"]))
        if not beta.can_sync(u):  # без места или согласия сбора нет; клиенту — успех (не копит очередь) и причина
            reason = "consent" if not u["consent_version"] else "seat"
            return self.json({"ok": True, "queued": False, "reason": reason})
        pipeline.match_ended(db, u["account_id"], match_id)
        self.json({"ok": True})

    def client_usage(self, db, u, data, now):
        """Событие статистики от клиента: только виды клиента и только поля из белого списка."""
        kind = data.get("kind")
        props = usage.clean(kind, data) if kind in usage.CLIENT_KINDS else None
        if props is None:
            return self.send(400, b"bad event\n")
        device = devices._hash(self.bearer())[:16]
        ok = (accounts.allow(db, "usage_err:" + device, 20, 86400, now) if kind == "client_error"
              else accounts.allow(db, "usage_dev:" + device, 60, 3600, now))
        if not ok:
            return self.too_often()
        if kind != "game_link":  # связь с игрой — только отметка gsi_ok ниже, в сырую статистику не пишется
            usage.record(db, u["id"], kind, props, now)
        if kind in ("overlay_match", "game_link") and not db.execute("SELECT 1 FROM events WHERE account_id=? AND kind='gsi_ok' "
                                                      "LIMIT 1", (u["account_id"],)).fetchone():
            pipeline.event(db, u["account_id"], "gsi_ok", now=now)  # клиент впервые увидел игру: Dota настроена
        self.json({"ok": True})

    def site_usage(self, db, now):
        """Событие статистики с сайта: гость пишется без user_id. Предел — на сессию или, у гостя, на адрес."""
        data = self.body()
        kind = (data or {}).get("kind")
        props = usage.clean(kind, data) if kind in usage.SITE_KINDS else None
        if props is None:
            return self.send(400, b"bad event\n")
        u = user_of(db, self.token("sid"), now)
        key = "usage:u%d" % u["id"] if u else self.limit_key(db, "usage")
        if not accounts.allow(db, key, 60, 3600, now):
            return self.too_often()
        usage.record(db, u["id"] if u else None, kind, props, now)
        self.json({"ok": True})

    def player(self, db, owner, rest, base):
        """Страница игрока: тот же сайт из docs/, а его data/*.json — из каталога игрока. Доступ уже проверен
        can_read; base — адрес страницы (/u/<id>/ или /s/<токен>/)."""
        account_id = owner["account_id"]
        if rest is None:
            return self.redirect(base)
        if owner["visibility"] != "public":
            # чужие кэши не хранят закрытое, а ссылка со share_token не уходит на CDN картинок в Referer
            self.extra = [("Referrer-Policy", "no-referrer")]
            self.cache_scope = "private, "
        folder = pipeline.player_dir(self.server.cfg, account_id)
        own = "p%d" % account_id
        if rest.startswith("/data/"):
            stem = rest[6:-5] if rest.endswith(".json") else ""
            path = os.path.join(folder, stem + ".json")
            if stem not in DATA_FILES + (own,) or not (os.path.isfile(path) or stem == "votes"):
                return self.not_found()
            try:
                entry = self.server.files.get(path)
            except OSError:  # votes.json ещё нет (или файл исчез между проверкой и чтением)
                return self.send_file(b"{}", JSON, self.cache_scope + "no-cache")
            return self.send_file(entry.body, JSON, self.cache_scope + "no-cache", entry)
        if rest in ("/", "/index.html") and not os.path.isfile(os.path.join(folder, own + ".json")):
            viewer = user_of(db, self.token("sid"), int(time.time()))
            if viewer and viewer["id"] == owner["id"]:
                # своему — каркас сайта: согласие, лист ожидания, «ищем матчи» и ошибку сбора он рисует по /api/me
                # и /api/u/<id>/status; чужим — прежние серверные страницы
                return self.static(rest, absolute=True, extra=NO_SNAPSHOT)
            activity = status(db, account_id)
            error = activity["error"]
            lang = self.lang(viewer)
            if error:
                error = "<p>%s</p>" % html.escape(texts.tr(lang, "err." + activity["error_code"])
                                                  + (texts.tr(lang, "err.retry") if activity["retry"] else ""))
            build = waiting_page if activity["queued"] or activity["followup"] else import_failed_page
            message = build(lang, error or "")
            if viewer and viewer["account_id"] == account_id:
                message = message.replace(WHO, who(viewer, lang))
            return self.send(200, message.encode(), TYPES[".html"], [("Cache-Control", "no-store")])
        self.static(rest, absolute=rest in ("/", "/index.html"))

    extra = ()          # заголовки ответа для закрытого профиля
    visit_section = None  # раздел сайта для счёта гостей (do_GET), см. count_visit
    cache_scope = ""

    def static(self, path, absolute=False, extra=()):
        """Файл сайта из docs/; absolute — index.html профиля: скрипт и стили по абсолютным адресам (ABSOLUTE)."""
        site = os.path.realpath(self.server.cfg.site)
        rel = urllib.parse.unquote(path).lstrip("/\\") or "index.html"
        try:
            full = os.path.realpath(os.path.join(site, rel))
            inside = os.path.commonpath([site, full]) == site and os.path.isfile(full)
        except ValueError:  # нулевой байт или другой диск
            inside = False
        if not inside:
            return self.not_found()
        try:
            entry = self.server.files.get(full)
        except OSError:
            return self.not_found()
        body = entry.body
        if absolute:
            for old, new in ABSOLUTE + extra:
                body = body.replace(old, new)
            entry = None  # другое тело — своя метка; index.html меньше 1 КБ, сжимать нечего
        # Адрес с номером версии (app.js?v=12) меняется при выкладке, такой файл браузер хранит долго.
        cache = "public, max-age=31536000, immutable" if "?v=" in self.path else "no-cache"
        self.send_file(body, TYPES.get(os.path.splitext(full)[1].lower(), "application/octet-stream"), cache, entry)

    def do_POST(self):
        self.close_connection = True
        path, now = urllib.parse.urlsplit(self.path).path, int(time.time())
        if path in CLIENT_PATHS:
            db = dbm.connect(self.server.cfg.db)
            try:
                return self.client_api(path, db, now)
            finally:
                db.close()
        if not self.same_origin():
            return
        token = self.token("sid")
        if path == "/api/usage":
            db = dbm.connect(self.server.cfg.db)
            try:
                return self.site_usage(db, now)
            finally:
                db.close()
        if path not in ("/api/logout", "/api/sync", "/api/device/approve", "/api/device/revoke", "/api/vote",
                        "/api/me/export", "/api/me/delete", "/api/me/undelete", "/api/me/consent", "/admin/invites", "/admin/beta",
                        "/api/lang") and not ADMIN_PLAYER_POST.match(path):
            return self.not_found()
        db = dbm.connect(self.server.cfg.db)
        try:
            if path == "/api/logout":
                if token:
                    db.execute("DELETE FROM sessions WHERE token_hash=?", (_hash(token),))
                if self.headers.get("Content-Type", "").startswith("application/x-www-form-urlencoded"):
                    return self.send(303, headers=[("Location", "/"), self.cookie("sid", "", 0)])  # форма из шапки
                return self.send(200, b'{"ok": true}', JSON, [self.cookie("sid", "", 0)])
            if path == "/api/lang":  # переключатель RU/EN служебных страниц (форма, без скрипта)
                data = self.body() or {}
                code = data.get("lang", "")
                if code not in texts.LANGS:
                    return self.send(400, b"bad lang\n")
                back = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("back", [""])[0]
                if not back:  # страница 404: адрес возврата — из Referer, только этого же сайта
                    ref = self.headers.get("Referer", "")
                    if ref.startswith(self.server.cfg.base_url + "/"):
                        back = ref[len(self.server.cfg.base_url):]
                u = user_of(db, token, now)
                if u is not None and u["lang"] != code:
                    accounts.update_settings(db, u, {"lang": code})
                return self.send(303, headers=[("Location", back if BACK.fullmatch(back) else "/"),
                                               self.lang_cookie(code)])
            u = user_of(db, token, now)
            if u is None:
                return self.send(401, b"login required\n")
            if path == "/api/device/approve":
                if not accounts.allow(db, "approve:%d" % u["id"], 20, 600, now):  # перебор кодов под своим входом
                    return self.too_often()
                code = str((self.body() or {}).get("code", ""))
                ok = devices.approve(db, code, u["id"], now)
                lang = self.lang(u)
                if not ok:  # та же форма с ошибкой и введённым кодом: игрок поправит опечатку, не набирая заново
                    note = error_note(texts.tr(lang, "link.notfound" if code.strip() else "link.empty"))
                    return self.send(410 if code.strip() else 400, link_ask(lang, note, code, "/link").replace(
                        WHO, who(u, lang)).encode(), TYPES[".html"], [("Cache-Control", "no-store")])
                # дальше игроку в кабинет: там согласие с условиями, без него сбор не идёт
                text = "<p>%s</p>%s<p><a class=\"btn\" href=\"/u/%d/\">%s</a></p>" % (
                    texts.tr(lang, "link.done"),
                    "" if u["consent_version"] else '<p class="muted">%s</p>' % texts.tr(lang, "link.consent"),
                    u["account_id"], texts.tr(lang, "link.cabinet"))
                body = page(lang, "", text, texts.tr(lang, "link.title")).replace(WHO, who(u, lang))
                return self.send(200, body.encode(), TYPES[".html"])
            if path == "/api/device/revoke":
                data = self.body() or {}
                did = data.get("id")
                ok = type(did) is int and 0 < did < 2 ** 63 and devices.revoke_own(db, did, u["id"])
                return self.send(200, b'{"ok": true}', JSON) if ok else self.not_found()
            if path == "/api/vote":
                return self.vote(db, u, self.body(), now)
            if path == "/api/me/export":
                if not accounts.allow(db, "export:%d" % u["account_id"], 3, 3600, now):
                    return self.too_often()
                jobs.enqueue(db, "export", str(u["account_id"]), now=now)
                return self.json({"ok": True, "export": accounts.export_state(self.server.cfg, db, u["account_id"], now)})
            if path == "/api/me/delete":
                accounts.request_delete(db, u, now)
                return self.send(200, json.dumps({"ok": True, "purge": now + accounts.PURGE_AFTER}).encode(), JSON,
                                 [self.cookie("sid", "", 0)])
            if path == "/api/me/undelete":
                if accounts.undelete(db, u["id"], now):
                    beta.after_undelete(db, u["id"], now)
                return self.json({"ok": True})
            if path == "/api/me/consent":
                return self.consent(db, u, now)
            if path == "/admin/beta":  # переключатель «Открыть набор / Закрыть набор»
                if not is_admin(self.server.cfg, u):
                    return self.not_found()
                value = (self.body() or {}).get("open")
                if value not in ("0", "1"):
                    return self.send(400, b"bad request\n")
                beta.set_open(db, value == "1")
                if value == "1":
                    beta.fill(db, now)
                return self.send(303, headers=[("Location", "/admin")])
            if path == "/admin/invites":
                if not is_admin(self.server.cfg, u):
                    return self.not_found()
                beta.create_invite(db, (self.body() or {}).get("note"), now)
                return self.send(303, headers=[("Location", "/admin")])
            if ADMIN_PLAYER_POST.match(path):
                return self.admin_player_post(db, u, path, now)
            if not beta.can_sync(u):  # ручной сбор — только с местом и согласием
                return self.send(403, b"consent required\n" if u["beta"] is not None else b"no seat\n")
            key = str(u["account_id"])  # собрать свои матчи вне расписания, не чаще раза в минуту
            if (db.execute("SELECT 1 FROM jobs WHERE kind='sync' AND key=? AND created > ?", (key, now - 60)).fetchone()
                    or not accounts.allow(db, "sync:" + key, 1, 60, now)):
                return self.send(429, b"too often\n")
            if quota.sync_pending(db, u["account_id"]):  # сбор уже ждёт — второй не ставим
                return self.json({"ok": True, "queued": True})
            if not accounts.allow(db, quota.manual_key(u["account_id"]), quota.MANUAL_PER_DAY, 86400, now):
                return self.send(429, b"too often\n")
            jobs.enqueue(db, "sync", key, now=now)
            self.send(200, b'{"ok": true}', JSON)
        finally:
            db.close()

    def admin_player_post(self, db, u, path, now):
        """Формы карточки игрока: статус CRM и заметка. Только admin (иначе 404); Origin уже проверен."""
        if not is_admin(self.server.cfg, u):
            return self.not_found()
        account_id, action = ADMIN_PLAYER_POST.match(path).groups()
        player = db.execute("SELECT id, steam_id FROM users WHERE account_id=?", (int(account_id),)).fetchone()
        if player is None:
            return self.not_found()
        data = self.body() or {}
        if action == "seat":  # забрать место: игрок в конец листа ожидания
            ok = beta.take_seat(db, player["id"], now)
        elif action == "ban":  # ban=1 — заблокировать вход, ban=0 — снять блокировку; админов из списка — нельзя
            ok = (data.get("ban") in ("0", "1") and player["steam_id"] not in self.server.cfg.admins
                  and beta.ban(db, player["id"], now, data.get("ban") == "1"))
        elif action == "status":
            ok = crm.set_status(db, player["id"], data.get("status"))
        else:
            ok = crm.add_note(db, player["id"], data.get("text"), now)
        if not ok:
            return self.send(400, b"bad request\n")
        self.send(303, headers=[("Location", "/admin/players/%d" % int(account_id))])

    def consent(self, db, u, now):
        """POST /api/me/consent {"version": …}: согласие с условиями; с местом — сразу первый сбор."""
        error = beta.consent(db, u, (self.body() or {}).get("version"))
        if error:
            return self.send(400, (error + "\n").encode())
        u = db.execute("SELECT * FROM users WHERE id=?", (u["id"],)).fetchone()
        if beta.can_sync(u) and not db.execute("SELECT 1 FROM events WHERE account_id=? AND kind='synced' LIMIT 1",
                                               (u["account_id"],)).fetchone():
            jobs.enqueue(db, "sync", str(u["account_id"]), now=now)
        self.json({"ok": True, "user": me(self.server.cfg, db, u, now)})

    def same_origin(self):
        """Изменяющий запрос с cookie: Origin сервиса и тело в пределах; иначе ответ уже отправлен."""
        if self.headers.get("Origin") != self.server.cfg.base_url:
            self.send(403, b"bad origin\n")
            return False
        size = self.headers.get("Content-Length") or "0"
        if not (size.isascii() and size.isdigit()) or int(size) > MAX_BODY:
            self.send(413, b"too large\n")
            return False
        return True

    def do_PUT(self):
        """Настройки кабинета: PUT /api/me/settings и PUT /api/me/heroes."""
        self.close_connection = True
        path, now = urllib.parse.urlsplit(self.path).path, int(time.time())
        if path not in ("/api/me/settings", "/api/me/heroes"):
            return self.other()
        if not self.same_origin():
            return
        db = dbm.connect(self.server.cfg.db)
        try:
            u = user_of(db, self.token("sid"), now)
            if u is None:
                return self.send(401, b"login required\n")
            data = self.body()
            if data is None:
                return self.send(400, b"bad request\n")
            if path == "/api/me/settings":
                error = accounts.update_settings(db, u, data)
            else:
                cfg = self.server.cfg
                error = accounts.set_pool(db, u, data.get("heroes"), accounts.catalog_index(cfg),
                                          lambda hid, item: accounts.build_ok(cfg, hid, item))
                # личный конфиг пересоберёт ближайший сбор; уже ждёт сбор — второй не ставим, ручных — не больше
                # quota.MANUAL_PER_DAY в сутки (дальше пул подхватит плановый сбор)
                if (error is None and beta.can_sync(u) and not quota.sync_pending(db, u["account_id"])
                        and accounts.allow(db, quota.manual_key(u["account_id"]), quota.MANUAL_PER_DAY, 86400, now)):
                    jobs.enqueue(db, "sync", str(u["account_id"]), now=now)
            if error:
                return self.send(400, (error + "\n").encode())
            u = db.execute("SELECT * FROM users WHERE id=?", (u["id"],)).fetchone()
            self.json({"ok": True, "user": me(self.server.cfg, db, u, now)})
        finally:
            db.close()

    def vote(self, db, u, data, now):
        """Голос A/B за разбор матча игрока; повторный голос за тот же матч и эксперимент заменяет прежний."""
        data = data or {}
        match_id, value, exp, models = (data.get(k) for k in ("match_id", "value", "exp", "models"))
        models = "" if models is None else models
        mine = pipeline.matches(self.server.cfg, u["account_id"]) or []
        if (type(match_id) is not int or value not in VOTE_VALUES or type(exp) is not str or exp not in vote_exps()
                or type(models) is not str or len(models) > 120 or not any(m.get("id") == match_id for m in mine)):
            return self.send(400, b"bad vote\n")
        db.execute("INSERT INTO votes(user_id, match_id, exp, value, models, t) VALUES (?, ?, ?, ?, ?, ?) "
                   "ON CONFLICT(user_id, match_id, exp) DO UPDATE SET value=excluded.value, models=excluded.models, "
                   "t=excluded.t", (u["id"], match_id, exp, value, models, now))
        self.send(200, b'{"ok": true}', JSON)

    def other(self):
        self.send(405, b"method not allowed\n", headers=[("Allow", "GET, HEAD, POST, PUT")])

    def do_HEAD(self):
        """HEAD — как GET без тела (мониторы доступности, проверка ссылок), но только для страниц, статики и данных
        игрока: /api/*, вход и служебные страницы с побочными действиями — 405, как раньше."""
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith(("/api/", "/auth/", "/admin", "/join/")) or path == "/link":
            return self.other()
        self.do_GET()

    do_DELETE = do_PATCH = do_OPTIONS = other


class Server(ThreadingHTTPServer):
    BUSY = (b"HTTP/1.1 503 Service Unavailable\r\nServer: DotaImprove\r\nContent-Type: text/plain; charset=utf-8\r\n"
            b"Content-Length: 5\r\nRetry-After: 5\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\nbusy\n")

    DRAIN_SECONDS = 0.5   # сколько ждать, пока отказанный клиент дошлёт запрос и закроет своё направление
    DRAIN_MAX = 256       # отказанных соединений на дочитывании сразу; сверх — закрываем сразу (под select на Windows)

    def __init__(self, address, handler, max_conn=MAX_CONN):
        if ":" in address[0]:  # IPv6: так слушают за прокси площадки (alwaysdata выдаёт $IP вида ::)
            self.address_family = socket.AF_INET6
        self.slots = threading.BoundedSemaphore(max_conn)
        self._draining = []   # [(сокет, срок)] — отказы 503, ждущие дочитывания
        self._drain_lock = threading.Lock()
        self._drain_wake = threading.Event()
        self._drainer = None
        self._closed = False
        super().__init__(address, handler)

    def server_close(self):
        super().server_close()
        with self._drain_lock:
            self._closed = True
            pending, self._draining = self._draining, []
        self._drain_wake.set()
        for sock, _ in pending:
            sock.close()

    def process_request(self, request, client_address):
        """Поток на соединение, но не больше max_conn сразу: сверх — 503 из цикла приёма, без своего потока (сотни
        медленных соединений иначе съели бы память площадки в 256 МБ); дочитывает отказы один общий поток."""
        if not self.slots.acquire(blocking=False):
            self.refuse(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def refuse(self, request):
        """503 и FIN, а закрытие — после дочитывания запроса одним общим потоком. Закрыть сокет с непрочитанным
        запросом — это RST, и клиент (Windows — всегда) теряет уже присланный ему ответ."""
        try:
            request.settimeout(1)
            request.sendall(self.BUSY)
            request.shutdown(socket.SHUT_WR)
            request.setblocking(False)
        except OSError:
            request.close()
            return
        with self._drain_lock:
            if self._closed or len(self._draining) >= self.DRAIN_MAX:
                request.close()
                return
            self._draining.append((request, time.monotonic() + self.DRAIN_SECONDS))
            if self._drainer is None:
                self._drainer = threading.Thread(target=self._drain_loop, name="drain-503", daemon=True)
                self._drainer.start()
        self._drain_wake.set()

    def _drain_loop(self):
        while True:
            with self._drain_lock:
                if self._closed:
                    return
                items = list(self._draining)
                if not items:
                    self._drain_wake.clear()
            if not items:
                self._drain_wake.wait()
                continue
            try:
                readable = set(select.select([sock for sock, _ in items], [], [], 0.05)[0])
            except (OSError, ValueError):
                readable = {sock for sock, _ in items}  # сокет уже негоден — recv ниже скажет, какой
            now = time.monotonic()
            done = []
            for sock, deadline in items:
                finished = now >= deadline
                if sock in readable:
                    try:
                        if not sock.recv(65536):
                            finished = True  # клиент закрыл своё направление: запрос прочитан
                    except (BlockingIOError, InterruptedError):
                        pass
                    except OSError:
                        finished = True
                if finished:
                    done.append((sock, deadline))
            with self._drain_lock:
                self._draining = [item for item in self._draining if item not in done]
            for sock, _ in done:
                try:
                    sock.close()
                except OSError:
                    pass

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def make_server(cfg, opener=None, log=print):
    """Сервер на cfg.host:cfg.port (по умолчанию 127.0.0.1; порт 0 — случайный); база уже мигрирована."""
    dev_steam_id = dev_login_guard(cfg)  # до всего остального: флаг не на localhost — старта нет
    os.makedirs(os.path.dirname(os.path.abspath(cfg.db)), exist_ok=True)
    db = dbm.connect(cfg.db)
    dbm.migrate(db)
    db.close()
    srv = Server((getattr(cfg, "host", "127.0.0.1"), cfg.port), Handler)
    srv.daemon_threads = True
    srv.cfg, srv.opener, srv.log, srv.files = cfg, opener, log, FileCache()
    srv.dev_login, srv.dev_steam_id = dev_steam_id is not None, dev_steam_id
    if srv.dev_login:
        log(f"ВНИМАНИЕ: тестовый вход без Steam (DT_DEV_LOGIN), игрок {dev_steam_id}; только для локальной проверки")
    return srv
