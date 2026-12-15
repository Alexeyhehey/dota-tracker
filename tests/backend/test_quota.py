"""Аудит 11.12.2026 (находки 1–4, 8, 10–12): бюджет OpenDota по аккаунту, одна цепочка followup, потолок
устройств, без второго сбора в очереди, места по очереди (FIFO), восстановление без лишнего места, переключатель
набора и действия над игроком в админке, блокировка входа, известные эксперименты в /api/vote. Без сети."""
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest.mock import patch

from server import accounts, app, beta, budget, db as dbm, devices, jobs, pipeline, quota

try:
    from backend.test_server import STEAM_ID, ServerCase, nonce, openid_params
    from backend.test_accounts import make_catalog
except ImportError:  # запуск как tests.backend.test_quota
    from tests.backend.test_server import STEAM_ID, ServerCase, nonce, openid_params
    from tests.backend.test_accounts import make_catalog

AID = STEAM_ID - 76561197960265728
DAY = 86400
NOW = 1000 * DAY + 3600


def v8_db(path):
    db = dbm.connect(path)
    for n, step in enumerate(dbm.MIGRATIONS[:8], 1):
        if callable(step):
            db.execute("BEGIN")
            step(db)
            db.execute("COMMIT")
        else:
            db.executescript("BEGIN;" + step + "COMMIT;")
        db.execute(f"PRAGMA user_version={n}")
    return db


class TestMigration9(unittest.TestCase):
    def test_from_v8_with_data(self):
        with tempfile.TemporaryDirectory() as d:
            db = v8_db(os.path.join(d, "a.db"))
            try:
                db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, beta) VALUES (1, 10, 5, 6, 7)")
                db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (2, 20, 8, 9)")
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
                rows = [tuple(r) for r in db.execute("SELECT account_id, beta, queued, banned FROM users ORDER BY id")]
                self.assertEqual(rows, [(10, 7, None, None), (20, None, None, None)])
                dbm.migrate(db)  # повторный запуск ничего не ломает
            finally:
                db.close()


class DbCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = SimpleNamespace(db=os.path.join(tmp.name, "t.db"), data=os.path.join(tmp.name, "data"))
        self.db = dbm.connect(self.cfg.db)
        self.addCleanup(self.db.close)
        dbm.migrate(self.db)

    def user(self, aid, created=100, seat=None, consent=None):
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, beta, consent_version) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (aid + 1000, aid, created, created, seat, consent))
        return self.db.execute("SELECT id FROM users WHERE account_id=?", (aid,)).fetchone()[0]

    def row(self, aid):
        return self.db.execute("SELECT * FROM users WHERE account_id=?", (aid,)).fetchone()


class TestAccountShare(DbCase):
    conf = dict(beta.DEFAULTS, opendota_day=1000)  # доля — из DEFAULTS (10 %)

    def test_default_share_in_checked_in_file(self):
        self.assertEqual(beta.settings()["account_day_share"], beta.DEFAULTS["account_day_share"])
        self.assertEqual(budget.account_cap(dict(beta.DEFAULTS, opendota_day=2200)), 220)
        # первый сбор (collect.MAX_FETCH) и ещё проверки после игр помещаются в долю
        self.assertGreaterEqual(budget.account_cap(beta.settings()), 150 + 60)

    def test_player_over_share_waits_others_run(self):
        self.user(1, seat=1, consent="v")
        self.user(2, seat=1, consent="v")
        budget.add(self.db, 100, NOW, account=1)  # 10 % от 1000 — доля игрока 1 выбрана
        self.assertEqual((budget.used(self.db, NOW), budget.used_account(self.db, 1, NOW)), (100, 100))
        with patch.object(budget.beta, "settings", return_value=self.conf):
            for kind, key in (("sync", "1"), ("followup", "1:5:0")):
                with self.assertRaises(jobs.Defer) as ctx:
                    budget.check(self.db, kind, key, NOW)
                self.assertEqual(ctx.exception.reason, budget.REASON)
                self.assertGreaterEqual(ctx.exception.run_at, 1001 * DAY)  # следующие сутки
            self.assertEqual(budget.check(self.db, "sync", "2", NOW), (900, "first_sync"))  # другой — идёт
            self.assertEqual(budget.check(self.db, "sync", "1", NOW + DAY)[1], "first_sync")  # завтра — снова

    def test_allowance_stops_at_account_share(self):
        budget.add(self.db, 30, NOW, account=7)
        with patch.object(budget.beta, "settings", return_value=self.conf):
            with budget.scope(1000, "followup", account=7):
                self.assertEqual(budget.allowance(self.db, NOW), 70)
            with budget.scope(1000, "followup"):
                self.assertEqual(budget.allowance(self.db, NOW), 970)

    def test_old_account_counters_pruned(self):
        budget.add(self.db, 1, NOW - 2 * DAY, account=1)
        budget.add(self.db, 1, NOW - DAY, account=1)
        budget.add(self.db, 1, NOW, account=2)
        keys = sorted(r[0] for r in self.db.execute("SELECT key FROM kv WHERE key LIKE 'od_acc:%'"))
        self.assertEqual(keys, ["od_acc:1000:2", "od_acc:999:1"])

    def test_bad_share_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.json")
            for bad in (0, 2, "много", -0.1):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"account_day_share": bad}, f)
                self.assertEqual(beta.settings(path)["account_day_share"], 0.1, bad)

    def test_job_wrapper_counts_into_account(self):
        """Сбор игрока идёт в scope его аккаунта: pipeline.spawn переносит счёт и в долю аккаунта."""
        self.assertEqual(budget.account_of("sync", "42"), 42)
        self.assertEqual(budget.account_of("followup", "42:9:1"), 42)
        self.assertIsNone(budget.account_of("catalog_refresh", "weekly"))
        self.assertIsNone(budget.account_of("sync", "x"))


class TestFollowupChain(DbCase):
    def test_one_chain_per_account(self):
        first = pipeline.match_ended(self.db, 5, 100)
        self.assertEqual(pipeline.match_ended(self.db, 5, 100), first)
        self.assertEqual(pipeline.match_ended(self.db, 5, 99), first)  # запоздавший сигнал старого — та же цепочка
        newer = pipeline.match_ended(self.db, 5, 101)  # следующая катка — заменяет ждущую цепочку
        keys = [r[0] for r in self.db.execute("SELECT key FROM jobs WHERE kind='followup'")]
        self.assertEqual(keys, ["5:101:0"])  # цепочка у аккаунта по-прежнему одна
        self.assertEqual(pipeline.match_ended(self.db, 5, 101), newer)
        first = newer
        other = pipeline.match_ended(self.db, 6, 100)  # чужой аккаунт — своя цепочка
        self.assertNotEqual(other, first)
        self.db.execute("UPDATE jobs SET state='done'")
        self.assertEqual(pipeline.match_ended(self.db, 5, 101), first)  # отработавшая — не перезапускается
        self.assertEqual(pipeline.match_ended(self.db, 5, 100), first)  # и старый матч после неё — тоже
        self.assertNotEqual(pipeline.match_ended(self.db, 5, 102), first)  # новый матч после цепочки — новая


class TestDevicesAndPending(DbCase):
    def test_trim_keeps_newest_five(self):
        uid = self.user(1)
        other = self.user(2)
        for i in range(6):
            self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', ?)",
                            ("h%d" % i, uid, i + 1))
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES ('o', ?, 'ПК', 0)", (other,))
        self.assertEqual(quota.trim_devices(self.db, "h5"), 1)
        revoked = [r[0] for r in self.db.execute("SELECT token_hash FROM devices WHERE revoked=1")]
        self.assertEqual(revoked, ["h0"])  # самое старое; чужое не тронуто
        self.assertEqual(quota.trim_devices(self.db, "h5"), 0)
        self.assertEqual(quota.trim_devices(self.db, "нет"), 0)

    def test_sync_pending(self):
        self.assertFalse(quota.sync_pending(self.db, 5))
        jobs.enqueue(self.db, "followup", "50:1:0")  # чужой аккаунт с похожим номером
        self.assertFalse(quota.sync_pending(self.db, 5))
        jobs.enqueue(self.db, "followup", "5:1:0")
        self.assertTrue(quota.sync_pending(self.db, 5))
        self.db.execute("UPDATE jobs SET state='done'")
        jobs.enqueue(self.db, "sync", "5")
        self.assertTrue(quota.sync_pending(self.db, 5))


class TestSeatQueue(DbCase):
    def conf(self, **over):
        return dict(beta.DEFAULTS, open=True, **over)

    def test_fifo_not_first_to_return(self):
        """Пример из аудита: u1 ждёт дольше всех, но u3 и u2 зашли раньше — место всё равно у u1."""
        self.user(10, created=50, seat=40)  # занятое место
        self.user(1, created=100, consent="v")
        self.user(2, created=200)
        self.user(3, created=300)
        conf = self.conf(seats=2)
        self.assertFalse(beta.grant(self.db, self.row(3)["id"], NOW, conf=conf))
        self.assertFalse(beta.grant(self.db, self.row(2)["id"], NOW, conf=conf))
        self.assertIsNotNone(self.row(1)["beta"])
        self.assertEqual(self.db.execute("SELECT key FROM jobs WHERE kind='sync'").fetchone()[0], "1")  # согласие есть
        self.assertEqual(beta.queue_position(self.db, self.row(2)), 1)

    def test_limits_seats_and_new_per_day(self):
        for aid in range(1, 6):
            self.user(aid, created=aid)
        self.assertEqual(beta.fill(self.db, NOW, self.conf(seats=10, new_per_day=2)), [1, 2])
        self.assertEqual(beta.fill(self.db, NOW, self.conf(seats=10, new_per_day=2)), [])  # лимит суток
        self.assertEqual(beta.fill(self.db, NOW + DAY, self.conf(seats=3, new_per_day=8)), [3])  # лимит мест
        self.assertEqual(beta.fill(self.db, NOW + DAY, dict(self.conf(seats=10), open=False)), [])  # набор закрыт

    def test_deleted_seat_still_counts_today(self):
        self.user(1, created=1)
        self.user(2, created=2)
        beta.fill(self.db, NOW, self.conf(new_per_day=1))
        self.db.execute("UPDATE users SET deleted=? WHERE account_id=1", (NOW,))
        self.assertEqual(beta.fill(self.db, NOW, self.conf(new_per_day=1)), [])  # удалить-войти не обходит лимит

    def test_taken_seat_goes_to_end(self):
        self.user(1, created=1, seat=5)
        self.user(2, created=2)
        self.assertTrue(beta.take_seat(self.db, self.row(1)["id"], NOW))
        self.assertFalse(beta.take_seat(self.db, self.row(1)["id"], NOW))
        self.assertEqual(beta.fill(self.db, NOW + DAY, self.conf(seats=1)), [2])
        self.assertEqual(beta.queue_position(self.db, self.row(1)), 1)

    def test_schedule_fills_in_background(self):
        self.user(1, created=1, consent="v")
        beta.set_open(self.db, True)
        with patch.object(beta, "settings", return_value=dict(beta.DEFAULTS)):
            pipeline.schedule(self.db, NOW)
        self.assertIsNotNone(self.row(1)["beta"])

    def test_db_switch_overrides_file(self):
        self.assertFalse(beta.is_open(self.db, dict(beta.DEFAULTS, open=False)))
        beta.set_open(self.db, True)
        self.assertTrue(beta.is_open(self.db, dict(beta.DEFAULTS, open=False)))
        beta.set_open(self.db, False)
        self.assertFalse(beta.is_open(self.db, dict(beta.DEFAULTS, open=True)))
        self.assertFalse(beta.settings()["open"])  # по умолчанию — только по приглашениям

    def test_undelete_keeps_seat_only_if_free(self):
        a = self.user(1, created=1, seat=5)
        self.user(2, created=2, seat=6)  # место отдали, пока 1 удалялся
        self.assertFalse(beta.after_undelete(self.db, a, NOW, dict(beta.DEFAULTS, seats=1)))
        self.assertEqual((self.row(1)["beta"], self.row(1)["queued"]), (None, NOW))
        b = self.user(3, created=3, seat=7)
        code = beta.create_invite(self.db, None)
        self.db.execute("UPDATE invites SET used_by=? WHERE code=?", (b, code))
        self.assertTrue(beta.after_undelete(self.db, b, NOW, dict(beta.DEFAULTS, seats=1)))  # приглашение — сверх
        self.assertTrue(beta.after_undelete(self.db, self.row(2)["id"], NOW, dict(beta.DEFAULTS, seats=5)))

    def test_ban_closes_everything(self):
        uid = self.user(1, seat=5, consent="v")
        self.db.execute("INSERT INTO sessions(token_hash, user_id, expires) VALUES ('s', ?, ?)", (uid, NOW + DAY))
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES ('d', ?, 'ПК', 1)", (uid,))
        jobs.enqueue(self.db, "sync", "1")
        jobs.enqueue(self.db, "followup", "1:2:0")
        self.assertTrue(beta.ban(self.db, uid, NOW))
        u = self.row(1)
        self.assertEqual((u["banned"], u["beta"]), (NOW, None))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT revoked FROM devices").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE state='queued'").fetchone()[0], 0)
        self.assertFalse(beta.ban(self.db, uid, NOW))
        self.assertIsNone(app.login(self.db, 1 + 1000, NOW, set()))  # вход закрыт
        self.assertTrue(beta.ban(self.db, uid, NOW + 5, False))
        self.assertEqual((self.row(1)["banned"], self.row(1)["queued"]), (None, NOW + 5))


    def test_token_issued_during_ban_does_not_work(self):
        """Гонка poll и бана: устройство вставлено уже после отзыва — токен заблокированному всё равно не служит."""
        uid = self.user(1, seat=5, consent="v")
        self.db.execute("INSERT INTO device_codes(device_hash, user_code, name, expires, user_id) "
                        "VALUES (?, 'ABCDEFGH', 'ПК', ?, ?)", (devices._hash("dc"), NOW + 600, uid))
        self.assertTrue(beta.ban(self.db, uid, NOW))
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', ?)",
                        (devices._hash("late"), uid, NOW))  # poll успел вставить устройство после отзыва
        self.assertIsNone(devices.user_of(self.db, "late"))
        self.assertEqual(devices.poll(self.db, "dc", NOW)[0], "expired")  # ждущий код снят баном

    def test_ban_is_one_transaction(self):
        uid = self.user(1, seat=5, consent="v")
        self.db.execute("INSERT INTO device_codes(device_hash, user_code, name, expires, user_id) "
                        "VALUES ('h', 'ABCDEFGH', 'ПК', ?, ?)", (NOW + 600, uid))
        self.db.execute("CREATE TRIGGER boom BEFORE DELETE ON device_codes BEGIN SELECT RAISE(ABORT, 'boom'); END")
        with self.assertRaises(Exception):
            beta.ban(self.db, uid, NOW)
        self.assertIsNone(self.row(1)["banned"])  # сбой посреди бана — ничего не применилось
        self.assertEqual(self.row(1)["beta"], 5)
        self.assertFalse(self.db.in_transaction)

class TestHttp(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")

    def enter(self, tail="a"):
        status, r, body = self.callback(openid_params(self.base, **{"openid.response_nonce": nonce(tail=tail)}))
        sid = [v for k, v in r.getheaders() if k == "Set-Cookie" and v.startswith("sid=")]
        return status, body, sid[0].split(";")[0][4:] if sid else None

    def h(self, sid, origin=True):
        return {"Cookie": "sid=" + sid, "Content-Type": "application/x-www-form-urlencoded",
                **({"Origin": self.base} if origin else {})}

    def post(self, path, sid, form, origin=True):
        return self.req(path, "POST", self.h(sid, origin), urllib.parse.urlencode(form))

    def player(self, aid, created=1, seat=None):
        """Другой игрок с сессией (без Steam: прямо в базе)."""
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, beta, consent_version) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (aid + 1000, aid, created, created, seat, beta.CONSENT_VERSION))
        return app.login(self.db, aid + 1000, int(time.time()), set())

    def test_admin_switch_and_access(self):
        _, _, sid = self.enter()
        self.assertEqual(self.post("/admin/beta", sid, {"open": "1"}, origin=False)[0], 403)  # без Origin
        self.assertFalse(beta.is_open(self.db))
        self.assertEqual(self.post("/admin/beta", sid, {"open": "x"})[0], 400)
        status, r, _ = self.post("/admin/beta", sid, {"open": "1"})
        self.assertEqual((status, r.getheader("Location")), (303, "/admin"))
        self.assertTrue(beta.is_open(self.db))
        self.assertIn("Закрыть набор", self.req("/admin", headers=self.h(sid))[2].decode())
        self.post("/admin/beta", sid, {"open": "0"})
        self.assertFalse(beta.is_open(self.db))
        page = self.req("/admin", headers=self.h(sid))[2].decode()
        self.assertIn("Открыть набор", page)
        self.assertIn("только по приглашениям", page)
        other = self.player(5)
        self.assertEqual(self.post("/admin/beta", other, {"open": "1"})[0], 404)  # не админ
        self.assertFalse(beta.is_open(self.db))
        # роль в базе без Steam ID в DT_ADMIN_STEAM_IDS не действует ни на странице, ни в POST, ни в /api/me
        self.srv.cfg.admins = set()
        self.assertEqual(self.post("/admin/beta", sid, {"open": "1"})[0], 404)
        self.assertEqual(self.req("/admin", headers=self.h(sid))[0], 404)
        self.assertIs(json.loads(self.req("/api/me", headers=self.h(sid))[2])["user"]["admin"], False)

    def test_admin_takes_seat_and_bans(self):
        _, _, sid = self.enter()
        other = self.player(5, seat=1)
        path = "/admin/players/5/"
        self.assertEqual(self.post(path + "seat", other, {})[0], 404)  # игрок чужое место не трогает
        self.assertEqual(self.post(path + "seat", sid, {}, origin=False)[0], 403)
        self.assertIn("Забрать место", self.req("/admin/players/5", headers=self.h(sid))[2].decode())
        status, r, _ = self.post(path + "seat", sid, {})
        self.assertEqual((status, r.getheader("Location")), (303, "/admin/players/5"))
        self.assertIsNone(self.db.execute("SELECT beta FROM users WHERE account_id=5").fetchone()[0])
        self.assertEqual(self.post(path + "seat", sid, {})[0], 400)  # места уже нет
        self.assertEqual(self.post(path + "ban", sid, {"ban": "1"})[0], 303)
        self.assertIsNone(json.loads(self.req("/api/me", headers=self.h(other))[2])["user"])  # сессия закрыта
        self.assertIn("Вход заблокирован", self.req("/admin/players/5", headers=self.h(sid))[2].decode())
        self.assertEqual(self.post("/admin/players/%d/ban" % AID, sid, {"ban": "1"})[0], 400)  # админа — нельзя
        self.assertEqual(self.post(path + "ban", sid, {"ban": "0"})[0], 303)
        self.assertIsNone(self.db.execute("SELECT banned FROM users WHERE account_id=5").fetchone()[0])

    def test_banned_login_is_refused(self):
        self.enter()
        beta.ban(self.db, self.db.execute("SELECT id FROM users WHERE steam_id=?", (STEAM_ID,)).fetchone()[0],
                 int(time.time()))
        status, body, sid = self.enter(tail="b")
        self.assertEqual((status, sid), (403, None))
        self.assertIn("Вход в этот аккаунт закрыт администратором", body.decode())

    def test_me_gives_seat_to_first_in_queue(self):
        self.srv.cfg.admins = set()
        conf = dict(beta.DEFAULTS, open=True, seats=1)
        with patch.object(beta, "settings", return_value=conf):
            holder = self.player(5, seat=1)
            first = self.player(6, created=10)
            _, _, sid = self.enter()  # вошёл позже всех: место не ему
            me = lambda s: json.loads(self.req("/api/me", headers=self.h(s))[2])["user"]  # noqa: E731
            self.assertEqual(me(sid)["beta"], {"seat": False, "queue": 2})
            # 5 потерял место и встал в очередь строго позже вошедшего: в ту же секунду порядок решал бы id
            self.db.execute("UPDATE users SET beta=NULL, queued=? WHERE account_id=5", (int(time.time()) + 60,))
            # место ушло первому в очереди — 6; 5 встал в конец, вошедший теперь следующий
            self.assertEqual(me(sid)["beta"], {"seat": False, "queue": 1})
            self.assertTrue(me(first)["beta"]["seat"])
            self.assertTrue(holder)

    def test_undelete_without_free_seat_waits(self):
        self.srv.cfg.admins = set()
        _, _, sid = self.enter()
        now = int(time.time())
        self.db.execute("UPDATE users SET beta=1, deleted=? WHERE steam_id=?", (now - 60, STEAM_ID))
        self.player(5, seat=2)  # единственное место отдали
        with patch.object(beta, "settings", return_value=dict(beta.DEFAULTS, seats=1)):
            self.assertEqual(self.req("/api/me/undelete", "POST", self.h(sid), "")[0], 200)
        row = self.db.execute("SELECT deleted, beta FROM users WHERE steam_id=?", (STEAM_ID,)).fetchone()
        self.assertEqual(tuple(row), (None, None))

    def test_manual_sync_not_doubled(self):
        _, _, sid = self.enter()
        self.req("/api/me/consent", "POST", {**self.h(sid), "Content-Type": "application/json"},
                 json.dumps({"version": beta.CONSENT_VERSION}))
        syncs = lambda: self.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='sync'").fetchone()[0]  # noqa: E731
        self.assertEqual(syncs(), 1)  # первый сбор уже ждёт
        make_catalog(self.srv.cfg.data)
        hj = {**self.h(sid), "Content-Type": "application/json"}
        for _ in range(3):
            self.assertEqual(self.req("/api/me/heroes", "PUT", hj, json.dumps({"heroes": [{"hero_id": 67}]}))[0], 200)
        self.assertEqual(syncs(), 1)
        self.db.execute("UPDATE jobs SET state='done', created=created-61")
        jobs.enqueue(self.db, "followup", "%d:9:0" % AID)  # ждёт звено цепочки — ручной сбор не нужен
        status, _, body = self.req("/api/sync", "POST", hj, "{}")
        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "queued": True}))
        self.req("/api/me/heroes", "PUT", hj, json.dumps({"heroes": [{"hero_id": 2}]}))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='sync' AND state='queued'").fetchone()[0], 0)

    def test_manual_syncs_per_day(self):
        _, _, sid = self.enter()
        self.req("/api/me/consent", "POST", {**self.h(sid), "Content-Type": "application/json"},
                 json.dumps({"version": beta.CONSENT_VERSION}))
        make_catalog(self.srv.cfg.data)
        hj = {**self.h(sid), "Content-Type": "application/json"}
        for _ in range(quota.MANUAL_PER_DAY):
            accounts.allow(self.db, quota.manual_key(AID), quota.MANUAL_PER_DAY, 86400)
        self.db.execute("UPDATE jobs SET state='done', created=created-61")
        self.assertEqual(self.req("/api/sync", "POST", hj, "{}")[0], 429)
        self.req("/api/me/heroes", "PUT", hj, json.dumps({"heroes": [{"hero_id": 67}]}))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='sync' AND state='queued'").fetchone()[0], 0)

    def test_device_link_trims_old(self):
        _, _, sid = self.enter()
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        for i in range(5):
            self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', ?)",
                            ("old%d" % i, uid, i + 1))
        hj = {"Content-Type": "application/json"}
        start = json.loads(self.req("/api/v1/device/start", "POST", hj, json.dumps({"name": "новый"}))[2])
        devices.approve(self.db, start["user_code"], uid, int(time.time()))
        got = json.loads(self.req("/api/v1/device/poll", "POST", hj,
                                  json.dumps({"device_code": start["device_code"]}))[2])
        self.assertIn("token", got)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM devices WHERE revoked=0").fetchone()[0], quota.MAX_DEVICES)
        self.assertEqual(self.db.execute("SELECT revoked FROM devices WHERE token_hash='old0'").fetchone()[0], 1)

    def test_vote_only_known_experiments(self):
        _, _, sid = self.enter()
        hj = {**self.h(sid), "Content-Type": "application/json"}
        vote = lambda exp: self.req("/api/vote", "POST", hj, json.dumps(  # noqa: E731
            {"match_id": 1, "value": "A", "exp": exp, "models": "m1,m2"}))[0]
        self.assertEqual(vote("мусор-%d" % 1), 400)
        self.assertEqual(vote("x" * 40), 400)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM votes").fetchone()[0], 0)
        self.assertIn("e2", app.vote_exps())

    def test_healthz_only_ok(self):
        jobs.enqueue(self.db, "sync", "1")
        self.assertEqual(self.req("/healthz")[2], b"ok\n")

    def test_purge_drops_account_limits(self):
        accounts.allow(self.db, quota.match_end_key(AID), 1, 3600)
        accounts.allow(self.db, quota.manual_key(AID), 1, 86400)
        self.enter()
        self.db.execute("UPDATE users SET deleted=1")
        self.assertTrue(accounts.purge(self.srv.cfg, self.db, AID))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM limits WHERE key LIKE 'match_end:%' "
                                         "OR key LIKE 'sync_day:%'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
