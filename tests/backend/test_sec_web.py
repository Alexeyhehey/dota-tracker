"""Находки аудита перед открытой бетой: заголовки безопасности и CSP, фишинг кодом устройства, лимиты по адресу
(IPv6 — /64, ждущие коды на адрес, опрос), медленные клиенты (срок на весь запрос, потолок потоков), глубокий JSON,
гостевые источники, миграция 9, ключи лимитов не в копии базы. Без сети (кроме 127.0.0.1)."""
import json
import os
import re
import socket
import tempfile
import threading
import time
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest.mock import patch

from server import app, backup, crm, db as dbm, devices

try:
    from backend.test_server import STEAM_ID, ServerCase
    from backend.test_crm import DbCase
except ImportError:  # запуск как tests.backend.test_sec_web
    from tests.backend.test_server import STEAM_ID, ServerCase
    from tests.backend.test_crm import DbCase

AID = STEAM_ID - 76561197960265728
JSON = {"Content-Type": "application/json"}


class TestSecurityHeaders(ServerCase):
    def setUp(self):
        super().setUp()
        self.sid = self.login()
        self.h = {"Cookie": "sid=" + self.sid}
        self.db.execute("UPDATE users SET visibility='public'")  # закрытый профиль шлёт no-referrer (ниже отдельно)

    def test_private_profile_page_sends_no_referrer(self):
        self.db.execute("UPDATE users SET visibility='private'")
        _, r, _ = self.req("/u/%d/" % AID, headers=self.h)
        self.common(r, "private")
        self.assertEqual(r.getheader("Referrer-Policy"), "no-referrer")

    def common(self, r, what):
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY", what)
        self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy") or "", what)
        self.assertEqual(r.getheader("Server"), "DotaImprove", what)
        self.assertIsNone(r.getheader("Strict-Transport-Security"), what)  # base_url — http

    def test_every_kind_of_response(self):
        """HTML сервера, каркас сайта, JSON, 404, 304 — у всех запрет рамок, Referrer-Policy и Server без версий."""
        for path, h in (("/link", self.h), ("/link", {}), ("/nosuch.html", {}), ("/api/me", self.h),
                        ("/healthz", {}), ("/", {}), ("/join/badbadbad", {}), ("/admin", self.h),
                        ("/u/%d/" % AID, self.h), ("/style.css", {})):
            status, r, _ = self.req(path, headers=h)
            self.common(r, path)
            self.assertEqual(r.getheader("Referrer-Policy"), "strict-origin-when-cross-origin", path)
        _, r, _ = self.req("/u/%d/" % AID, headers=self.h)
        etag = r.getheader("ETag")
        self.assertTrue(etag)
        status, r, _ = self.req("/u/%d/" % AID, headers={**self.h, "If-None-Match": etag})
        self.assertEqual(status, 304)
        self.common(r, "304")  # заголовки 304 заменяют сохранённые: CSP каркаса должна быть и тут
        self.assertEqual(r.getheader("Content-Security-Policy"), app.SITE_CSP)

    def test_strict_csp_on_server_pages_and_site_csp_on_shell(self):
        """Страницы сервера: default-src 'none' без скриптов; в разметке нет <script> и style= (иначе CSP их
        режет). Каркас сайта — политика из <meta> docs/index.html плюс frame-ancestors."""
        for path, h in (("/link", self.h), ("/link", {}), ("/nosuch.html", {}), ("/", {}),
                        ("/join/badbadbad", {}), ("/admin", self.h), ("/admin/players/%d" % AID, self.h)):
            status, r, body = self.req(path, headers=h)
            page = body.decode()
            self.assertEqual(r.getheader("Content-Security-Policy"), app.SERVER_CSP, path)
            self.assertNotIn("script-src", app.SERVER_CSP)
            self.assertNotIn("<script", page, path)
            self.assertNotIn("style=", page, path)
            self.assertNotIn("<style", page, path)
        _, r, body = self.req("/u/%d/" % AID, headers=self.h)
        self.assertIn(b"app.js?v=", body)
        csp = r.getheader("Content-Security-Policy")
        self.assertEqual(csp, app.SITE_CSP)
        with open(os.path.join(app.ROOT, "docs", "index.html"), encoding="utf-8") as f:
            index = f.read()
        meta = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', index).group(1)
        self.assertTrue(csp.startswith(meta))
        for rule in ("script-src 'self'", "object-src 'none'", "base-uri 'none'", "form-action 'self'"):
            self.assertIn(rule, meta)
        self.assertNotIn("unsafe-inline", meta)
        self.assertIsNone(re.search(r"<script(?![^>]*\ssrc=)", index))  # только внешние скрипты
        self.assertNotIn("style=", index)
        self.assertNotIn("<style", index)
        _, r, _ = self.req("/api/me", headers=self.h)
        self.assertEqual(r.getheader("Content-Security-Policy"), "frame-ancestors 'none'")

    def test_private_profile_keeps_no_referrer(self):
        self.db.execute("UPDATE users SET visibility='private'")
        _, r, _ = self.req("/u/%d/" % AID, headers=self.h)
        self.assertEqual(r.getheader("Referrer-Policy"), "no-referrer")
        self.assertEqual(len([1 for k, _ in r.getheaders() if k == "Referrer-Policy"]), 1)


class TestHsts(ServerCase):
    def test_hsts_only_with_https_base(self):
        self.srv.cfg.base_url = "https://dotaimprove.example"
        _, r, _ = self.req("/healthz")
        self.assertEqual(r.getheader("Strict-Transport-Security"), "max-age=31536000")


class TestDeviceLinkPhishing(ServerCase):
    def setUp(self):
        super().setUp()
        self.sid = self.login()
        self.h = {"Cookie": "sid=" + self.sid}

    def start(self, name="Чужой ПК"):
        status, _, data = self.req("/api/v1/device/start", "POST", JSON, json.dumps({"name": name}))
        self.assertEqual(status, 200)
        return json.loads(data)

    def test_code_from_link_not_prefilled_and_fixed_name(self):
        """Ссылка с кодом (её мог прислать чужой) не заполняет поле и не показывает имя от клиента: только
        «DotaImprove для Windows» и строка «вводи, только если открыт в окне клиента»."""
        s = self.start("Официальный клиент — нажми «Привязать»")
        for lang, app_name, warn in (
                ("ru", "«DotaImprove для Windows»", "Вводи код, только если он сейчас открыт в окне клиента на твоём ПК."),
                ("en", "“DotaImprove for Windows”", "Enter the code only if it is open right now in the client window on your PC.")):
            self.db.execute("UPDATE users SET lang=?", (lang,))
            page = self.req("/link?code=" + s["user_code"], headers=self.h)[2].decode()
            self.assertNotIn(s["user_code"], page)
            self.assertNotIn(s["user_code"].replace("-", ""), page)
            self.assertNotIn("Официальный клиент", page)
            self.assertIn(app_name, page)
            self.assertIn('id="code-warn">' + warn, page)
            self.assertIn('value=""', re.search(r"<input [^>]*>", page).group(0))

    def test_steam_login_with_device_does_not_carry_code(self):
        """/auth/steam?device=<код> — cookie метка «вернуть на /link», а не код; после входа — пустое поле."""
        code = self.start()["user_code"].replace("-", "")
        status, r, _ = self.req("/auth/steam?device=" + code)
        self.assertEqual(status, 302)
        cookies = {v.split("=", 1)[0]: v.split(";")[0].split("=", 1)[1] for k, v in r.getheaders() if k == "Set-Cookie"}
        self.assertEqual(cookies["login_device"], "1")
        self.assertNotIn(code, r.getheader("Location"))

    def test_typed_code_links_and_approve_is_rate_limited(self):
        s = self.start()
        form = {**self.h, "Origin": self.base, "Content-Type": "application/x-www-form-urlencoded"}
        status = self.req("/api/device/approve", "POST", form, "code=" + s["user_code"])[0]
        self.assertEqual(status, 200)
        statuses = [self.req("/api/device/approve", "POST", form, "code=AAAAAAAA")[0] for _ in range(20)]
        self.assertEqual(statuses[:19], [410] * 19)
        self.assertEqual(statuses[19], 429)  # 20 попыток за 10 минут на игрока: перебор кодов упирается


class TestAddressLimits(ServerCase):
    ENV = {"DT_TRUST_PROXY": "1"}

    def start(self, ip, ctype="application/json"):
        return self.req("/api/v1/device/start", "POST", {"Content-Type": ctype, "X-Real-IP": ip},
                        json.dumps({"name": "x"}))[0]

    def test_rate_addr(self):
        self.assertEqual(app.rate_addr("2001:db8:1:2:3:4:5:6"), "2001:db8:1:2::/64")
        self.assertEqual(app.rate_addr("2001:db8:1:2::ffff"), "2001:db8:1:2::/64")
        self.assertEqual(app.rate_addr("fe80::1%eth0"), "fe80::/64")
        self.assertEqual(app.rate_addr("::ffff:10.1.2.3"), "10.1.2.3")
        self.assertEqual(app.rate_addr("10.1.2.3"), "10.1.2.3")
        self.assertEqual(app.rate_addr("not an ip"), "not an ip")

    def test_ipv6_counted_per_64(self):
        """Вся сеть /64 — один адрес: смена младших бит IPv6 лимит не обходит, соседняя /64 — свой счёт."""
        got = [self.start("2001:db8:0:1::%x" % (i + 1)) for i in range(6)]
        self.assertEqual(got, [200] * 5 + [429])
        self.assertEqual(self.start("2001:db8:0:2::1"), 200)

    def test_pending_per_address_and_global_cap_not_shared(self):
        """Ждущих кодов на адрес — PER_ADDR; полная чужими кодами таблица (прежний общий потолок 1000) не мешает
        новому адресу."""
        with patch.object(devices, "PER_ADDR", 2):
            self.assertEqual([self.start("10.0.0.1") for _ in range(3)], [200, 200, 429])
        now = int(time.time())
        self.db.executemany("INSERT INTO device_codes(device_hash, user_code, name, expires, addr) "
                            "VALUES (?, ?, 'x', ?, 'other')",
                            [("h%d" % i, "C%07d" % i, now + 600) for i in range(1000)])
        self.assertEqual(self.start("10.0.0.2"), 200)
        key = self.db.execute("SELECT addr FROM device_codes WHERE addr != 'other' LIMIT 1").fetchone()[0]
        self.assertNotIn("10.0.0", key)  # в базе HMAC адреса, не адрес

    def test_start_requires_json(self):
        self.assertEqual(self.start("10.0.0.3", "application/x-www-form-urlencoded"), 415)
        self.assertEqual(self.start("10.0.0.3", "text/plain"), 415)

    def test_poll_rate_limited(self):
        status, _, data = self.req("/api/v1/device/start", "POST", JSON, json.dumps({"name": "x"}))
        dc = json.loads(data)["device_code"]
        got = [self.req("/api/v1/device/poll", "POST", JSON, json.dumps({"device_code": dc}))[0]
               for _ in range(devices.POLL_PER_MIN + 1)]
        self.assertEqual(got, [200] * devices.POLL_PER_MIN + [429])
        # чужие коды с одного адреса: свой потолок на адрес
        with patch.object(devices, "POLL_PER_MIN", 1000):
            got = [self.req("/api/v1/device/poll", "POST", {**JSON, "X-Real-IP": "10.9.9.9"},
                            json.dumps({"device_code": "guess%d" % i}))[0] for i in range(121)]
        self.assertEqual(got[:120], [200] * 120)
        self.assertEqual(got[120], 429)


class TestSlowClients(ServerCase):
    def connect(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(s.close)
        return s

    def read_all(self, s, limit=5):
        s.settimeout(limit)
        out = b""
        while True:
            try:
                chunk = s.recv(4096)
            except (ConnectionResetError, ConnectionAbortedError):
                break
            if not chunk:
                break
            out += chunk
        return out

    def test_deadline_covers_whole_request(self):
        """Клиент шлёт по байту чаще таймаута одного чтения: соединение рвётся по сроку на весь запрос."""
        with patch.object(app, "REQUEST_DEADLINE", 1):
            s = self.connect()
            s.sendall(b"GET /healthz HTTP/1.1\r\n")
            t0 = time.monotonic()
            closed = False
            for _ in range(30):
                try:
                    s.sendall(b"X")
                except OSError:
                    closed = True
                    break
                s.settimeout(0.2)
                try:
                    if s.recv(1) == b"":
                        closed = True
                        break
                except socket.timeout:
                    pass
                except OSError:
                    closed = True
                    break
            self.assertTrue(closed)
            self.assertLess(time.monotonic() - t0, 4)

    def test_extra_connections_get_503(self):
        """Потоков не больше max_conn: следующее соединение получает 503 из цикла приёма, слот освобождается."""
        self.srv.slots = threading.BoundedSemaphore(1)
        held = self.connect()
        held.sendall(b"GET /healthz HTTP/1.1\r\n")  # занимает поток, ждёт заголовков
        time.sleep(0.3)
        s = self.connect()
        s.sendall(b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n")
        time.sleep(0.3)  # клиент читает не сразу: закрытие с непрочитанным запросом (RST) стёрло бы ответ
        reply = self.read_all(s)
        self.assertTrue(reply.startswith(b"HTTP/1.1 503"), reply[:40])
        self.assertIn(b"Server: DotaImprove\r\n", reply)
        held.sendall(b"Host: x\r\nConnection: close\r\n\r\n")
        self.assertIn(b" 200 ", self.read_all(held)[:20])  # занятый поток дослужил свой запрос
        for _ in range(20):  # поток отпустил слот
            if self.srv.slots.acquire(blocking=False):
                self.srv.slots.release()
                break
            time.sleep(0.1)
        status = self.req("/healthz")[0]
        self.assertEqual(status, 200)


class TestJsonAndSources(ServerCase):
    def test_deep_json_is_400(self):
        body = "[" * 32000 + "]" * 32000  # влезает в MAX_BODY, но глубже предела рекурсии json
        status = self.req("/api/v1/device/start", "POST", JSON, body)[0]
        self.assertEqual(status, 400)


class TestGuestSources(DbCase):
    def test_utm_and_ref_short_and_clean(self):
        now = 20444 * 86400
        long_host = "a" * 30 + "." + "b" * 30 + ".example.com"
        crm.count_visit(self.db, "home", "1.1.1.1", "ua", "https://" + long_host + "/x",
                        "utm_source=" + "u" * 41, "dotaimprove.example", now)
        crm.count_visit(self.db, "home", "1.1.1.2", "ua", "https://ok.example.com/", "utm_source=Tg_Ch.1-x",
                        "dotaimprove.example", now)
        crm.count_visit(self.db, "home", "1.1.1.3", "ua", "https://" + "c" * 45 + "/", "utm_source=a%20b",
                        "dotaimprove.example", now)
        rows = sorted(tuple(r) for r in self.db.execute("SELECT ref, utm FROM visits"))
        self.assertEqual(rows, [("", ""), ("example.com", ""), ("ok.example.com", "tg_ch.1-x")])
        for ref, utm in rows:
            for v in (ref, utm):
                self.assertLessEqual(len(v), 40)
                self.assertRegex(v, r"^[a-z0-9_.-]*$")


class TestMigration10(unittest.TestCase):
    def test_from_v8_with_data(self):
        with tempfile.TemporaryDirectory() as d:
            db = dbm.connect(os.path.join(d, "a.db"))
            try:
                with patch.object(dbm, "MIGRATIONS", dbm.MIGRATIONS[:8]):
                    dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 8)
                db.execute("INSERT INTO device_codes(device_hash, user_code, name, expires) "
                           "VALUES ('h', 'ABCDEFGH', 'ПК', 601)")
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
                row = db.execute("SELECT user_code, name, addr FROM device_codes").fetchone()
                self.assertEqual(tuple(row), ("ABCDEFGH", "ПК", None))
                self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='device_codes_addr'").fetchone())
                db.execute("PRAGMA user_version=8")  # повтор после сбоя не падает на дубле столбца
                dbm.migrate(db)
            finally:
                db.close()


class TestBackupDropsLimitKeys(DbCase):
    def test_copy_has_no_limits_or_device_codes(self):
        self.db.execute("INSERT INTO limits(key, n, reset) VALUES ('device_start:abcdef0123456789', 1, 9999999999)")
        devices.start(self.db, "ПК", int(time.time()), "device_pending:fedcba9876543210")
        st = backup.make(self.cfg, self.db, env={}, disk_usage=lambda p: SimpleNamespace(free=10 ** 12))
        with open(st["db"], "rb") as f:
            raw = f.read()
        self.assertNotIn(b"abcdef0123456789", raw)
        self.assertNotIn(b"fedcba9876543210", raw)
        copy = dbm.connect(st["db"])
        try:
            for table in ("limits", "device_codes"):
                self.assertEqual(copy.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0], 0)
        finally:
            copy.close()
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM limits").fetchone()[0], 1)  # живая база не тронута


class TestReviewPart2Fixes(ServerCase):
    def test_deleted_user_device_token_rejected(self):
        now = int(time.time())
        u = self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, deleted) "
                            "VALUES (76561198000000099, 99, ?, ?, ?)", (now, now, now))
        uid = u.lastrowid
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created, revoked) VALUES (?, ?, 'PC', ?, 0)",
                        (devices._hash("tok-del"), uid, now))
        self.assertIsNone(devices.user_of(self.db, "tok-del"))

    def test_bad_vote_exp_and_huge_device_id_and_non_ascii_cl(self):
        sid = self.login()
        hdrs = {"Origin": self.base, "Cookie": "sid=" + sid, "Content-Type": "application/json"}
        code = self.req("/api/vote", "POST", hdrs, json.dumps({"match_id": 1, "value": "A", "exp": ["e1"]}))[0]
        self.assertEqual(code, 400)
        code = self.req("/api/device/revoke", "POST", hdrs, json.dumps({"id": 10 ** 20}))[0]
        self.assertEqual(code, 404)
        code = self.req("/api/v1/device/start", "POST",
                        {"Content-Type": "application/json", "Content-Length": "\xb2"}, b"")[0]
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
