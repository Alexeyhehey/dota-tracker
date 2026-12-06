"""HTTP-сервер: вход через Steam, сессии, /api/me, статический сайт из docs/."""
import hashlib
import hmac
import json
import mimetypes
import os
import secrets
import time
import urllib.parse
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from . import db as dbm
from . import steam

ROOT = Path(__file__).resolve().parent.parent
SESSION_TTL = 30 * 86400
MAX_BODY = 64 * 1024
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".txt": "text/plain; charset=utf-8"}


def config(env=os.environ):
    cache = ROOT / ".cache" / "server"
    return SimpleNamespace(
        base_url=env.get("DT_BASE_URL", "http://127.0.0.1:8080").rstrip("/"),
        port=int(env.get("DT_PORT", 8080)), db=env.get("DT_DB", str(cache / "dota.db")),
        data=env.get("DT_DATA", str(cache / "data")), site=ROOT / "docs",
        admins={int(s) for s in env.get("DT_ADMIN_STEAM_IDS", "").replace(" ", "").split(",") if s})


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def login(db, steam_id, now):
    """Создаёт или обновляет пользователя, открывает сессию; возвращает токен для cookie."""
    db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (?, ?, ?, ?) "
               "ON CONFLICT(steam_id) DO UPDATE SET last_seen=excluded.last_seen",
               (steam_id, steam.account_id(steam_id), now, now))
    uid = db.execute("SELECT id FROM users WHERE steam_id=?", (steam_id,)).fetchone()[0]
    db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions(token_hash, user_id, expires) VALUES (?, ?, ?)",
               (_hash(token), uid, now + SESSION_TTL))
    return token


def user_of(db, token, now):
    """Пользователь по токену сессии или None (нет сессии, неверный токен, срок вышел)."""
    if not token:
        return None
    return db.execute("SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                      "WHERE s.token_hash=? AND s.expires > ?", (_hash(token), now)).fetchone()


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # чтение сокета
    server_version = "dota-tracker"

    def log_request(self, code="-", size="-"):  # путь без параметров: в них openid.* и state
        self.server.log(f"{self.command} {urllib.parse.urlsplit(self.path).path} {code}")

    def log_message(self, fmt, *args):
        self.server.log(fmt % args)

    def send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def cookie(self, name, value, max_age):
        c = f"{name}={value}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}"
        return ("Set-Cookie", c + ("; Secure" if self.server.cfg.base_url.startswith("https://") else ""))

    def redirect(self, url, headers=()):
        self.send(302, headers=[("Location", url), *headers])

    def json(self, obj):
        self.send(200, json.dumps(obj).encode(), "application/json; charset=utf-8", [("Cache-Control", "no-store")])

    def token(self, name):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c[name].value if name in c else ""

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        db = dbm.connect(self.server.cfg.db)
        try:
            if url.path == "/auth/steam":
                state = secrets.token_urlsafe(16)
                self.redirect(steam.login_url(self.server.cfg.base_url, state),
                              [self.cookie("login_state", state, 600)])
            elif url.path == "/auth/steam/callback":
                self.callback(db, urllib.parse.parse_qs(url.query))
            elif url.path == "/api/me":
                u = user_of(db, self.token("sid"), int(time.time()))
                self.json({"user": None if u is None else {
                    "account_id": u["account_id"], "steam_id": str(u["steam_id"]), "name": u["name"],
                    "admin": u["steam_id"] in self.server.cfg.admins}})
            elif url.path == "/healthz":
                n = db.execute("SELECT COUNT(*) FROM jobs WHERE state='queued'").fetchone()[0]
                self.send(200, f"ok queued={n}\n".encode())
            else:
                self.static(url.path)
        finally:
            db.close()

    def callback(self, db, query):
        state, mine = query.get("state", [""])[0], self.token("login_state")
        params = {k: v[0] for k, v in query.items() if k.startswith("openid.")}
        try:
            if not mine or not hmac.compare_digest(state.encode(), mine.encode()):
                raise steam.LoginError("state")
            if any(len(v) != 1 for k, v in query.items() if k.startswith("openid.")):
                raise steam.LoginError("повтор параметра")
            sid = steam.verify(params, self.server.cfg.base_url, db, self.server.opener)
        except steam.LoginError:
            return self.send(403, "Вход не удался. Попробуйте ещё раз.\n".encode())
        token = login(db, sid, int(time.time()))
        self.redirect("/", [self.cookie("sid", token, SESSION_TTL), self.cookie("login_state", "", 0)])

    def static(self, path):
        site = os.path.realpath(self.server.cfg.site)
        rel = urllib.parse.unquote(path).lstrip("/\\") or "index.html"
        try:
            full = os.path.realpath(os.path.join(site, rel))
            inside = os.path.commonpath([site, full]) == site and os.path.isfile(full)
        except ValueError:  # нулевой байт или другой диск
            inside = False
        if not inside:
            return self.send(404, b"not found\n")
        with open(full, "rb") as f:
            body = f.read()
        self.send(200, body, TYPES.get(os.path.splitext(full)[1].lower(), "application/octet-stream"))

    def do_POST(self):
        self.close_connection = True
        if self.headers.get("Origin") != self.server.cfg.base_url:
            return self.send(403, b"bad origin\n")
        size = self.headers.get("Content-Length") or "0"
        if not size.isdigit() or int(size) > MAX_BODY:
            return self.send(413, b"too large\n")
        if urllib.parse.urlsplit(self.path).path != "/api/logout":
            return self.send(404, b"not found\n")
        db = dbm.connect(self.server.cfg.db)
        try:
            token = self.token("sid")
            if token:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (_hash(token),))
        finally:
            db.close()
        self.send(200, b'{"ok": true}', "application/json; charset=utf-8", [self.cookie("sid", "", 0)])

    def other(self):
        self.send(405, b"method not allowed\n", headers=[("Allow", "GET, POST")])

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = other


def make_server(cfg, opener=None, log=print):
    """Сервер на 127.0.0.1:cfg.port (0 — случайный); база уже мигрирована."""
    os.makedirs(os.path.dirname(os.path.abspath(cfg.db)), exist_ok=True)
    db = dbm.connect(cfg.db)
    dbm.migrate(db)
    db.close()
    srv = ThreadingHTTPServer(("127.0.0.1", cfg.port), Handler)
    srv.daemon_threads = True
    srv.cfg, srv.opener, srv.log = cfg, opener, log
    return srv
