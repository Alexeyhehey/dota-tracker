"""Тестовый вход без Steam (DT_DEV_LOGIN): только на локальном сервере, дальше — общий путь входа Steam."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.parse

from server import app, steam

from .test_server import ServerCase, openid_params

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
with open(os.path.join(ROOT, "tests", "fixtures", "dev_login.json"), encoding="utf-8") as _f:
    DEV = json.load(_f)
DEV_STEAM_ID = int(DEV["steam_id"])


def cookies_of(r):
    """Set-Cookie ответа → {имя: значение} (пустое значение — cookie стёрта)."""
    out = {}
    for k, v in r.getheaders():
        if k == "Set-Cookie":
            name, _, value = v.split(";")[0].partition("=")
            out[name] = value
    return out


class TestGuard(unittest.TestCase):
    """Флаг на сервере, который слышно не только с этой машины, — отказ старта, а не тихое игнорирование."""

    def make(self, env):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = os.path.join(tmp.name, "t.db")
        cfg = app.config({"DT_PORT": "0", "DT_DB": db, **env})
        return cfg, db

    def assertRefused(self, env):
        cfg, db = self.make(env)
        with self.assertRaises(app.DevLoginRefused):
            app.make_server(cfg, log=lambda _line: None)
        self.assertFalse(os.path.exists(db))  # отказ до базы и до сокета

    def test_refuses_public_host(self):
        for host in ("0.0.0.0", "::", "", "192.168.1.5", "localhost", "example.org"):
            with self.subTest(host=host):
                self.assertRefused({"DT_DEV_LOGIN": "1", "DT_HOST": host})

    def test_refuses_public_base_url(self):
        for base in ("https://dotaimprove.alwaysdata.net", "http://127.0.0.1.evil.example", "http://evil.example",
                     "http://localhost@evil.example", "http://user:pw@127.0.0.1:8080", "ftp://127.0.0.1",
                     "http://[::1", "127.0.0.1:8080"):
            with self.subTest(base=base):
                self.assertRefused({"DT_DEV_LOGIN": "1", "DT_BASE_URL": base})

    def test_refuses_trust_proxy(self):
        """Третий барьер: за прокси (DT_TRUST_PROXY=1) сервер слышно снаружи даже на 127.0.0.1 — туннели запрещены."""
        self.assertRefused({"DT_DEV_LOGIN": "1", "DT_TRUST_PROXY": "1"})
        self.assertIsNone(app.dev_login_guard(app.config({"DT_TRUST_PROXY": "1"})))

    def test_any_truthy_value_enables_guard(self):
        for value in ("1", "true", "yes", "on"):
            with self.subTest(value=value):
                self.assertRefused({"DT_DEV_LOGIN": value, "DT_HOST": "::"})

    def test_off_without_flag(self):
        for value in (None, "", "0"):
            env = {"DT_HOST": "::"} if value is None else {"DT_DEV_LOGIN": value, "DT_HOST": "::"}
            self.assertIsNone(app.dev_login_guard(app.config(env)))

    def test_local_allowed(self):
        for host, base in (("127.0.0.1", "http://127.0.0.1:8080"), ("127.0.0.1", "http://localhost:8080"),
                           ("::1", "http://[::1]:8080")):
            with self.subTest(host=host, base=base):
                cfg, _ = self.make({"DT_DEV_LOGIN": "1", "DT_HOST": host, "DT_BASE_URL": base})
                self.assertEqual(app.dev_login_guard(cfg), DEV_STEAM_ID)

    def test_deploy_never_sets_flag(self):
        # Только напоминание: площадка запускает свой скрипт, а не файлы из deploy/. Запрет в проде держит
        # dev_login_guard в make_server (тесты TestGuard выше), а не этот тест.
        deploy = os.path.join(ROOT, "deploy")
        for name in os.listdir(deploy):
            with open(os.path.join(deploy, name), encoding="utf-8", errors="replace") as f:
                self.assertNotIn("DT_DEV_LOGIN", f.read(), name)

    def test_fixture_is_not_a_real_account(self):
        # 2^32-2: Steam таких номеров не выдавал; SteamID64 сходится с account_id
        self.assertEqual(steam.account_id(DEV_STEAM_ID), DEV["account_id"])
        self.assertGreater(DEV["account_id"], 2 ** 32 - 16)

    def test_main_exits_nonzero(self):
        """python -m server с флагом на площадке (DT_HOST=::, как на alwaysdata) — ненулевой выход и понятная ошибка."""
        for env in ({"DT_HOST": "::"}, {"DT_BASE_URL": "https://dotaimprove.alwaysdata.net"}):
            with self.subTest(env=env), tempfile.TemporaryDirectory() as tmp:
                full = {**os.environ, "DT_DEV_LOGIN": "1", "DT_DB": os.path.join(tmp, "t.db"),
                        "DT_DATA": os.path.join(tmp, "data"), "DT_PORT": "0", "PYTHONIOENCODING": "utf-8", **env}
                p = subprocess.run([sys.executable, "-m", "server"], cwd=ROOT, env=full, capture_output=True,
                                   timeout=60)
                self.assertEqual(p.returncode, 2)
                self.assertIn("DT_DEV_LOGIN", p.stderr.decode("utf-8", "replace"))
                self.assertFalse(os.path.exists(os.path.join(tmp, "t.db")))


class TestDevLoginOff(ServerCase):
    """Без флага (как на площадке) обхода нет: /auth/steam ведёт в Steam, callback без подписи Steam — 403."""

    def test_no_bypass(self):
        self.assertFalse(self.srv.dev_login)
        status, _, _ = self.req("/api/me", headers={"Host": "dotaimprove.example"})  # без флага Host не проверяем
        self.assertEqual(status, 200)
        status, r, _ = self.req("/auth/steam?dev=1")
        self.assertEqual(status, 302)
        self.assertTrue(r.getheader("Location").startswith(steam.PROVIDER + "?"))
        self.assertIsNone(r.getheader(app.DEV_LOGIN_HEADER))
        state = cookies_of(r)["login_state"]
        status, r, _ = self.req("/auth/steam/callback?" + urllib.parse.urlencode({"state": state}),
                                headers={"Cookie": "login_state=" + state})
        self.assertEqual(status, 403)
        self.assertNotIn("sid", cookies_of(r))
        self.assertEqual(self.count("users"), 0)
        status, r, data = self.req("/api/me")
        self.assertEqual(json.loads(data), {"user": None})
        self.assertIsNone(r.getheader(app.DEV_LOGIN_HEADER))
        status, r, data = self.req("/")
        self.assertNotIn(b"dev-login-bar", data)

    def test_dev_route_absent(self):
        for path in ("/auth/dev", "/auth/steam/dev", "/auth/dev-login"):
            self.assertEqual(self.req(path)[0], 404)

    def test_cancel_screen(self):
        """«Отмена» в Steam (openid.mode=cancel) — экран «вход отменён» с кнопкой входа, сессии нет."""
        status, r, data = self.req("/auth/steam/callback?" + urllib.parse.urlencode(
            {"state": "s1", "openid.mode": "cancel", "openid.ns": "http://specs.openid.net/auth/2.0"}),
            headers={"Cookie": "login_state=s1; login_lang=en; login_device=ABCDEFGH"})
        self.assertEqual(status, 403)
        self.assertIn(b"Sign-in cancelled.", data)
        self.assertIn(b'href="/auth/steam?lang=en&amp;link=1"', data)  # код из cookie дальше не едет
        self.assertNotIn("sid", cookies_of(r))
        self.assertEqual(self.count("users"), 0)


class TestDevLoginOn(ServerCase):
    """С флагом на 127.0.0.1: кнопка входа сразу возвращает в callback Steam, дальше всё как после Steam."""
    ENV = {"DT_DEV_LOGIN": "1"}

    def start_device(self):
        status, _, data = self.req("/api/v1/device/start", "POST", {"Content-Type": "application/json"},
                                   json.dumps({"name": "ПК тестера"}))
        self.assertEqual(status, 200)
        return json.loads(data)["user_code"].replace("-", "")

    def raw_host(self, host):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest("GET", "/api/me", skip_host=True)
        if host is not None:
            c.putheader("Host", host)
        c.endheaders()
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_foreign_host_refused(self):
        """DNS rebinding: чужое имя, указывающее на 127.0.0.1, не получает ответов тестового сервера."""
        for host in ("evil.example", "evil.example:%d" % self.port, "localhost:%d" % self.port,
                     "127.0.0.1:1", "127.0.0.1", None):
            with self.subTest(host=host):
                self.assertEqual(self.raw_host(host), 400)
        self.assertEqual(self.raw_host("127.0.0.1:%d" % self.port), 200)

    def test_login_device_link(self):
        self.assertTrue(self.srv.dev_login)
        code = self.start_device()
        status, r, _ = self.req("/auth/steam?" + urllib.parse.urlencode({"device": code, "lang": "en"}))
        self.assertEqual(status, 302)
        self.assertEqual(r.getheader(app.DEV_LOGIN_HEADER), "1")
        jar = cookies_of(r)
        loc = urllib.parse.urlsplit(r.getheader("Location"))
        # тот же адрес возврата, что Steam получил бы в openid.return_to
        self.assertEqual(r.getheader("Location"), steam.return_url(self.base, jar["login_state"]))
        self.assertEqual((jar["login_device"], jar["login_lang"]), ("1", "en"))  # метка «после входа на /link», не код
        status, r, _ = self.req(loc.path + "?" + loc.query, headers={"Cookie": "; ".join(
            f"{k}={v}" for k, v in jar.items())})
        self.assertEqual(status, 302)
        self.assertEqual(r.getheader("Location"), "/link")
        after = cookies_of(r)
        sid = after["sid"]
        self.assertTrue(sid)
        self.assertEqual((after["login_state"], after["login_device"], after["login_lang"]), ("", "", ""))
        u = self.db.execute("SELECT * FROM users").fetchone()
        self.assertEqual((u["steam_id"], u["account_id"], u["lang"]), (DEV_STEAM_ID, DEV["account_id"], "en"))
        self.assertEqual(u["source"], "direct")
        status, r, data = self.req("/api/me", headers={"Cookie": "sid=" + sid})
        me = json.loads(data)
        self.assertIs(me["dev_login"], True)
        self.assertEqual(me["user"]["account_id"], DEV["account_id"])
        self.assertEqual(r.getheader(app.DEV_LOGIN_HEADER), "1")
        # /link?code= — поле кода под тестовым игроком, с полосой; код из адреса в поле не подставлен
        status, r, data = self.req("/link?code=" + code, headers={"Cookie": "sid=" + sid})
        self.assertEqual(status, 200)
        self.assertNotIn(code[:4].encode(), data)
        self.assertIn(b'class="dev-login-bar"', data)
        # подтверждение — общий путь (Origin сервиса)
        status, _, data = self.req("/api/device/approve", "POST", {
            "Cookie": "sid=" + sid, "Origin": self.base, "Content-Type": "application/x-www-form-urlencoded"},
            urllib.parse.urlencode({"code": code}))
        self.assertEqual(status, 200)
        self.assertIn(b"Done: the app is linked", data)
        self.assertEqual(self.db.execute("SELECT user_id FROM device_codes").fetchone()[0], u["id"])

    def test_openid_params_ignored_and_state_checked(self):
        """Подменён только шаг проверки подписи: state и cookie по-прежнему обязательны."""
        status, r, _ = self.callback(openid_params(self.base), state="s1", cookie_state="other")
        self.assertEqual(status, 403)
        self.assertEqual(self.count("users"), 0)
        status, r, _ = self.callback(openid_params(self.base))  # чужой claimed_id — всё равно тестовый игрок
        self.assertEqual(status, 302)
        self.assertEqual(self.db.execute("SELECT steam_id FROM users").fetchone()[0], DEV_STEAM_ID)

    def test_cancel(self):
        status, r, _ = self.req("/auth/steam?dev=cancel&lang=ru")
        self.assertEqual(status, 302)
        jar = cookies_of(r)
        loc = urllib.parse.urlsplit(r.getheader("Location"))
        self.assertIn(("openid.mode", "cancel"), urllib.parse.parse_qsl(loc.query))
        status, r, data = self.req(loc.path + "?" + loc.query, headers={"Cookie": "; ".join(
            f"{k}={v}" for k, v in jar.items())})
        self.assertEqual(status, 403)
        self.assertIn("Вход отменён.".encode(), data)
        self.assertIn(b'class="dev-login-bar"', data)
        self.assertNotIn("sid", cookies_of(r))
        self.assertEqual(self.count("users"), 0)

    def test_marks(self):
        status, r, data = self.req("/")
        self.assertEqual(r.getheader(app.DEV_LOGIN_HEADER), "1")
        self.assertIn(b'class="dev-login-bar"', data)
        self.assertEqual(json.loads(self.req("/api/me")[2]), {"user": None, "dev_login": True})
        # каркас сайта не трогается: полосу рисует app.js по me.dev_login
        with open(os.path.join(app.ROOT, "docs", "index.html"), "rb") as f:
            self.assertEqual(self.req("/index.html")[2], f.read())


if __name__ == "__main__":
    unittest.main()
