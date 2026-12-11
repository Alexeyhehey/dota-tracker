"""Привязка приложения к аккаунту: клиент tracker/account.py против настоящего сервера server/app.py на 127.0.0.1."""
import os
import sys
import threading
import urllib.parse
import unittest
from unittest.mock import patch

from server import devices
from tracker import account, dpapi

try:
    from backend.test_server import STEAM_ID, ServerCase, nonce, openid_params
except ImportError:  # запуск как tests.test_account
    from tests.backend.test_server import STEAM_ID, ServerCase, nonce, openid_params

AID = STEAM_ID - 76561197960265728


class AccountCase(ServerCase):
    def setUp(self):
        super().setUp()
        self.token_path = os.path.join(self.tmp.name, "client", "token.bin")
        if sys.platform != "win32":  # DPAPI нет: подменяем шифрование, остальное настоящее
            for name, fn in (("protect", lambda raw: b"enc:" + raw[::-1]), ("unprotect", lambda b: b[4:][::-1])):
                p = patch.object(dpapi, name, fn)
                p.start()
                self.addCleanup(p.stop)
        self.sid = self.login()
        self.shown = []

    def approve(self, code, sid=None, origin=None):
        return self.req("/api/device/approve", "POST", body="code=" + code, headers={
            "Cookie": "sid=" + (self.sid if sid is None else sid), "Origin": self.base if origin is None else origin,
            "Content-Type": "application/x-www-form-urlencoded"})[0]

    def link(self, approve=True):
        """Полный поток: человек «вводит код» во время первого ожидания клиента."""
        def sleep(_):
            if approve and self.shown and not sleep.done:
                sleep.done = True
                self.assertEqual(self.approve(self.shown[0][0]), 200)
            self.now[0] += 5
        sleep.done = False
        self.now = [0]
        return account.link(self.base, self.token_path, "ПК <b>дома</b>", lambda *a: self.shown.append(a),
                            sleep=sleep, clock=lambda: self.now[0])


class LinkTest(AccountCase):
    def test_link_then_match_end_then_unlink(self):
        self.assertFalse(account.linked(self.token_path))
        self.assertTrue(self.link())
        code, url = self.shown[0]
        self.assertRegex(code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertEqual(url, self.base + "/link")
        self.assertTrue(account.linked(self.token_path))
        token = dpapi.load_token(self.token_path)
        with open(self.token_path, "rb") as f:
            self.assertNotIn(token.encode(), f.read())
        self.assertEqual(self.count("devices"), 1)
        self.assertEqual(self.count("device_codes"), 0)  # код одноразовый
        self.assertIsNone(self.db.execute("SELECT 1 FROM devices WHERE token_hash=?", (token,)).fetchone())  # в базе хэш

        self.assertEqual(account.match_end(self.base, self.token_path, 8123456789, "0.1.0"), {"ok": True})
        job = self.db.execute("SELECT kind, key FROM jobs WHERE kind='followup'").fetchone()
        self.assertEqual(tuple(job), ("followup", "%d:8123456789:0" % AID))
        for bad in ("не число", 0, -5, 2 ** 60, True, None):
            with self.assertRaises(OSError):
                account.match_end(self.base, self.token_path, bad, "0.1.0")
        self.assertEqual(self.count("jobs"), 2)  # sync от входа и одна проверка матча

        account.unlink(self.base, self.token_path)
        self.assertFalse(os.path.exists(self.token_path))
        self.assertEqual(self.db.execute("SELECT revoked FROM devices").fetchone()[0], 1)
        with patch.object(dpapi, "load_token", lambda path: token):  # украденная копия отозванного токена
            with self.assertRaises(account.Unlinked):
                account.match_end(self.base, self.token_path, 1, "0.1.0")

    def test_first_login_returns_browser_to_device_confirmation(self):
        _, device = account.post(self.base, "/api/v1/device/start", {"name": "beta"})
        code = device["user_code"].replace("-", "")
        status, _, page = self.req("/link?code=" + device["user_code"])
        self.assertEqual(status, 200)
        self.assertIn(b"/auth/steam?link=1", page)
        self.assertNotIn(code[:4].encode(), page)  # код из ссылки дальше не едет: игрок вводит его сам
        _, start, _ = self.req("/auth/steam?device=" + code)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(start.getheader("Location")).query)
        return_to = query["openid.return_to"][0]
        cookies = "; ".join(v.split(";", 1)[0] for k, v in start.getheaders() if k == "Set-Cookie")
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(return_to).query)["state"][0]
        params = openid_params(self.base, **{"openid.return_to": return_to, "openid.response_nonce": nonce(tail="device")})
        status, finish, _ = self.req("/auth/steam/callback?" + urllib.parse.urlencode({**params, "state": state}),
                                     headers={"Cookie": cookies})
        self.assertEqual(status, 302)
        self.assertEqual(finish.getheader("Location"), "/link")

    def test_profile_uses_linked_steam_account(self):
        self.assertTrue(self.link())
        self.assertEqual(account.profile(self.base, self.token_path), {"account_id": AID, "name": None, "lang": "ru",
                                                                              "catalog_version": None, "consent_needed": False,
                                                                              "seat": True, "queue": None, "heroes": []})

    def test_not_approved_code_expires(self):
        with patch.object(devices, "CODE_TTL", 20):
            self.assertFalse(self.link(approve=False))
        self.assertFalse(account.linked(self.token_path))
        self.assertEqual(self.count("devices"), 0)
        self.assertEqual(self.now[0], 20)  # ждали весь срок кода и не дольше

    def test_revoked_token_is_deleted_on_401(self):
        self.assertTrue(self.link())
        self.db.execute("UPDATE devices SET revoked=1")
        with self.assertRaises(account.Unlinked):
            account.match_end(self.base, self.token_path, 1, "0.1.0")
        self.assertFalse(os.path.exists(self.token_path))
        with self.assertRaises(account.Unlinked):  # токена нет — запрос не уходит
            account.call(self.base, self.token_path, "/api/v1/client/match_end", {}, post=None)

    def test_token_goes_only_over_https(self):
        for url in ("http://example.com", "ftp://127.0.0.1", "http://127.0.0.1.example.com"):
            with self.assertRaises(ValueError):
                account.check_base(url)
        self.assertEqual(account.check_base("https://example.com/"), "https://example.com")
        self.assertEqual(account.check_base("http://localhost:8080"), "http://localhost:8080")


class ServerRulesTest(AccountCase):
    def start(self):
        code, reply = account.post(self.base, "/api/v1/device/start", {"name": "x"})
        self.assertEqual(code, 200)
        return reply

    def poll(self, device_code):
        return account.post(self.base, "/api/v1/device/poll", {"device_code": device_code})[1]

    def test_approve_needs_login_and_own_origin(self):
        s = self.start()
        self.assertEqual(self.approve(s["user_code"], sid="wrong"), 401)
        self.assertEqual(self.approve(s["user_code"], origin="https://evil.example"), 403)
        self.assertEqual(self.poll(s["device_code"]), {"status": "pending"})
        self.assertEqual(self.approve("ZZZZ-ZZZZ"), 410)
        self.assertEqual(self.approve(s["user_code"].lower().replace("-", " ")), 200)  # как ввёл человек
        self.assertEqual(self.approve(s["user_code"]), 410)  # второй раз нельзя

    def test_token_is_given_once(self):
        s = self.start()
        self.approve(s["user_code"])
        first, second = self.poll(s["device_code"]), self.poll(s["device_code"])
        self.assertEqual((first["status"], len(first["token"]) >= 43), ("ok", True))
        self.assertEqual(second, {"status": "expired"})
        self.assertEqual(self.poll("нет такого"), {"status": "expired"})

    def test_expired_code_cannot_be_approved_or_polled(self):
        s = self.start()
        self.db.execute("UPDATE device_codes SET expires=0")
        self.assertEqual(self.approve(s["user_code"]), 410)
        self.assertEqual(self.poll(s["device_code"]), {"status": "expired"})

    def test_too_many_pending_codes(self):
        with patch.object(devices, "MAX_PENDING", 2):
            self.start(), self.start()
            self.assertEqual(account.post(self.base, "/api/v1/device/start", {})[0], 429)

    def test_client_api_needs_device_token_not_cookie(self):
        for path in ("/api/v1/client/match_end", "/api/v1/device/revoke"):
            status = self.req(path, "POST", body='{"match_id": 5}', headers={
                "Cookie": "sid=" + self.sid, "Origin": self.base, "Content-Type": "application/json"})[0]
            self.assertEqual(status, 401, path)
            self.assertEqual(account.post(self.base, path, {"match_id": 5}, token="forged")[0], 401)
        self.assertEqual(self.count("jobs"), 1)  # только sync от входа

    def test_link_page(self):
        s = self.start()
        cookie = {"Cookie": "sid=" + self.sid}
        status, _, page = self.req("/link?code=" + s["user_code"], headers=cookie)
        self.assertEqual(status, 200)
        self.assertNotIn(s["user_code"].encode(), page)  # не подставлен: фишинг готовой ссылкой
        self.assertIn(b'action="/api/device/approve"', page)
        self.assertIn("«DotaImprove для Windows»".encode(), page)  # фиксированное имя, не присланное клиентом
        self.assertIn(b"/auth/steam", self.req("/link?code=" + s["user_code"])[2])  # без входа — сначала вход
        self.db.execute("UPDATE device_codes SET name='<script>x</script>'")
        self.assertNotIn(b"<script>x", self.req("/link?code=" + s["user_code"], headers=cookie)[2])

    def post_approve(self, code):
        return self.req("/api/device/approve", "POST", body="code=" + code, headers={
            "Cookie": "sid=" + self.sid, "Origin": self.base,
            "Content-Type": "application/x-www-form-urlencoded"})

    def test_approve_stale_code_explains_and_links_home(self):
        """Устаревший код: 410 со словами «нажмите вход в приложении ещё раз» и ссылкой на сайт, а не тупик."""
        for lang, words in (("ru", "Нажми «Войти через Steam» в приложении ещё раз"),
                            ("en", "Click “Sign in with Steam” in the app again")):
            self.db.execute("UPDATE users SET lang=?", (lang,))
            status, _, body = self.post_approve("AAAAAAAA")
            page = body.decode()
            self.assertEqual(status, 410)
            self.assertIn(words, page)
            self.assertIn('role="alert"', page)
            self.assertIn('<a href="/">', page)

    def test_approve_done_links_to_account_and_terms(self):
        """Успех привязки: ссылка «Открыть кабинет»; без согласия — подсказка принять условия (клиент так и пишет)."""
        aid = self.db.execute("SELECT account_id FROM users").fetchone()[0]
        status, _, body = self.post_approve(self.start()["user_code"])
        page = body.decode()
        self.assertEqual(status, 200)
        self.assertIn('<a class="btn" href="/u/%d/">Открыть кабинет</a>' % aid, page)
        self.assertIn('<a href="/">На главную</a>', page)
        self.assertNotIn("принять условия", page)  # согласие уже дано при входе (login(consent=True))
        self.db.execute("UPDATE users SET consent_version=NULL")
        page = self.post_approve(self.start()["user_code"])[2].decode()
        self.assertIn("принять условия", page)
        self.assertIn('href="/u/%d/"' % aid, page)

    def test_link_guest_without_code_explains(self):
        """/link без кода и без входа: объяснение, откуда берётся страница, и ссылка на главную; с кодом — вход."""
        for lang, words in (("ru", "открой DotaImprove на компьютере"), ("en", "open DotaImprove on your computer")):
            status, _, body = self.req("/link", headers={"Accept-Language": lang})
            page = body.decode()
            self.assertEqual(status, 200)
            self.assertIn(words, page)
            self.assertIn('<a href="/">', page)
            self.assertNotIn("/auth/steam", page)
        code = self.start()["user_code"]
        page = self.req("/link?code=" + code)[2]
        self.assertIn(b'class="btn" href="/auth/steam?link=1"', page)
        self.assertNotIn(code.replace("-", "")[:4].encode(), page)

    def test_parallel_polls_give_one_token(self):
        s = self.start()
        self.approve(s["user_code"])
        got = []
        threads = [threading.Thread(target=lambda: got.append(self.poll(s["device_code"]))) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sum(1 for g in got if g.get("token")), 1)
        self.assertEqual(self.count("devices"), 1)


if __name__ == "__main__":
    unittest.main()
