"""Тесты server/: база, вход через Steam, сессии, статика, очередь. Без сети (кроме 127.0.0.1)."""
import gzip
import http.client
import io
import json
import os
import re
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.parse

from unittest.mock import patch

from server import app, beta, db as dbm, devices, jobs, pipeline, steam

STEAM_ID = 76561198000000042
OPENID = "http://specs.openid.net/auth/2.0"


class FakeOpener:
    """Подмена urllib-opener: отвечает как Steam на check_authentication и запоминает запросы."""

    def __init__(self, answer="ns:%s\nis_valid:true\n" % OPENID):
        self.answer, self.requests = answer, []

    def open(self, req, timeout=None):
        self.requests.append(req)
        return io.BytesIO(self.answer.encode())


def nonce(offset=0, tail="abc"):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + offset)) + tail


def openid_params(base, **over):
    p = {"openid.ns": OPENID, "openid.mode": "id_res", "openid.op_endpoint": steam.PROVIDER,
         "openid.claimed_id": f"https://steamcommunity.com/openid/id/{STEAM_ID}",
         "openid.identity": f"https://steamcommunity.com/openid/id/{STEAM_ID}",
         "openid.return_to": base + "/auth/steam/callback?state=s1", "openid.response_nonce": nonce(),
         "openid.assoc_handle": "1234", "openid.sig": "x",
         "openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle"}
    p.update(over)
    return {k: v for k, v in p.items() if v is not None}


class ServerCase(unittest.TestCase):
    ENV = {}  # добавка к окружению сервера (например DT_DEV_LOGIN в test_dev_login)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows: поток последнего запроса ещё держит базу
        self.addCleanup(self.tmp.cleanup)
        self.logs = []
        self.opener = FakeOpener()
        cfg = app.config({"DT_PORT": "0", "DT_DB": os.path.join(self.tmp.name, "t.db"),
                          "DT_ADMIN_STEAM_IDS": str(STEAM_ID), **self.ENV})
        self.srv = app.make_server(cfg, self.opener, self.logs.append)
        self.port = self.srv.server_address[1]
        cfg.base_url = self.base = f"http://127.0.0.1:{self.port}"
        t = threading.Thread(target=self.srv.serve_forever, args=(0.05,))
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.db = dbm.connect(cfg.db)
        self.addCleanup(self.db.close)

    def req(self, path, method="GET", headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body, headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, r, data

    def callback(self, params, state="s1", cookie_state="s1"):
        q = urllib.parse.urlencode({**params, "state": state})
        return self.req("/auth/steam/callback?" + q, headers={"Cookie": f"login_state={cookie_state}"})

    def count(self, table):
        return self.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def login(self, consent=True):
        """Вход STEAM_ID (admin — место в бете есть). consent — игрок сразу соглашается с условиями, как на сайте
        после первого входа: тогда сбор ставится (без согласия sync не ставится — tests/backend/test_beta.py)."""
        status, r, _ = self.callback(openid_params(self.base))
        self.assertEqual(status, 302)
        cookie = [v for k, v in r.getheaders() if k == "Set-Cookie" and v.startswith("sid=")][0]
        sid = cookie.split(";")[0].split("=", 1)[1]
        if consent:
            status = self.req("/api/me/consent", "POST", {"Cookie": "sid=" + sid, "Origin": self.base,
                                                          "Content-Type": "application/json"},
                              json.dumps({"version": beta.CONSENT_VERSION}))[0]
            self.assertEqual(status, 200)
        return sid


class TestBind(unittest.TestCase):
    """Адрес и порт, на которых слушает сервер: свой компьютер по умолчанию, площадка задаёт свои."""

    def test_defaults_to_loopback(self):
        cfg = app.config({})
        self.assertEqual((cfg.host, cfg.port), ("127.0.0.1", 8080))

    def test_platform_port_and_explicit_port(self):
        self.assertEqual(app.config({"PORT": "8123"}).port, 8123)
        self.assertEqual(app.config({"PORT": "8123", "DT_PORT": "9000"}).port, 9000)
        self.assertEqual(app.config({"DT_HOST": "::"}).host, "::")

    @unittest.skipUnless(socket.has_ipv6, "нет IPv6")
    def test_serves_on_ipv6(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = app.config({"DT_HOST": "::1", "DT_PORT": "0", "DT_DB": os.path.join(tmp, "t.db")})
            try:
                srv = app.make_server(cfg, log=lambda _line: None)
            except OSError:
                self.skipTest("IPv6 выключен на этой машине")
            t = threading.Thread(target=srv.serve_forever, args=(0.05,))
            t.start()
            try:
                c = http.client.HTTPConnection("::1", srv.server_address[1], timeout=5)
                c.request("GET", "/healthz")
                r = c.getresponse()
                self.assertEqual((r.status, r.read()), (200, b"ok\n"))
                c.close()
            finally:
                srv.shutdown()
                t.join()
                srv.server_close()


class TestDb(unittest.TestCase):
    def test_migrate_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            db = dbm.connect(os.path.join(d, "a.db"))
            dbm.migrate(db)
            dbm.migrate(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"users", "sessions", "devices", "nonces", "jobs", "events", "kv"} <= names)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            db.close()


class TestLogin(ServerCase):
    def test_full_login(self):
        status, r, _ = self.req("/auth/steam")
        self.assertEqual(status, 302)
        loc = urllib.parse.urlsplit(r.getheader("Location"))
        q = dict(urllib.parse.parse_qsl(loc.query))
        self.assertEqual(loc.scheme + "://" + loc.netloc + loc.path, steam.PROVIDER)
        self.assertEqual(q["openid.mode"], "checkid_setup")
        self.assertEqual(q["openid.realm"], self.base)
        self.assertEqual(q["openid.identity"], steam.IDENTIFIER_SELECT)
        self.assertEqual(q["openid.claimed_id"], steam.IDENTIFIER_SELECT)
        state = r.getheader("Set-Cookie").split(";")[0].split("=", 1)[1]
        self.assertEqual(q["openid.return_to"], f"{self.base}/auth/steam/callback?state={state}")
        self.assertIn("HttpOnly", r.getheader("Set-Cookie"))

        params = openid_params(self.base, **{"openid.return_to": q["openid.return_to"]})
        status, r, _ = self.callback(params, state, state)
        self.assertEqual(status, 302)
        self.assertEqual(r.getheader("Location"), "/")
        sid = [v for k, v in r.getheaders() if k == "Set-Cookie" and v.startswith("sid=")][0]
        for flag in ("HttpOnly", "SameSite=Lax", "Path=/", f"Max-Age={30 * 86400}"):
            self.assertIn(flag, sid)
        self.assertNotIn("Secure", sid)  # http-адрес
        # Steam спросили по зашитому адресу, с check_authentication
        sent = self.opener.requests[0]
        self.assertEqual(sent.full_url, steam.PROVIDER)
        body = dict(urllib.parse.parse_qsl(sent.data.decode()))
        self.assertEqual(body["openid.mode"], "check_authentication")
        self.assertEqual(body["openid.sig"], "x")
        u = self.db.execute("SELECT * FROM users").fetchone()
        self.assertEqual((u["steam_id"], u["account_id"]), (STEAM_ID, STEAM_ID - 76561197960265728))
        token = sid.split(";")[0].split("=", 1)[1]
        status, _, data = self.req("/api/me", headers={"Cookie": f"sid={token}"})
        self.assertIn(b'"account_id": %d' % u["account_id"], data)
        self.assertIn(b'"steam_id": "%d"' % STEAM_ID, data)
        self.assertIn(b'"admin": true', data)

    def test_secure_cookie_on_https(self):
        self.srv.cfg.base_url = "https://example.org"
        params = openid_params("https://example.org")
        _, r, _ = self.callback(params)
        self.assertIn("Secure", [v for k, v in r.getheaders() if k == "Set-Cookie" and v.startswith("sid=")][0])

    def assertDenied(self, params=None, **kw):
        status, r, _ = self.callback(params if params is not None else openid_params(self.base), **kw)
        self.assertEqual(status, 403)
        self.assertEqual((self.count("users"), self.count("sessions")), (0, 0))
        self.assertFalse(any(k == "Set-Cookie" and v.startswith("sid=") for k, v in r.getheaders()))

    def test_denied_by_steam(self):
        self.opener.answer = "ns:x\nis_valid:false\n"
        self.assertDenied()

    def test_denied_is_valid_not_a_whole_line(self):
        self.opener.answer = "ns:x\nnot_is_valid:true\n"
        self.assertDenied()

    def test_admin_only_from_list(self):
        self.srv.cfg.admins = set()
        sid = self.login()
        me = json.loads(self.req("/api/me", headers={"Cookie": "sid=" + sid})[2])
        self.assertIs(me["user"]["admin"], False)

    def test_denied_steam_unreachable(self):
        self.opener.open = lambda req, timeout=None: (_ for _ in ()).throw(OSError("down"))
        self.assertDenied()

    def test_denied_mode(self):
        self.assertDenied(openid_params(self.base, **{"openid.mode": "cancel"}))

    def test_denied_op_endpoint(self):
        self.assertDenied(openid_params(self.base, **{"openid.op_endpoint": "https://evil.example/openid/login"}))

    def test_denied_claimed_id(self):
        for claimed in ("https://steamcommunity.com/openid/id/123", "https://evil.example/openid/id/%d" % STEAM_ID,
                        "https://steamcommunity.com/openid/id/%d/x" % STEAM_ID):
            self.assertDenied(openid_params(self.base, **{"openid.claimed_id": claimed, "openid.identity": claimed}))

    def test_denied_identity_differs(self):
        other = "https://steamcommunity.com/openid/id/%d" % (STEAM_ID + 1)
        self.assertDenied(openid_params(self.base, **{"openid.identity": other}))

    def test_steam_callback_must_match_login_state_in_signed_return_url(self):
        valid_callback = openid_params(self.base)
        self.assertDenied(valid_callback, state="other", cookie_state="other")
        self.assertEqual(self.opener.requests, [])
        self.assertEqual(self.callback(valid_callback)[0], 302)

    def test_denied_return_to(self):
        for back in ("https://evil.example/auth/steam/callback?state=s1", self.base + "/auth/steam/callbackx",
                     self.base + ".evil.example/auth/steam/callback", self.base + "/other"):
            self.assertDenied(openid_params(self.base, **{"openid.return_to": back}))

    def test_denied_signed_missing(self):
        full = openid_params(self.base)["openid.signed"].split(",")
        for name in full:
            rest = ",".join(x for x in full if x != name)
            self.assertDenied(openid_params(self.base, **{"openid.signed": rest}))

    def test_denied_nonce_replay(self):
        params = openid_params(self.base)
        self.assertEqual(self.callback(params)[0], 302)
        self.db.execute("DELETE FROM sessions")
        self.db.execute("DELETE FROM users")
        self.assertDenied(params)

    def test_denied_nonce_stale_or_malformed(self):
        for n in (nonce(-310), nonce(310), "garbage", ""):  # запас на переход секунды
            self.assertDenied(openid_params(self.base, **{"openid.response_nonce": n}))

    def test_fresh_nonce_edge_ok_and_old_nonces_cleaned(self):
        self.db.execute("INSERT INTO nonces VALUES ('old', ?)", (int(time.time()) - 10000,))
        self.assertEqual(self.callback(openid_params(self.base, **{"openid.response_nonce": nonce(-250)}))[0], 302)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM nonces WHERE value='old'").fetchone()[0], 0)

    def test_denied_state(self):
        self.assertDenied(state="s1", cookie_state="s2")
        self.assertDenied(state="", cookie_state="")
        status, _, _ = self.req("/auth/steam/callback?" + urllib.parse.urlencode(openid_params(self.base)))
        self.assertEqual(status, 403)  # без cookie
        self.assertEqual(self.opener.requests, [])  # до Steam не дошли

    def test_denied_duplicate_param(self):
        q = urllib.parse.urlencode(openid_params(self.base)) + "&openid.claimed_id=x&state=s1"
        status, _, _ = self.req("/auth/steam/callback?" + q, headers={"Cookie": "login_state=s1"})
        self.assertEqual(status, 403)
        self.assertEqual(self.count("users"), 0)


class TestRobust(ServerCase):
    """Кривой ввод даёт отказ, а не падение обработчика."""

    def test_impossible_nonce_date_and_non_ascii_state(self):
        status, _, _ = self.callback(openid_params(self.base, **{"openid.response_nonce": "2026-13-45T99:99:99Zabc"}))
        self.assertEqual(status, 403)
        status, _, _ = self.callback(openid_params(self.base), state="ы", cookie_state="s1")
        self.assertEqual(status, 403)
        self.assertEqual((self.count("users"), self.count("sessions")), (0, 0))

    def test_text_is_gzipped_tagged_and_versioned_static_is_cached(self):
        with open(os.path.join(str(self.srv.cfg.site), "app.js"), "rb") as f:
            source = f.read()
        status, r, data = self.req("/app.js")
        self.assertEqual((status, data, r.getheader("Content-Encoding")), (200, source, None))
        self.assertEqual(r.getheader("Cache-Control"), "no-cache")
        tag = r.getheader("ETag")
        status, r, data = self.req("/app.js?v=1", headers={"Accept-Encoding": "gzip, br"})
        self.assertEqual((status, r.getheader("Content-Encoding")), (200, "gzip"))
        self.assertEqual(gzip.decompress(data), source)
        self.assertLess(len(data), len(source) // 2)
        self.assertEqual(r.getheader("ETag"), tag)
        self.assertIn("immutable", r.getheader("Cache-Control"))
        status, r, data = self.req("/app.js", headers={"If-None-Match": tag, "Accept-Encoding": "gzip"})
        self.assertEqual((status, data, r.getheader("ETag")), (304, b"", tag))
        self.assertEqual(self.req("/app.js", headers={"If-None-Match": '"other"'})[0], 200)
        self.assertEqual(self.req("/app.js", headers={"If-None-Match": '"other", ' + tag.removeprefix("W/")})[0], 304)
        self.assertTrue(tag.startswith('W/"'))
        # данные игрока тоже с меткой: снимок не перекачивается, пока не изменился
        self.assertEqual(app.etag_matches("*", 'W/"a"'), True)
        self.assertEqual(app.etag_matches('W/"a", "b"', 'W/"b"'), True)
        self.assertEqual(app.etag_matches("", 'W/"a"'), False)
        status, r, data = self.req("/healthz", headers={"Accept-Encoding": "gzip"})  # короткий ответ не сжимается
        self.assertEqual((r.getheader("Content-Encoding"), data[:2]), (None, b"ok"))

    def test_static_other_drive_and_bad_length(self):
        self.assertEqual(self.req("/Q:/windows/win.ini")[0], 404)
        self.assertEqual(self.req("/a%00b")[0], 404)
        status, _, _ = self.req("/api/logout", "POST", {"Origin": self.base, "Content-Length": "abc"})
        self.assertEqual(status, 413)


class TestSession(ServerCase):
    def test_only_hash_stored_and_logout(self):
        token = self.login()
        stored = self.db.execute("SELECT token_hash FROM sessions").fetchone()[0]
        self.assertNotEqual(stored, token)
        self.assertEqual(len(stored), 64)
        self.assertFalse(any(token in str(v) for row in self.db.execute("SELECT * FROM sessions") for v in row))
        h = {"Cookie": f"sid={token}", "Origin": self.base}
        self.assertIn(b'"user": {', self.req("/api/me", headers=h)[2])
        status, r, _ = self.req("/api/logout", "POST", h)
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", r.getheader("Set-Cookie"))
        self.assertEqual(self.count("sessions"), 0)
        self.assertEqual(self.req("/api/me", headers=h)[2], b'{"user": null}')

    def test_me_anonymous_wrong_and_expired(self):
        self.assertEqual(self.req("/api/me")[2], b'{"user": null}')
        self.assertEqual(self.req("/api/me", headers={"Cookie": "sid=nope"})[2], b'{"user": null}')
        token = self.login()
        self.db.execute("UPDATE sessions SET expires=?", (int(time.time()) - 1,))
        self.assertEqual(self.req("/api/me", headers={"Cookie": f"sid={token}"})[2], b'{"user": null}')

    def test_post_needs_origin(self):
        token = self.login()
        for origin in (None, "http://evil.example", self.base + "/", "null"):
            h = {"Cookie": f"sid={token}", **({"Origin": origin} if origin else {})}
            self.assertEqual(self.req("/api/logout", "POST", h)[0], 403)
            self.assertEqual(self.count("sessions"), 1)

    def test_limits_and_methods(self):
        h = {"Origin": self.base}
        self.assertEqual(self.req("/api/logout", "POST", {**h, "Content-Length": str(64 * 1024 + 1)})[0], 413)
        self.assertEqual(self.req("/api/unknown", "POST", h)[0], 404)
        for m in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req("/", m, h)[0], 405)

    def test_log_has_no_secrets(self):
        token = self.login()
        self.req("/api/me", headers={"Cookie": f"sid={token}"})
        log = "\n".join(self.logs)
        self.assertIn("GET /auth/steam/callback 302", log)
        for secret in (token, "openid", "s1", "login_state"):
            self.assertNotIn(secret, log)

    def test_style_version_is_one_for_the_whole_site(self):
        # style.css отдаётся immutable на год: главная, служебные страницы и приложение должны просить один ?v=
        with open(os.path.join(app.ROOT, "docs", "index.html"), encoding="utf-8") as f:
            want = "/" + re.search(r'href="(style\.css\?v=\d+)"', f.read()).group(1)
        self.assertIn(want, self.req("/", headers={"Accept-Language": "ru"})[2].decode())
        self.assertIn(want, self.req("/en")[2].decode())
        self.assertIn(want, app.PAGE)

    def test_healthz(self):
        jobs.enqueue(self.db, "sync", "1")
        self.assertEqual(self.req("/healthz")[2], b"ok\n")  # длину очереди снаружи не раскрываем (аудит, находка 10)
        echo = self.req("/healthz?headers=1", headers={"X-Forwarded-For": "203.0.113.7"})[2].decode()
        self.assertIn("X-Forwarded-For: 203.0.113.7", echo)  # только свои заголовки запросившего
        self.assertIn("peer: 127.0.0.1", echo)


class TestStatic(ServerCase):
    def test_index_and_files(self):
        with open(os.path.join(app.ROOT, "docs", "index.html"), "rb") as f:
            index = f.read()
        status, r, data = self.req("/index.html")
        self.assertEqual((status, data), (200, index))
        self.assertTrue(r.getheader("Content-Type").startswith("text/html"))
        self.assertEqual(self.req("/app.js")[1].getheader("Content-Type").split(";")[0], "text/javascript")
        self.assertEqual(self.req("/nope.js")[0], 404)
        self.assertEqual(self.req("/data")[0], 404)  # каталог

    def test_not_found_page(self):
        """404 страницы — простая страница со ссылкой на главную (ru/en); данные и API — прежний текст. Закрытый
        профиль отвечает тем же телом, что несуществующий."""
        for lang, words in (("ru", "Страница не найдена"), ("en", "Page not found")):
            status, r, body = self.req("/no-such-page", headers={"Accept-Language": lang})
            page = body.decode()
            self.assertEqual(status, 404)
            self.assertTrue(r.getheader("Content-Type").startswith("text/html"))
            self.assertIn('<html lang="%s">' % lang, page)
            self.assertIn(words, page)
            self.assertIn('<a href="/">', page)
        for path in ("/nope.js", "/api/nope", "/catalog/v1/index.json", "/u/123/data/x.json"):
            self.assertEqual(self.req(path)[2], b"not found\n", path)
        missing = self.req("/u/424242/")
        sid = self.login()
        aid = self.db.execute("SELECT account_id FROM users").fetchone()[0]
        self.db.execute("UPDATE users SET visibility='private'")
        hidden = self.req("/u/%d/" % aid)
        self.assertEqual((hidden[0], hidden[2]), (missing[0], missing[2]))
        self.assertEqual(self.req("/u/%d/" % aid, headers={"Cookie": "sid=" + sid})[0], 200)

    def test_no_escape(self):
        secret = os.path.join(app.ROOT, "README.md")
        with open(secret, "rb") as f:
            readme = f.read()
        for path in ("/../README.md", "/%2e%2e/README.md", "/..%2fREADME.md", "/%2e%2e%2fREADME.md",
                     "/..%5cREADME.md", "/docs/../../README.md", "//../README.md", "/..%00/README.md"):
            status, _, data = self.req(path)
            self.assertNotEqual(data, readme, path)
            self.assertIn(status, (400, 404), path)

    def test_no_escape_sibling_prefix(self):  # каталог с тем же началом имени, например docs-secret
        sib = str(app.ROOT / "docs") + "-secret"
        os.makedirs(sib, exist_ok=True)
        self.addCleanup(os.rmdir, sib)
        with open(os.path.join(sib, "s.txt"), "w") as f:
            f.write("secret")
        self.addCleanup(os.remove, os.path.join(sib, "s.txt"))
        status, _, data = self.req("/../docs-secret/s.txt")
        self.assertEqual(status, 404)


class TestFileCache(ServerCase):
    """Сжатое тело и ETag файла считаются один раз на версию файла; ответы — те же байты, что без кэша."""

    def test_static_compressed_once_and_same_bytes(self):
        with open(os.path.join(str(self.srv.cfg.site), "app.js"), "rb") as f:
            source = f.read()
        tag = 'W/"%s"' % __import__("hashlib").sha256(source).hexdigest()[:16]
        real, calls = gzip.compress, []

        def counted(data, level=9):
            calls.append(len(data))
            return real(data, level)
        with patch.object(app.FileCache, "FRESH", 0), patch.object(app.gzip, "compress", counted):
            for _ in range(3):
                status, r, data = self.req("/app.js?v=1", headers={"Accept-Encoding": "gzip"})
                self.assertEqual((status, gzip.decompress(data), r.getheader("ETag")), (200, source, tag))
            self.assertEqual(data, real(source, 5))
            self.assertEqual(self.req("/app.js", headers={"If-None-Match": tag})[0], 304)
        self.assertEqual(calls.count(len(source)), 1)

    def test_static_and_304_open_no_database(self):
        opened = []
        real = dbm.connect
        with patch.object(app.dbm, "connect", lambda path: opened.append(path) or real(path)):
            tag = self.req("/style.css")[1].getheader("ETag")
            self.assertEqual(self.req("/style.css", headers={"If-None-Match": tag})[0], 304)
            self.assertEqual(opened, [])
            self.assertEqual(self.req("/healthz")[0], 200)
            self.assertEqual(len(opened), 1)

    def test_changed_file_is_reread(self):
        path = os.path.join(self.tmp.name, "f.json")
        cache = app.FileCache()
        with open(path, "wb") as f:
            f.write(b'{"a": 1}')
        with patch.object(app.FileCache, "FRESH", 0):
            first = cache.get(path)
            self.assertIs(cache.get(path), first)
            with open(path, "wb") as f:
                f.write(b'{"a": 22}')
            second = cache.get(path)
        self.assertEqual((second.body, first.body), (b'{"a": 22}', b'{"a": 1}'))
        self.assertNotEqual(second.etag, first.etag)
        self.assertIsNot(cache.get(path), first)

    def test_fresh_file_is_not_kept(self):
        path = os.path.join(self.tmp.name, "f.json")
        with open(path, "wb") as f:
            f.write(b"{}")
        cache = app.FileCache()
        self.assertEqual(cache.get(path).body, b"{}")
        self.assertEqual((len(cache.items), cache.size), (0, 0))  # только что записан: может меняться прямо сейчас

    def test_limit(self):
        cache = app.FileCache(limit=4000)
        paths = []
        for i in range(5):
            paths.append(os.path.join(self.tmp.name, "%d.txt" % i))
            with open(paths[-1], "wb") as f:
                f.write(bytes([65 + i]) * 900)
        big = os.path.join(self.tmp.name, "big.txt")
        with open(big, "wb") as f:
            f.write(b"x" * 1500)  # больше четверти потолка — не запоминается
        with patch.object(app.FileCache, "FRESH", 0):
            for p in paths:
                cache.gzip(cache.get(p))
            self.assertEqual(cache.get(big).body, b"x" * 1500)
        self.assertNotIn(big, cache.items)
        self.assertLessEqual(cache.size, 4000)
        self.assertEqual(cache.size, sum(len(e.body) + len(e.gz or b"") for e in cache.items.values()))
        self.assertNotIn(paths[0], cache.items)  # вытеснен первым
        self.assertIn(paths[-1], cache.items)

    def test_threads(self):
        with open(os.path.join(str(self.srv.cfg.site), "app.js"), "rb") as f:
            source = f.read()
        out, errors = [], []

        def worker():
            try:
                for _ in range(5):
                    status, _, data = self.req("/app.js?v=2", headers={"Accept-Encoding": "gzip"})
                    out.append((status, gzip.decompress(data) == source))
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        with patch.object(app.FileCache, "FRESH", 0):
            threads = [threading.Thread(target=worker) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual((errors, set(out), len(out)), ([], {(200, True)}, 30))
        files = self.srv.files
        self.assertEqual(files.size, sum(len(e.body) + len(e.gz or b"") for e in files.items.values()))


class TestHead(ServerCase):
    def test_head_is_get_without_body_for_pages_and_files(self):
        for path, headers in (("/app.js?v=1", {"Accept-Encoding": "gzip"}), ("/", {}), ("/en", {}),
                              ("/healthz", {}), ("/index.html", {})):
            status, r, data = self.req(path, headers=headers)
            hstatus, hr, hdata = self.req(path, "HEAD", headers=headers)
            self.assertEqual((hstatus, hdata), (status, b""), path)
            self.assertEqual(hr.getheader("Content-Length"), str(len(data)), path)
            self.assertEqual(hr.getheader("ETag"), r.getheader("ETag"), path)

    def test_head_not_for_api_and_login(self):
        for path in ("/api/me", "/api/catalog", "/auth/steam", "/auth/steam/callback?state=x", "/link", "/admin"):
            status, r, _ = self.req(path, "HEAD")
            self.assertEqual(status, 405, path)
        self.assertEqual(self.count("users"), 0)


class TestJobs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows: поток последнего запроса ещё держит базу
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "j.db")
        self.db = dbm.connect(self.path)
        dbm.migrate(self.db)
        self.addCleanup(self.db.close)

    def state(self, jid):
        return self.db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()

    def test_no_duplicates_while_active(self):
        a = jobs.enqueue(self.db, "sync", "1", {"x": 1})
        self.assertEqual(jobs.enqueue(self.db, "sync", "1"), a)
        self.assertNotEqual(jobs.enqueue(self.db, "sync", "2"), a)
        self.assertNotEqual(jobs.enqueue(self.db, "match", "1"), a)
        jobs.claim(self.db)  # теперь running — всё ещё активна
        self.assertEqual(jobs.enqueue(self.db, "sync", "1"), a)
        jobs.finish(self.db, self.state(a))
        self.assertNotEqual(jobs.enqueue(self.db, "sync", "1"), a)  # done — можно снова

    def test_claim_order_and_delay(self):
        later = jobs.enqueue(self.db, "a", "1", delay=100, now=1000)
        first = jobs.enqueue(self.db, "a", "2", now=1000)
        self.assertEqual(jobs.claim(self.db, 1000)["id"], first)
        self.assertIsNone(jobs.claim(self.db, 1099))
        self.assertEqual(jobs.claim(self.db, 1100)["id"], later)
        self.assertIsNone(jobs.claim(self.db, 1100))

    def test_claim_concurrent(self):
        ids = {jobs.enqueue(self.db, "a", str(i)) for i in range(40)}
        got, barrier = [], threading.Barrier(2)

        def run():
            db = dbm.connect(self.path)
            barrier.wait()
            while (j := jobs.claim(db)) is not None:
                got.append(j["id"])
            db.close()

        ts = [threading.Thread(target=run) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(got), sorted(ids))  # ни дублей, ни потерь

    def test_retry_then_failed(self):
        jid = jobs.enqueue(self.db, "a", "1", now=0)
        now = 0
        for delay in (60, 300, 1800, 1800):
            job = jobs.claim(self.db, now)
            jobs.finish(self.db, job, error="boom", now=now)
            row = self.state(jid)
            self.assertEqual((row["state"], row["run_at"], row["error"]), ("queued", now + delay, "boom"))
            self.assertIsNone(jobs.claim(self.db, now + delay - 1))
            now += delay
        jobs.finish(self.db, jobs.claim(self.db, now), error="x" * 900, now=now)
        row = self.state(jid)
        self.assertEqual((row["state"], row["attempts"], len(row["error"])), ("failed", 5, 500))
        self.assertIsNone(jobs.claim(self.db, now + 10 ** 6))

    def test_cleanup(self):
        stuck = jobs.enqueue(self.db, "a", "1", now=0)
        fresh = jobs.enqueue(self.db, "a", "2", now=0)
        jobs.claim(self.db, 0)
        jobs.claim(self.db, 1000)
        old = jobs.enqueue(self.db, "b", "1", now=0)
        new = jobs.enqueue(self.db, "b", "2", now=0)
        for jid, t in ((old, 0), (new, 900000)):
            self.db.execute("UPDATE jobs SET state='done', finished=? WHERE id=?", (t, jid))
        jobs.cleanup(self.db, now=1000 + 899)  # stuck: started=0 < now-900; fresh: started=1000
        self.assertEqual(self.state(stuck)["state"], "queued")
        self.assertEqual(self.state(fresh)["state"], "running")
        self.assertIsNotNone(self.state(old))
        jobs.cleanup(self.db, now=7 * 86400 + 1)
        self.assertIsNone(self.state(old))
        self.assertIsNotNone(self.state(new))
        jobs.cleanup(self.db, now=900000 + 7 * 86400 + 1)
        self.assertIsNone(self.state(new))

    def test_worker_requeues_jobs_left_running(self):
        """Задача, оставшаяся running после падения процесса, выполняется после перезапуска."""
        db = dbm.connect(self.path)
        jobs.enqueue(db, "sync", "1")
        self.assertIsNotNone(jobs.claim(db))  # «прошлый запуск» взял задачу и умер
        done, stop = threading.Event(), threading.Event()
        t = threading.Thread(target=jobs.worker, args=(self.path, {"sync": lambda job: done.set()}, stop))
        t.start()
        try:
            self.assertTrue(done.wait(5))
        finally:
            stop.set()
            t.join()
        db.close()

    def test_enqueue_returns_id_of_active_or_new(self):
        db = dbm.connect(self.path)
        first = jobs.enqueue(db, "sync", "1")
        self.assertEqual(jobs.enqueue(db, "sync", "1"), first)
        jobs.finish(db, jobs.claim(db))
        self.assertNotEqual(jobs.enqueue(db, "sync", "1"), first)
        db.close()

    def test_worker_survives_handler_errors(self):
        done = []
        handlers = {"bad": lambda job: 1 / 0, "ok": lambda job: done.append(job["key"])}
        bad = jobs.enqueue(self.db, "bad", "1")
        unknown = jobs.enqueue(self.db, "none", "1")
        ok = jobs.enqueue(self.db, "ok", "1")
        stop = threading.Event()
        t = threading.Thread(target=jobs.worker, args=(self.path, handlers, stop))
        t.start()
        try:
            deadline = time.time() + 10
            while self.state(ok)["state"] != "done" and time.time() < deadline:
                time.sleep(0.05)
        finally:
            stop.set()
            t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(done, ["1"])
        self.assertEqual(self.state(ok)["state"], "done")
        self.assertIn("ZeroDivisionError", self.state(bad)["error"])
        self.assertEqual(self.state(bad)["state"], "queued")
        self.assertIn("нет обработчика", self.state(unknown)["error"])


if __name__ == "__main__":
    unittest.main()


class TestAccount(ServerCase):
    """Кабинет: профиль, устройства, выход формой, шапка страниц, голоса A/B."""

    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")
        self.sid = self.login()
        self.h = {"Cookie": "sid=" + self.sid, "Origin": self.base}
        self.aid = self.db.execute("SELECT account_id FROM users").fetchone()[0]

    def snapshot(self, ids=(1, 2), **extra):
        folder = pipeline.player_dir(self.srv.cfg, self.aid)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "p%d.json" % self.aid), "w", encoding="utf-8") as f:
            json.dump({"matches": [{"id": i} for i in ids], **extra}, f)

    def me(self, headers=None):
        return json.loads(self.req("/api/me", headers=headers or self.h)[2])["user"]

    def post(self, path, obj, headers=None):
        h = {"Content-Type": "application/json", **(headers or self.h)}
        return self.req(path, "POST", h, json.dumps(obj))

    def device(self, user_id, name="ПК", token="t"):
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, ?, ?)",
                        (devices._hash(token), user_id, name, 100 + len(token)))
        return token

    def second_user(self):
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (2, 3, 1, 1)")
        return self.db.execute("SELECT id FROM users WHERE steam_id=2").fetchone()[0]

    def test_sync_saves_profile_name_and_avatar(self):
        self.snapshot(profile={"name": "Игрок" * 20, "avatar": pipeline.AVATAR_PREFIX + "x_medium.jpg"})
        user = self.db.execute("SELECT * FROM users").fetchone()
        pipeline.save_profile(self.srv.cfg, self.db, self.aid)
        me = self.me()
        self.assertEqual((me["name"], me["avatar"]), ("Игрок" * 12, pipeline.AVATAR_PREFIX + "x_medium.jpg"))
        self.assertEqual(user["name"], None)

    def test_sync_pipeline_writes_profile_to_users(self):
        def fake(cfg, account_id, script, args=(), timeout=0, keys=False):
            if script == "collect.py":
                self.snapshot(profile={"name": "Из сбора"})
        pipeline.sync(self.srv.cfg, self.db, self.aid, fake)
        self.assertEqual(self.me()["name"], "Из сбора")

    def test_foreign_avatar_is_dropped(self):
        self.snapshot(profile={"name": "Имя", "avatar": "https://evil.example/a.jpg"})
        pipeline.save_profile(self.srv.cfg, self.db, self.aid)
        self.assertEqual((self.me()["name"], self.me()["avatar"]), ("Имя", None))

    def test_me_lists_only_own_live_devices_newest_first(self):
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.device(uid, "старый", "a")
        self.device(uid, "новый", "bbb")
        self.device(uid, "отозван", "cc")
        self.db.execute("UPDATE devices SET revoked=1 WHERE name='отозван'")
        self.device(self.second_user(), "чужой", "dddd")
        got = self.me()["devices"]
        self.assertEqual([d["name"] for d in got], ["новый", "старый"])
        self.assertEqual(sorted(got[0]), ["created", "id", "name"])

    def test_revoke_own_device_stops_its_token(self):
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        token = self.device(uid)
        auth = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        self.assertEqual(self.req("/api/v1/client/me", "POST", auth, "{}")[0], 200)
        did = self.me()["devices"][0]["id"]
        self.assertEqual(self.post("/api/device/revoke", {"id": did})[0], 200)
        self.assertEqual(self.req("/api/v1/client/me", "POST", auth, "{}")[0], 401)
        self.assertEqual(self.post("/api/device/revoke", {"id": did})[0], 404)  # уже отозвано
        self.assertEqual(self.me()["devices"], [])

    def test_revoke_foreign_or_missing_device_is_404(self):
        other = self.device(self.second_user(), "чужой", "zz")
        rid = self.db.execute("SELECT rowid FROM devices").fetchone()[0]
        self.assertEqual(self.post("/api/device/revoke", {"id": rid})[0], 404)
        self.assertEqual(self.post("/api/device/revoke", {"id": 999})[0], 404)
        self.assertEqual(self.post("/api/device/revoke", {"id": "1"})[0], 404)
        self.assertIsNotNone(devices.user_of(self.db, other))

    def test_revoke_needs_origin_and_login(self):
        self.assertEqual(self.post("/api/device/revoke", {"id": 1}, {"Cookie": "sid=" + self.sid})[0], 403)
        self.assertEqual(self.post("/api/device/revoke", {"id": 1}, {"Origin": self.base})[0], 401)

    def test_logout_form_redirects_and_fetch_keeps_json(self):
        form = {**self.h, "Content-Type": "application/x-www-form-urlencoded"}
        status, r, _ = self.req("/api/logout", "POST", form, "")
        self.assertEqual((status, r.getheader("Location")), (303, "/"))
        self.assertIn("Max-Age=0", r.getheader("Set-Cookie"))
        self.assertEqual(self.count("sessions"), 0)
        sid = app.login(self.db, STEAM_ID, int(time.time()))  # новый вход: nonce Steam повторно не примут
        status, r, body = self.post("/api/logout", {}, {"Cookie": "sid=" + sid, "Origin": self.base})
        self.assertEqual((status, body), (200, b'{"ok": true}'))
        self.assertEqual(self.count("sessions"), 0)

    def test_pages_have_header_and_who(self):
        landing = self.req("/", headers={})[2].decode()
        self.assertIn('<header class="top">\n  <a class="brand" href="/">DotaImprove</a>', landing)
        self.assertIn('class="btn" href="/auth/steam?lang=ru"', landing)
        self.assertIn('href="' + app.SETUP_URL + '"', landing)
        self.assertIn("общедоступную историю матчей", landing)
        self.assertIn('class="btn-quiet" href="' + app.SETUP_URL, landing)
        self.assertNotIn("Ты в аккаунте", landing)
        self.db.execute("UPDATE users SET name=?", ("<script>x</script>",))
        page = self.req("/link", headers=self.h)[2].decode()
        self.assertIn("Ты в аккаунте &lt;script&gt;x&lt;/script&gt;", page)
        self.assertNotIn("<script>", page)
        self.assertIn('action="/api/logout"', page)
        self.db.execute("UPDATE users SET name=NULL")
        self.assertIn("Ты в аккаунте %d" % self.aid, self.req("/link", headers=self.h)[2].decode())

    def test_landing_language_follows_cookie_then_browser(self):
        ru = self.req("/", headers={})[2].decode()
        self.assertIn('<html lang="ru">', ru)
        self.assertIn("Разбор каждой катки и одна цель на следующую", ru)
        en = self.req("/", headers={"Accept-Language": "en-US,en;q=0.9"})[2].decode()
        self.assertIn('<html lang="en">', en)
        self.assertIn("One thing to fix in your next Dota 2 game", en)
        self.assertNotRegex(en, "[а-яё]")
        for accept in ("ru-RU,ru;q=0.9", "uk-UA", "be", "kk-KZ"):
            self.assertIn('<html lang="ru">', self.req("/", headers={"Accept-Language": accept})[2].decode(), accept)
        cookie = self.req("/", headers={"Accept-Language": "en-US", "Cookie": "lang=ru"})[2].decode()
        self.assertIn('<html lang="ru">', cookie)  # выбор на сайте сильнее языка браузера
        self.assertIn('<html lang="en">', self.req("/", headers={"Cookie": "lang=en"})[2].decode())
        vary = ", ".join(self.req("/", headers={})[1].headers.get_all("Vary") or [])
        self.assertIn("Accept-Language", vary)  # язык главной зависит от заголовка и cookie
        self.assertIn("Cookie", vary)

    def test_en_landing_for_search_and_link_previews(self):
        # /en — английская без угадывания: поисковики и боты превью не шлют Accept-Language
        status, r, body = self.req("/en", headers={"Accept-Language": "ru-RU", "Cookie": "lang=ru"})
        en = body.decode()
        self.assertEqual(status, 200)
        self.assertIn('<html lang="en">', en)
        self.assertNotRegex(en, "[а-яё]")
        for rel in ('rel="canonical" href="%s/en"', 'hreflang="ru" href="%s/"', 'hreflang="en" href="%s/en"',
                    'hreflang="x-default" href="%s/en"', 'property="og:url" content="%s/en"'):
            self.assertIn(rel % self.base, en)
        self.assertIn('property="og:locale" content="en_US"', en)
        self.assertIn('property="og:image" content="%s/og-en.png"' % self.base, en)
        for asset in ("/og-en.png", "/og-ru.png", "/favicon.svg"):  # превью ссылок и значок лежат в docs/
            self.assertEqual(self.req(asset, headers={})[0], 200, asset)
        self.assertIn('<a href="/en?lang=en" hreflang="en" lang="en" aria-current="page">EN</a>', en)
        self.assertIn('href="/auth/steam?lang=en"', en)
        self.assertIsNone(r.getheader("Set-Cookie"))  # сам заход на /en выбор языка не запоминает
        ru = self.req("/", headers={})[2].decode()
        self.assertIn('<html lang="ru">', ru)  # без заголовка «/» по-прежнему русская
        self.assertIn('rel="canonical" href="%s/"' % self.base, ru)
        self.assertIn('hreflang="x-default" href="%s/en"' % self.base, ru)
        self.assertIn('property="og:locale" content="ru_RU"', ru)
        self.assertIn('href="/auth/steam?lang=ru"', ru)
        self.assertIsNone(self.req("/", headers={})[1].getheader("Set-Cookie"))  # угаданный язык не запоминаем

    def test_language_switch_on_landing(self):
        status, r, body = self.req("/?lang=ru", headers={"Cookie": "lang=en", "Accept-Language": "en"})
        self.assertIn('<html lang="ru">', body.decode())
        self.assertIn("lang=ru;", r.getheader("Set-Cookie"))
        # явный выбор — в cookie без HttpOnly: переключатель app.js перезаписывает её из document.cookie
        status, r, body = self.req("/en?lang=en", headers={"Accept-Language": "ru"})
        self.assertIn('<html lang="en">', body.decode())
        self.assertIn("lang=en;", r.getheader("Set-Cookie"))
        self.assertNotIn("HttpOnly", r.getheader("Set-Cookie"))
        self.assertIn('<html lang="en">', self.req("/?lang=en", headers={})[2].decode())
        self.assertIn('<html lang="ru">', self.req("/?lang=xx", headers={})[2].decode())  # чужое значение — угадываем
        self.assertIsNone(self.req("/en?lang=en", headers={"Cookie": "lang=en"})[1].getheader("Set-Cookie"))
        status, r, _ = self.req("/en?lang=ru", headers={})
        self.assertEqual((status, r.getheader("Location")), (302, "/?lang=ru"))

    def test_sign_in_from_en_landing_creates_english_account(self):
        self.db.execute("DELETE FROM users")
        status, r, _ = self.req("/auth/steam?lang=en", headers={"Accept-Language": "ru-RU"})
        self.assertEqual(status, 302)
        sent = {v.split("=", 1)[0]: v.split(";")[0] for k, v in r.getheaders() if k == "Set-Cookie"}
        self.assertEqual(sent["login_lang"], "login_lang=en")
        q = urllib.parse.urlencode({**openid_params(self.base, **{"openid.response_nonce": nonce(tail="en")}),
                                    "state": "s1"})
        status, r, _ = self.req("/auth/steam/callback?" + q, headers={
            "Cookie": "login_state=s1; " + sent["login_lang"], "Accept-Language": "ru-RU"})
        self.assertEqual(self.db.execute("SELECT lang FROM users").fetchone()[0], "en")
        self.assertTrue(any(v.startswith("login_lang=;") for k, v in r.getheaders() if k == "Set-Cookie"))
        # чужое значение параметра не пишется: язык снова по браузеру
        self.assertTrue(any(v.startswith("login_lang=;") for k, v in
                            self.req("/auth/steam?lang=xx", headers={})[1].getheaders() if k == "Set-Cookie"))

    def test_signed_in_player_skips_en_landing(self):
        status, r, _ = self.req("/en", headers=self.h)
        self.assertEqual((status, r.getheader("Location")), (302, "/u/%d/" % self.aid))

    def example_file(self, matches):
        from server import landing
        aid = landing.EXAMPLE["account_id"]
        folder = pipeline.player_dir(self.srv.cfg, aid)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "p%d.json" % aid), "w", encoding="utf-8") as f:
            f.write(matches if isinstance(matches, str) else json.dumps({"matches": matches}))
        landing._cache.clear()

    def real_example_match(self):
        """Настоящий матч примера из живого файла игрока (фикстура): тот же, что на снимках главной."""
        from server import landing
        path = os.path.join(os.path.dirname(__file__), "..", "fixtures", "match_%d.json" % landing.EXAMPLE["match_id"])
        with open(path, encoding="utf-8") as f:
            m = json.load(f)["match"]
        self.assertEqual(m["id"], landing.EXAMPLE["match_id"])
        return m

    def test_landing_example_shows_a_mistake(self):
        # решение владельца 10.12: пример разбора — матч, где тренер нашёл ошибку, а не чистая победа
        m = self.real_example_match()
        self.assertIn("bad", {f["sev"] for f in m["flags"]})
        self.assertFalse(m["win"])

    def test_landing_example_link_only_to_open_profile(self):
        from server import landing
        aid, mid = landing.EXAMPLE["account_id"], landing.EXAMPLE["match_id"]
        link = 'href="/u/%d/#/match/%d"' % (aid, mid)
        # профиля на этом сервере нет — ссылки «Пример разбора» нет, снимки страницы матча остаются
        page = self.req("/", headers={})[2].decode()
        self.assertNotIn("/#/match/", page)
        self.assertIn("/shots/match-ru.webp?v=", page)
        # файл есть и профиль открыт — ссылка на тот же матч, что на снимках главной
        self.example_file([self.real_example_match()])
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (?, ?, 0, 0)",
                        (76561197960265728 + aid, aid))
        page = self.req("/", headers={})[2].decode()
        self.assertIn(link, page)
        self.assertIn("Пример разбора", page)
        self.assertEqual(self.req("/u/%d/data/p%d.json" % (aid, aid), headers={})[0], 200)  # ссылка ведёт в открытое
        # матча в файле нет — ссылка вела бы в пустоту
        self.example_file([{**self.real_example_match(), "id": 1}])
        self.assertNotIn("/#/match/", self.req("/", headers={})[2].decode())
        # профиль закрыли — живой файл не читается, ссылок на закрытое нет
        self.example_file([self.real_example_match()])
        self.db.execute("UPDATE users SET visibility='private' WHERE account_id=?", (aid,))
        self.assertNotIn("/#/match/", self.req("/en", headers={})[2].decode())

    def test_broken_player_file_keeps_landing_alive(self):
        from server import landing
        aid = landing.EXAMPLE["account_id"]
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (?, ?, 0, 0)",
                        (76561197960265728 + aid, aid))
        for data in ["{not json", json.dumps({"matches": None}), json.dumps([1, 2]), json.dumps({"matches": [7, None]}),
                     json.dumps({"matches": "x"})]:
            self.example_file(data)
            status, _, body = self.req("/", headers={})
            self.assertEqual(status, 200, data)
            self.assertNotIn("/#/match/", body.decode(), data)
            self.assertIn("/shots/game-ru.webp?v=", body.decode(), data)

    def test_landing_shows_real_shots_in_page_language(self):
        from server import landing
        names = ("game", "draft", "strategy", "midgame", "match", "chart", "goals")
        for lang, path in (("ru", "/"), ("en", "/en")):
            page = self.req(path, headers={})[2].decode()
            imgs = re.findall(r'<(?:img|source) [^>]*>', page)
            for name in names:
                tag = next(t for t in imgs if '/shots/%s-%s.webp?v=' % (name, lang) in t)
                self.assertRegex(tag, r'width="\d+" height="\d+"', name)
                # первый экран грузится сразу, остальное — по мере прокрутки; alt на языке страницы
                self.assertEqual('loading="lazy"' in tag, name != "game", name)
                alt = re.search(r'alt="([^"]+)"', tag).group(1)
                self.assertEqual(bool(re.search("[а-яё]", alt)), lang == "ru", alt)
            for name in ("game", "match", "chart", "goals"):  # на телефоне — свой кадр, не мелкая копия страницы
                self.assertIn('<source media="(max-width: 600px)" srcset="/shots/%s-%s-m.webp?v=' % (name, lang), page)
            other = "en" if lang == "ru" else "ru"
            self.assertNotIn("-%s.webp" % other, page)
            self.assertNotIn("-%s-m.webp" % other, page)
        # размеры в разметке — половина файла (снимки 2x), их читает заголовок WebP, а не список в коде
        shot = landing.shot(self.srv.cfg.site, "match-ru")
        with open(os.path.join(self.srv.cfg.site, "shots", "match-ru.webp"), "rb") as f:
            w, h = landing.webp_size(f.read())
        self.assertEqual((shot["w"], shot["h"]), (round(w / 2), round(h / 2)))

    def test_landing_shots_weight(self):
        # вес картинок: первый экран ≤ 400 КБ, вся страница ≤ 1,5 МБ (на телефоне — свои кадры, считаем худший вид)
        for lang, path in (("ru", "/"), ("en", "/en")):
            page = self.req(path, headers={})[2].decode()
            hero = page[page.index('class="landing-hero"'):page.index('class="landing-show"')]
            size = lambda part: sum(os.path.getsize(os.path.join(self.srv.cfg.site, "shots", n))
                                    for n in set(re.findall(r'/shots/([\w-]+\.webp)\?v=', part)))
            self.assertLessEqual(size(hero), 400 * 1024, lang)
            self.assertLessEqual(size(page), 1536 * 1024, lang)

    def test_webp_served_with_type_and_cache(self):
        from server import landing
        page = self.req("/", headers={})[2].decode()
        src = re.search(r'src="(/shots/draft-ru\.webp\?v=[0-9a-f]+)"', page).group(1)
        status, r, body = self.req(src, headers={"Accept-Encoding": "gzip"})
        self.assertEqual((status, r.getheader("Content-Type")), (200, "image/webp"))
        self.assertIn("immutable", r.getheader("Cache-Control"))  # адрес с меткой содержимого — кэш на год
        self.assertIsNone(r.getheader("Content-Encoding"))  # WebP уже сжат
        self.assertEqual(body[:4], b"RIFF")
        self.assertIsNotNone(landing.webp_size(body))
        etag = r.getheader("ETag")
        self.assertEqual(self.req(src, headers={"If-None-Match": etag})[0], 304)
        self.assertEqual(self.req("/shots/draft-ru.webp", headers={})[1].getheader("Cache-Control"), "no-cache")

    def test_landing_without_shot_files_drops_blocks(self):
        import shutil
        from server import landing
        # кадр игры кладут руками: нет файла — нет и блока (и пустого <figure>), страница цела
        site = os.path.join(self.tmp.name, "site")
        shutil.copytree(self.srv.cfg.site, site, ignore=shutil.ignore_patterns("data"))
        for name in ("game-ru.webp", "game-ru-m.webp", "chart-ru.webp"):
            os.remove(os.path.join(site, "shots", name))
        page = landing.page("ru", self.base, None, site)
        self.assertNotIn("shot-game", page)
        self.assertNotIn("/game-ru", page)
        self.assertNotIn("/chart-ru", page)
        self.assertIn("/shots/goals-ru.webp?v=", page)
        self.assertIn('<h1 id="landing-title">', page)
        # без мобильного кадра остаётся обычная картинка без <picture>
        os.remove(os.path.join(site, "shots", "goals-ru-m.webp"))
        page = landing.page("ru", self.base, None, site)
        self.assertNotIn("goals-ru-m", page)
        self.assertIn("/shots/goals-ru.webp?v=", page)
        # заменили файл — меняется метка в адресе, кэш на год не держит старый кадр
        before = landing.shot(site, "draft-ru")["src"]
        shutil.copy(os.path.join(site, "shots", "strategy-ru.webp"), os.path.join(site, "shots", "draft-ru.webp"))
        os.utime(os.path.join(site, "shots", "draft-ru.webp"), (1, 1))
        self.assertNotEqual(landing.shot(site, "draft-ru")["src"], before)
        # не WebP — блока нет, а не ошибка 500
        with open(os.path.join(site, "shots", "match-ru.webp"), "wb") as f:
            f.write(b"<html>")
        self.assertNotIn("match-ru", landing.page("ru", self.base, None, site))

    def test_landing_says_beta_seats_from_the_same_setting_as_server(self):
        from server import landing
        site = self.srv.cfg.site
        # строка у входа — из того же beta.json "open", что решает сервер (beta.grant), а не хардкодом
        closed = landing.page("ru", self.base, None, site, beta_open=False)
        self.assertEqual(closed.count("Бета сейчас по приглашениям"), 2)  # у первой и у второй кнопки входа
        self.assertNotIn("Мест в бете немного", closed)
        opened = landing.page("en", self.base, None, site, beta_open=True)
        self.assertIn("Beta seats are limited", opened)
        self.assertNotIn("invite-only", opened)
        with patch.object(beta, "settings", return_value=dict(beta.DEFAULTS, open=True)):
            self.assertIn("Мест в бете немного", landing.page("ru", self.base, None, site))
        with patch.object(beta, "settings", return_value=dict(beta.DEFAULTS, open=False)):
            self.assertIn("Бета сейчас по приглашениям", self.req("/")[2].decode())

    def test_landing_install_steps_next_to_download(self):
        import html as htmlmod
        from server import landing
        from tracker import i18n
        with open(os.path.join(self.srv.cfg.site, "app.js"), encoding="utf-8") as f:
            app_js = f.read()
        # оба окна Windows: синее SmartScreen и «Предупреждение системы безопасности» с кнопкой «Запустить»
        for lang, smart in (("ru", "Подробнее"), ("ru", "«Запустить»"), ("en", "More info"), ("en", "“Run”")):
            page = landing.page(lang, self.base, None, self.srv.cfg.site)
            block = re.search(r'<details class="install"><summary>[^<]+</summary><ol>(.*?)</ol></details>', page)
            self.assertIsNotNone(block, lang)
            self.assertLess(page.index(landing.SETUP_URL), block.start())  # сразу под кнопкой скачивания
            steps = re.findall(r"<li>(.*?)</li>", block.group(1))
            self.assertEqual(len(steps), 4)
            self.assertIn("DotaImprove-Setup.cmd", steps[0])
            # подсказка о предупреждениях — та же строка, что в кабинете (start.smart из app.js), без копии в texts
            self.assertIn(smart, steps[2])
            self.assertIn(json.dumps(htmlmod.unescape(steps[2]), ensure_ascii=False), app_js)
            # имя кнопки — как в окне клиента
            self.assertIn({"ru": i18n.RU, "en": i18n.EN}[lang]["win.steam.signin"], htmlmod.unescape(steps[3]))

    def test_webp_size_reads_all_header_kinds(self):
        from server import landing
        vp8x = b"RIFF\0\0\0\0WEBPVP8X" + b"\0" * 8 + (1759).to_bytes(3, "little") + (989).to_bytes(3, "little")
        self.assertEqual(landing.webp_size(vp8x), (1760, 990))
        vp8 = b"RIFF\0\0\0\0WEBPVP8 \0\0\0\0" + b"\0\0\0\x9d\x01\x2a" + (640).to_bytes(2, "little") + \
            (443).to_bytes(2, "little")
        self.assertEqual(landing.webp_size(vp8), (640, 443))
        bits = (640 - 1) | ((443 - 1) << 14)
        vp8l = b"RIFF\0\0\0\0WEBPVP8L\0\0\0\0\x2f" + bits.to_bytes(4, "little") + b"\0" * 5
        self.assertEqual(landing.webp_size(vp8l), (640, 443))
        for bad in (b"", b"RIFF", b"\x89PNG" + b"\0" * 40, b"RIFF\0\0\0\0WEBPVP8 " + b"\0" * 20):
            self.assertIsNone(landing.webp_size(bad))
        try:
            from PIL import Image
        except ImportError:
            return
        for name in os.listdir(os.path.join(self.srv.cfg.site, "shots")):
            path = os.path.join(self.srv.cfg.site, "shots", name)
            with open(path, "rb") as f, Image.open(path) as im:
                self.assertEqual(landing.webp_size(f.read()), im.size, name)

    def test_server_pages_use_account_language(self):
        self.db.execute("UPDATE users SET visibility='public'")  # страницы гостя — у открытого профиля
        self.db.execute("UPDATE users SET lang='en'")
        page = self.req("/link", headers={**self.h, "Accept-Language": "ru"})[2].decode()
        self.assertIn("Signed in as", page)
        self.assertIn("Sign out", page)
        self.assertIn('<label for="code">Code from the app</label>', page)
        self.assertNotRegex(page, "[а-яё]")
        # владелец без снимка получает каркас сайта (test_beta); серверную страницу видит гость — на его языке
        waiting = self.req(f"/u/{self.aid}/", headers={"Accept-Language": "en"})[2].decode()
        self.assertIn("Importing your matches from OpenDota", waiting)
        self.assertNotRegex(waiting, "[а-яё]")

    def approve_form(self, code):
        h = {**self.h, "Origin": self.base, "Content-Type": "application/x-www-form-urlencoded"}
        return self.req("/api/device/approve", "POST", h, urllib.parse.urlencode({"code": code}))

    def test_link_code_field_labelled_and_keeps_input(self):
        """Поле кода: подпись <label for>, без автозаполнения, подсказка формата, шрифт 16 px через стили (иначе iOS
        приближает страницу; style= запрещён CSP). Форма шлёт POST прямо на подтверждение. Неверный код: ошибка
        role="alert" цветом проигрыша, введённое в форму остаётся в поле (экранированным)."""
        page = self.req("/link", headers=self.h)[2].decode()
        self.assertIn('<label for="code">Код из приложения</label>', page)
        self.assertIn('<form class="code-form" method="post" action="/api/device/approve">', page)
        field = re.search(r"<input [^>]*>", page).group(0)
        for attr in ('id="code"', 'name="code"', 'autocomplete="off"', 'placeholder="XXXX-XXXX"',
                     'aria-describedby="code-hint code-warn"', 'value=""'):
            self.assertIn(attr, field)
        self.assertNotIn("style=", page)
        with open(os.path.join(app.ROOT, "docs", "style.css"), encoding="utf-8") as f:
            self.assertRegex(f.read(), r"\.code-form input \{[^}]*font-size: 16px")
        self.assertIn('id="code-hint">8 знаков', page)
        self.assertNotIn('role="alert"', page)
        status, _, body = self.approve_form('ZZZZ-"<9')
        page = body.decode()
        self.assertEqual(status, 410)
        self.assertIn('<p class="loss" role="alert" id="code-err">Код устарел или не найден.', page)
        field = re.search(r"<input [^>]*>", page).group(0)
        self.assertIn('value="ZZZZ-&quot;&lt;9"', field)
        self.assertIn('aria-describedby="code-hint code-warn code-err"', field)
        self.assertNotIn('class="muted">Код устарел', page)

    def test_link_empty_code_shows_alert(self):
        """Пустая отправка формы: та же ошибка role="alert", что у неверного кода, а не немая перезагрузка;
        поле required — пустую форму браузер не отправит вовсе. Заход на /link (с ?code= или без) ошибки не
        показывает: код из адреса не используется."""
        for q in ("/link", "/link?code=", "/link?code=ZZZZ-ZZZZ"):
            page = self.req(q, headers=self.h)[2].decode()
            self.assertIn(" required ", re.search(r"<input [^>]*>", page).group(0))
            self.assertNotIn('role="alert"', page, q)
        for code in ("", " "):
            status, _, body = self.approve_form(code)
            page = body.decode()
            self.assertEqual(status, 400)
            self.assertIn('<p class="loss" role="alert" id="code-err">Введи код из окна приложения', page, code)
            field = re.search(r"<input [^>]*>", page).group(0)
            self.assertIn('aria-describedby="code-hint code-warn code-err"', field)
            self.assertIn('aria-invalid="true"', field)

    def test_server_pages_have_meaningful_titles(self):
        """Заголовок вкладки служебной страницы — смысловой, на языке страницы, а не просто «DotaImprove»."""
        self.assertIn("<title>Привязать клиент — DotaImprove</title>", self.req("/link", headers=self.h)[2].decode())
        self.assertIn("<title>Привязать клиент — DotaImprove</title>", self.req("/link")[2].decode())
        self.db.execute("UPDATE users SET lang='en'")
        self.assertIn("<title>Link the client — DotaImprove</title>", self.req("/link", headers=self.h)[2].decode())
        self.assertIn("<title>Page not found — DotaImprove</title>",
                      self.req("/nosuch.html", headers={"Accept-Language": "en"})[2].decode())
        self.assertIn("<title>Страница не найдена — DotaImprove</title>",
                      self.req("/nosuch.html", headers={"Accept-Language": "ru"})[2].decode())

    def test_server_page_language_switch(self):
        """RU/EN на служебных страницах: форма POST /api/lang ставит ту же cookie lang, что переключатель сайта,
        у вошедшего меняет язык аккаунта и возвращает на ту же страницу; чужой адрес возврата — на главную."""
        page = self.req("/link?code=AB", headers=self.h)[2].decode()
        form = re.search(r'<form class="lang-switch"[^>]*>.*?</form>', page).group(0)
        self.assertIn('action="/api/lang?back=%2Flink"', form)  # код из адреса не носим дальше
        self.assertIn('value="ru" lang="ru" aria-pressed="true">RU', form)
        self.assertIn('value="en" lang="en" aria-pressed="false">EN', form)
        self.assertIn('<a class="cabinet" href="/u/%d/">Кабинет</a>' % self.aid, page)
        self.assertNotIn('class="cabinet"', self.req("/link")[2].decode())  # гостю кабинета нет
        self.assertIn('class="lang-switch"', self.req("/link")[2].decode())
        form_h = {**self.h, "Content-Type": "application/x-www-form-urlencoded"}
        status, r, _ = self.req("/api/lang?back=%2Flink%3Fcode%3DAB", "POST", form_h, "lang=en")
        self.assertEqual((status, r.getheader("Location")), (303, "/link?code=AB"))
        self.assertIn("lang=en;", r.getheader("Set-Cookie"))
        self.assertNotIn("HttpOnly", r.getheader("Set-Cookie"))  # её перезаписывает и переключатель сайта
        self.assertEqual(self.db.execute("SELECT lang FROM users").fetchone()[0], "en")
        self.assertIn("Link the client", self.req("/link", headers=self.h)[2].decode())
        # гость: только cookie; адрес возврата — только путь этого сайта
        guest_h = {"Origin": self.base, "Content-Type": "application/x-www-form-urlencoded"}
        for back in ("//evil.example/x", "/\\evil.example", "https://evil.example/", ""):
            status, r, _ = self.req("/api/lang?" + urllib.parse.urlencode({"back": back}), "POST", guest_h, "lang=ru")
            self.assertEqual((status, r.getheader("Location")), (303, "/"), back)
        self.assertEqual(self.req("/api/lang", "POST", form_h, "lang=de")[0], 400)
        self.assertEqual(self.req("/api/lang", "POST", {"Cookie": "sid=" + self.sid,
                                  "Content-Type": "application/x-www-form-urlencoded"}, "lang=ru")[0], 403)
        self.assertEqual(self.db.execute("SELECT lang FROM users").fetchone()[0], "en")
        # 404 одинакова для любого адреса: переключатель без back, возврат — по Referer этого же сайта
        guest = self.req("/nosuch.html", headers={"Cookie": "lang=en", "Accept-Language": "ru"})[2].decode()
        self.assertIn('<form class="lang-switch" method="post" action="/api/lang" ', guest)
        self.assertIn("Page not found", guest)
        for ref, where in ((self.base + "/nosuch.html", "/nosuch.html"), ("https://evil.example/x", "/")):
            r = self.req("/api/lang", "POST", {**guest_h, "Referer": ref}, "lang=ru")[1]
            self.assertEqual(r.getheader("Location"), where, ref)

    def test_server_pages_speak_informally_and_link_home(self):
        """Тексты страниц сервера по-русски на «ты», как весь сайт; на каждой служебной странице есть ссылка на главную."""
        from server import texts
        formal = re.compile(r"(?i)\b(вы|вас|вам|ваш\w*)\b|\w+(ите|йте|ьте)\b")
        for key, text in texts.STRINGS["ru"].items():
            self.assertNotRegex(text, formal, key)
        for path, headers in (("/link", self.h), ("/link", {}), ("/nosuch.html", {})):
            self.assertEqual(self.req(path, headers=headers)[2].decode().count('<a href="/">'), 1, path)

    def test_new_account_gets_language_from_browser(self):
        self.db.execute("DELETE FROM users")
        q = urllib.parse.urlencode({**openid_params(self.base, **{"openid.response_nonce": nonce(tail="lang")}), "state": "s1"})
        status, _, _ = self.req("/auth/steam/callback?" + q, headers={"Cookie": "login_state=s1", "Accept-Language": "en-GB"})
        self.assertEqual(status, 302)
        self.assertEqual(self.db.execute("SELECT lang FROM users").fetchone()[0], "en")
        # повторный вход не перетирает выбор игрока
        self.db.execute("UPDATE users SET lang='ru'")
        app.login(self.db, STEAM_ID, int(time.time()), lang="en")
        self.assertEqual(self.db.execute("SELECT lang FROM users").fetchone()[0], "ru")

    def test_language_of_a_new_account_by_accept_language(self):
        from server import texts
        for header, lang in (("ru-RU,ru;q=0.9", "ru"), ("uk-UA", "ru"), ("be", "ru"), ("kk-KZ,ru", "ru"),
                             ("en-US,en;q=0.9", "en"), ("de-DE", "en"), ("pl", "en"), ("", "ru"), (None, "ru")):
            self.assertEqual(texts.from_header(header), lang, header)
        for header, lang in (("uk-UA", "ru"), ("de-DE", "en")):
            self.db.execute("DELETE FROM users")
            q = urllib.parse.urlencode({**openid_params(self.base, **{"openid.response_nonce": nonce(tail="h" + header[:2])}),
                                        "state": "s1"})
            self.req("/auth/steam/callback?" + q, headers={"Cookie": "login_state=s1", "Accept-Language": header})
            self.assertEqual(self.db.execute("SELECT lang FROM users").fetchone()[0], lang, header)

    def test_status_gives_error_code_for_the_site(self):
        self.db.execute("UPDATE users SET visibility='public'")  # страницы гостя — у открытого профиля
        self.db.execute("UPDATE jobs SET error='RuntimeError: OpenDota не отвечает', attempts=1")
        self.db.execute("UPDATE users SET lang='en'")
        status = json.loads(self.req(f"/api/u/{self.aid}/status", headers=self.h)[2])
        self.assertEqual((status["error_code"], status["retry"]), ("source", True))
        self.assertIn("OpenDota", status["error"])  # русский текст остаётся для старых страниц
        page = self.req(f"/u/{self.aid}/", headers={"Accept-Language": "en"})[2].decode()
        self.assertIn("The OpenDota data source isn&#x27;t responding right now. We&#x27;ll retry on our own.", page)

    def test_first_import_refreshes_only_while_work_is_pending(self):
        self.db.execute("UPDATE users SET visibility='public'")  # страницы гостя — у открытого профиля
        path = f"/u/{self.aid}/"
        guest = {"Accept-Language": "ru"}  # владельцу — каркас сайта, серверные страницы видят другие
        _, response, data = self.req(path, headers=guest)
        waiting = data.decode()
        self.assertIn('http-equiv="refresh"', waiting)
        self.assertIn("Импортируем матчи из OpenDota", waiting)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertIn('src="/app.js?v=', self.req(path, headers=self.h)[2].decode())
        self.db.execute("UPDATE jobs SET state='failed', error='OpenDota unavailable' WHERE kind='sync'")
        failed = self.req(path, headers=guest)[2].decode()
        self.assertNotIn('http-equiv="refresh"', failed)
        self.assertIn("Источник данных OpenDota сейчас не отвечает.", failed)
        self.assertIn("Повторить импорт через Steam", failed)

    def test_status_reports_pending_match_followup_for_the_right_account(self):
        self.db.execute("UPDATE users SET visibility='public'")  # страницы гостя — у открытого профиля
        jobs.enqueue(self.db, "followup", f"{self.aid}:55:0")
        jobs.enqueue(self.db, "followup", f"{self.aid}0:64:0")
        path = f"/api/u/{self.aid}/status"
        status = json.loads(self.req(path)[2])
        self.assertTrue(status["queued"])
        self.assertTrue(status["followup"])
        self.db.execute("UPDATE jobs SET state='done' WHERE key IN (?, ?)", (str(self.aid), f"{self.aid}:55:0"))
        status = json.loads(self.req(path)[2])
        self.assertFalse(status["queued"])
        self.assertFalse(status["followup"])

    def vote(self, headers=None, **over):
        body = {"match_id": 1, "value": "A", "exp": "e2", "models": "m1,m2", **over}
        return self.post("/api/vote", body, headers)

    def votes(self, headers=None):
        return json.loads(self.req("/api/votes", headers=headers or self.h)[2])

    def test_vote_saved_replaced_and_counted_once(self):
        self.snapshot()
        self.assertEqual(self.vote()[0], 200)
        self.assertEqual(self.votes(), {"votes": {"1": {"value": "A", "exp": "e2"}}, "totals": {"e2": {"A": 1, "B": 0, "=": 0}}})
        self.assertEqual(self.vote(value="=")[0], 200)
        self.assertEqual(self.votes(), {"votes": {"1": {"value": "=", "exp": "e2"}}, "totals": {"e2": {"A": 0, "B": 0, "=": 1}}})
        self.assertEqual(self.count("votes"), 1)

    def test_totals_sum_two_users_but_votes_are_own(self):
        self.snapshot()
        self.vote()
        other = self.second_user()
        self.db.execute("INSERT INTO votes VALUES (?, 5, 'e2', 'B', '', 1)", (other,))
        got = self.votes()
        self.assertEqual(got["totals"], {"e2": {"A": 1, "B": 1, "=": 0}})
        self.assertEqual(list(got["votes"]), ["1"])

    def test_bad_votes_are_400(self):
        self.snapshot()
        for over in ({"match_id": 99}, {"value": "C"}, {"exp": "x" * 41}, {"exp": ""}, {"match_id": "1"},
                     {"models": "m" * 121}):
            self.assertEqual(self.vote(**over)[0], 400, over)
        self.assertEqual(self.post("/api/vote", [1])[0], 400)
        self.assertEqual(self.count("votes"), 0)

    def test_vote_without_snapshot_is_400(self):
        self.assertEqual(self.vote()[0], 400)

    def test_vote_needs_login_and_origin(self):
        self.snapshot()
        self.assertEqual(self.vote({"Origin": self.base})[0], 401)
        self.assertEqual(self.vote({"Cookie": "sid=" + self.sid})[0], 403)
        self.assertEqual(self.req("/api/votes")[0], 401)


class TestMigration3(unittest.TestCase):
    def test_votes_table_added_and_data_kept(self):
        with tempfile.TemporaryDirectory() as d:
            db = dbm.connect(os.path.join(d, "a.db"))
            for n, script in enumerate(dbm.MIGRATIONS[:2], 1):
                db.executescript("BEGIN;" + script + "COMMIT;")
                db.execute(f"PRAGMA user_version={n}")
            db.execute("INSERT INTO users(steam_id, account_id, name, created, last_seen) VALUES (1, 2, 'x', 3, 3)")
            dbm.migrate(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
            self.assertEqual(db.execute("SELECT name FROM users").fetchone()[0], "x")
            db.execute("INSERT INTO votes(user_id, match_id, exp, value, t) VALUES (1, 1, 'e', 'A', 1)")
            db.close()


class TestMigration6(unittest.TestCase):
    """Индексы events(account_id, kind, t) и jobs(kind, key): на базе v5 с данными горячие запросы дают те же
    строки, но идут по индексу (без него планировщик проходил всю events на каждого игрока)."""

    QUERIES = {
        "schedule": ("SELECT account_id FROM users u WHERE last_seen > ? AND deleted IS NULL AND NOT EXISTS ("
                     "SELECT 1 FROM events e WHERE e.account_id = u.account_id AND e.kind = 'synced' AND e.t > ?) "
                     "ORDER BY account_id", (1000, 5000)),
        "synced": ("SELECT MAX(t) FROM events WHERE account_id=? AND kind='synced'", (11,)),
        "checked": ("SELECT match_id FROM events WHERE account_id=? AND kind='goal_checked' ORDER BY match_id", (11,)),
        "last_sync": ("SELECT state, error FROM jobs WHERE kind='sync' AND key=? ORDER BY id DESC LIMIT 1", ("11",)),
        "nightly": ("SELECT 1 FROM jobs WHERE kind=? AND key=?", ("backup", "7")),
    }

    def answers(self, db):
        return {name: [tuple(r) for r in db.execute(sql, args)] for name, (sql, args) in self.QUERIES.items()}

    def test_rerun_after_crash_before_version_write(self):
        """Процесс умер между записью индексов и user_version: повтор миграции 6 не должен ронять старт."""
        with tempfile.TemporaryDirectory() as d:
            db = dbm.connect(os.path.join(d, "a.db"))
            try:
                dbm.migrate(db)
                db.execute("PRAGMA user_version=%d" % (len(dbm.MIGRATIONS) - 1))
                dbm.migrate(db)
                self.assertEqual(len(dbm.MIGRATIONS), db.execute("PRAGMA user_version").fetchone()[0])
            finally:
                db.close()

    def test_from_v5_with_data(self):
        with tempfile.TemporaryDirectory() as d:
            db = dbm.connect(os.path.join(d, "a.db"))
            try:
                for n, script in enumerate(dbm.MIGRATIONS[:5], 1):
                    db.executescript("BEGIN;" + script + "COMMIT;")
                    db.execute(f"PRAGMA user_version={n}")
                for aid, seen in ((10, 2000), (11, 3000), (12, 500)):
                    db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (?, ?, 1, ?)",
                               (aid + 100, aid, seen))
                db.executemany("INSERT INTO events(account_id, match_id, t, kind) VALUES (?, ?, ?, ?)",
                               [(10, None, 6000, "synced"), (11, None, 4000, "synced"), (11, None, 4500, "synced"),
                                (11, 7, 4500, "goal_checked"), (11, 5, 4600, "goal_checked"), (12, None, 9000, "synced")])
                db.executemany("INSERT INTO jobs(kind, key, state, run_at, created) VALUES (?, ?, ?, 1, 1)",
                               [("sync", "11", "done"), ("sync", "11", "failed"), ("backup", "7", "done"),
                                ("sync", "10", "queued")])
                before = self.answers(db)
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
                self.assertEqual(self.answers(db), before)
                self.assertEqual(before["schedule"], [(11,)])
                self.assertEqual(before["last_sync"], [("failed", None)])
                for name in ("schedule", "synced", "checked"):
                    sql, args = self.QUERIES[name]
                    plan = " ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, args))
                    self.assertIn("events_account", plan, name)
                    self.assertNotIn("SCAN e", plan.replace("SCAN events", "SCAN e"), name)
                for name in ("last_sync", "nightly"):
                    sql, args = self.QUERIES[name]
                    plan = " ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, args))
                    self.assertIn("jobs_kind_key", plan, name)
            finally:
                db.close()
