"""Мини-CRM /admin: миграция 8, счёт гостей без cookie (DNT/GPC, боты, без IP в базе), источник регистрации,
дни активности и связь клиента, сводка (каждая цифра на фикстурной базе), таблица и карточка игрока, очистка при
удалении и выгрузка. Без сети (кроме 127.0.0.1)."""
import json
import os
import tempfile
import time
import unittest
import urllib.parse
import zipfile
from types import SimpleNamespace

from server import accounts, admin, backup, beta, crm, db as dbm, devices, pipeline, usage

try:
    from backend.test_server import STEAM_ID, ServerCase, nonce, openid_params
except ImportError:  # запуск как tests.backend.test_crm
    from tests.backend.test_server import STEAM_ID, ServerCase, nonce, openid_params

AID = STEAM_ID - 76561197960265728
DAY = 86400
TODAY = 20444  # понедельник (week_start(TODAY) == TODAY)
NOW = TODAY * DAY + 12 * 3600


def v7_db(path):
    db = dbm.connect(path)
    for n, step in enumerate(dbm.MIGRATIONS[:7], 1):
        if callable(step):
            db.execute("BEGIN")
            step(db)
            db.execute("COMMIT")
        else:
            db.executescript("BEGIN;" + step + "COMMIT;")
        db.execute(f"PRAGMA user_version={n}")
    return db


class TestMigration8(unittest.TestCase):
    def test_from_v7_with_data(self):
        with tempfile.TemporaryDirectory() as d:
            db = v7_db(os.path.join(d, "a.db"))
            try:
                db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, beta) VALUES (1, 10, ?, ?, 1)",
                           (100 * DAY + 5, 100 * DAY + 5))
                db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES ('h', 1, 'ПК', 7)")
                db.execute("INSERT INTO usage(user_id, day, kind, props) VALUES (1, 101, 'visit', '{}'), "
                           "(1, 102, 'overlay_match', '{}'), (1, 102, 'goal_shown', '{}'), (NULL, 103, 'visit', '{}'), "
                           "(77, 104, 'visit', '{}')")
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
                u = db.execute("SELECT * FROM users").fetchone()
                self.assertEqual((u["source"], u["crm_status"], u["matches"], u["beta"]), (None, "new", None, 1))
                d0 = db.execute("SELECT name, created, last_seen, version FROM devices").fetchone()
                self.assertEqual(tuple(d0), ("ПК", 7, None, None))
                self.assertEqual([tuple(r) for r in db.execute("SELECT user_id, day, site, client FROM user_days "
                                                               "ORDER BY day")],
                                 [(1, 100, 1, 0), (1, 101, 1, 0), (1, 102, 1, 1)])  # гость и чужой id — нет
                for table in ("admin_notes", "visits", "traffic_daily"):
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0], 0)
                db.execute("PRAGMA user_version=7")  # процесс умер до записи номера: повтор не падает
                dbm.migrate(db)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM user_days").fetchone()[0], 3)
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

    def dump(self):
        return "\n".join(self.db.iterdump())


class TestVisits(DbCase):
    def test_one_row_per_key_rollover_and_no_address(self):
        own = "dotaimprove.example"
        for addr, ua, ref in (("203.0.113.9", "Firefox/1", "https://www.google.com/search?q=dota"),
                              ("203.0.113.9", "Firefox/1", "https://www.google.com/"),
                              ("198.51.100.7", "Chrome/2", "https://dotaimprove.example/u/1/")):
            crm.count_visit(self.db, "/", addr, ua, ref, "utm_source=Reddit", own, now=NOW)
        rows = [tuple(r) for r in self.db.execute("SELECT day, section, ref, utm, n FROM visits ORDER BY n")]
        self.assertEqual(rows, [(TODAY, "/", crm.INTERNAL, "reddit", 1), (TODAY, "/", "google.com", "reddit", 2)])
        for secret in ("203.0.113.9", "198.51.100.7", "Firefox", "Chrome", "search?q"):
            self.assertNotIn(secret, self.dump())
        salt = json.loads(self.db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone()[0])
        self.assertEqual(salt["day"], TODAY)
        # новые сутки: тот же человек — другой ключ; прошлые сутки свёрнуты и стёрты вместе с солью
        crm.count_visit(self.db, "/u", "203.0.113.9", "Firefox/1", "", "", own, now=NOW + DAY)
        self.assertEqual(self.db.execute("SELECT day FROM visits").fetchall()[0][0], TODAY + 1)
        new_salt = json.loads(self.db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone()[0])
        self.assertNotEqual(new_salt["salt"], salt["salt"])
        daily = {(r[0], r[1]): (r[2], r[3]) for r in self.db.execute(
            "SELECT kind, key, visits, uniques FROM traffic_daily WHERE day=?", (TODAY,))}
        self.assertEqual(daily, {("all", ""): (3, 2), ("section", "/"): (3, 2), ("ref", "google.com"): (2, 1),
                                 ("ref", crm.INTERNAL): (1, 1), ("utm", "reddit"): (3, 2)})

    def test_prune_without_visits_drops_old_keys_salt_and_old_days(self):
        crm.count_visit(self.db, "/", "203.0.113.9", "UA", "", "", "x", now=NOW)
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (1, 2, 0, 0)")
        self.db.execute("INSERT INTO user_days(user_id, day, site) VALUES (1, ?, 1), (1, ?, 1)",
                        (TODAY + 2 - 91, TODAY + 2 - 90))
        crm.prune(self.db, NOW + 2 * DAY)  # гостей больше не было: уборка ночной задачей
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM visits").fetchone()[0], 0)
        self.assertIsNone(self.db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone())
        self.assertEqual(self.db.execute("SELECT uniques FROM traffic_daily WHERE kind='all'").fetchone()[0], 1)
        self.assertEqual([r[0] for r in self.db.execute("SELECT day FROM user_days")], [TODAY + 2 - 90])
        crm.prune(self.db, NOW + 2 * DAY)  # повтор ничего не теряет
        self.assertEqual(self.db.execute("SELECT uniques FROM traffic_daily WHERE kind='all'").fetchone()[0], 1)

    def test_late_visit_keeps_salt_and_rolled_up_day(self):
        """Поток взял время до полуночи, а записал после смены суток: соль не откатывается (и после перезапуска),
        визит идёт в текущие сутки; строка прошлых суток, появившаяся после свёртки, прибавляется к сводке."""
        for i in range(3):
            crm.count_visit(self.db, "/", "203.0.113.%d" % i, "UA", "", "", "x", now=NOW)
        crm.count_visit(self.db, "/", "198.51.100.1", "UA", "", "", "x", now=(TODAY + 1) * DAY)  # первый хит суток
        salt = self.db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone()[0]
        for restart in (False, True):
            if restart:
                crm._salts.clear()  # перезапуск процесса: соль есть только в kv
            crm.count_visit(self.db, "/", "203.0.113.0", "UA", "", "", "x", now=(TODAY + 1) * DAY - 1)
            self.assertEqual(self.db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone()[0], salt)
        self.assertEqual([r[0] for r in self.db.execute("SELECT DISTINCT day FROM visits")], [TODAY + 1])
        self.assertEqual(tuple(self.db.execute("SELECT SUM(n), COUNT(DISTINCT hash) FROM visits").fetchone()), (3, 2))
        # INSERT прошлых суток ждал блокировку, пока другой поток сворачивал сутки: сводка не затирается
        self.db.execute("INSERT INTO visits(day, hash, section) VALUES (?, 'late', '/')", (TODAY,))
        crm.prune(self.db, NOW + DAY)
        self.assertEqual(tuple(self.db.execute("SELECT visits, uniques FROM traffic_daily WHERE day=? AND kind='all'",
                                               (TODAY,)).fetchone()), (4, 4))
        self.assertEqual(self.db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone()[0], salt)

    def test_rollup_job_prunes_visits(self):
        crm.count_visit(self.db, "/", "203.0.113.9", "UA", "", "", "x", now=NOW)
        usage.rollup(self.cfg, self.db, now=NOW + DAY)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM visits").fetchone()[0], 0)

    def test_countable(self):
        ua = {"User-Agent": "Mozilla/5.0 Firefox/130"}
        self.assertTrue(crm.countable(ua))
        self.assertFalse(crm.countable({**ua, "DNT": "1"}))
        self.assertFalse(crm.countable({**ua, "Sec-GPC": "1"}))
        self.assertFalse(crm.countable({**ua, "Cookie": "lang=ru; sid=abc"}))
        self.assertTrue(crm.countable({**ua, "Cookie": "lang=ru"}))
        for bot in ("Googlebot/2.1", "curl/8", "python-requests/2", "TelegramBot (like TwitterBot)",
                    "facebookexternalhit/1.1", "Discordbot", "Slack-ImgProxy (+preview)", ""):
            self.assertFalse(crm.countable({"User-Agent": bot}), bot)

    def test_source_and_section(self):
        self.assertEqual(crm.source_of("https://www.reddit.com/r/DotA2/x", "", "me.net"), "ref:reddit.com")
        self.assertEqual(crm.source_of("https://me.net/", "", "me.net"), "")
        self.assertEqual(crm.source_of("https://t.co/", "utm_source=YouTube", "me.net"), "utm:youtube")
        self.assertEqual(crm.source_of("", "utm_source=<script>", "me.net"), "")
        self.assertEqual([crm.section(p) for p in ("/", "/en", "/u/5/", "/s/abc/", "/join/x", "/terms", "/app.js")],
                         ["/", "/", "/u", "/s", "/join", "/terms", None])


class TestBackupWithoutGuestKeys(DbCase):
    def test_nightly_copy_has_no_visits_or_salt(self):
        """Ключ гостя и соль живут ≤ 48 ч (политика), копия базы — 7 дней: в копию они не идут, остальное на месте,
        живая база не тронута."""
        fixture(self.db)
        salt = json.loads(self.db.execute("SELECT value FROM kv WHERE key='visit_salt'").fetchone()[0])["salt"]
        hashes = [r[0] for r in self.db.execute("SELECT hash FROM visits")]
        self.assertTrue(hashes)
        st = backup.make(self.cfg, self.db, now=NOW + 3 * 3600, env={},
                         disk_usage=lambda p: SimpleNamespace(free=10 ** 12))
        self.assertTrue(st["db"] and os.path.exists(st["db"]))
        self.assertEqual([n for n in os.listdir(backup.folder(self.cfg)) if ".tmp" in n], [])
        with open(st["db"], "rb") as f:
            raw = f.read()
        for secret in [salt] + hashes:  # ни в строках, ни в освобождённых страницах файла
            self.assertNotIn(secret.encode(), raw)
        copy = dbm.connect(st["db"])
        try:
            self.assertEqual(copy.execute("SELECT COUNT(*) FROM visits").fetchone()[0], 0)
            self.assertIsNone(copy.execute("SELECT 1 FROM kv WHERE key='visit_salt'").fetchone())
            for table in ("users", "devices", "user_days", "usage", "traffic_daily"):
                self.assertEqual(copy.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0],
                                 self.db.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0], table)
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            copy.close()
        self.assertEqual(sorted(r[0] for r in self.db.execute("SELECT hash FROM visits")), sorted(hashes))
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM kv WHERE key='visit_salt'").fetchone())


class TestMarks(DbCase):
    def setUp(self):
        super().setUp()
        self.uid = self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (1, 2, 0, 0)"
                                   ).lastrowid

    def test_user_day_written_once_per_day(self):
        self.assertTrue(crm.mark_user(self.db, self.uid, "site", NOW))
        self.db.execute("DELETE FROM user_days")
        self.assertFalse(crm.mark_user(self.db, self.uid, "site", NOW + 60))  # из памяти: записи нет
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM user_days").fetchone()[0], 0)
        self.assertTrue(crm.mark_user(self.db, self.uid, "client", NOW + 60))
        self.assertTrue(crm.mark_user(self.db, self.uid, "site", NOW + DAY))
        self.assertEqual([tuple(r) for r in self.db.execute("SELECT day, site, client FROM user_days ORDER BY day")],
                         [(TODAY, 0, 1), (TODAY + 1, 1, 0)])

    def test_device_touch_hourly_and_on_version_change(self):
        self.db.execute("INSERT INTO devices(token_hash, user_id, created) VALUES ('h', ?, 0)", (self.uid,))
        self.assertTrue(crm.touch_device(self.db, "h", None, NOW))
        self.assertFalse(crm.touch_device(self.db, "h", None, NOW + 60))
        self.assertTrue(crm.touch_device(self.db, "h", "0.1.14", NOW + 120))
        self.assertEqual(tuple(self.db.execute("SELECT last_seen, version FROM devices").fetchone()),
                         (NOW + 120, "0.1.14"))
        self.assertTrue(crm.touch_device(self.db, "h", None, NOW + 3600))
        self.assertEqual(tuple(self.db.execute("SELECT last_seen, version FROM devices").fetchone()),
                         (NOW + 3600, "0.1.14"))

    def test_busy_database_does_not_fail_request(self):
        """База занята дольше busy_timeout: отметка пропускается без исключения (запрос не падает 500) и
        пишется следующим запросом."""
        self.db.execute("INSERT INTO devices(token_hash, user_id, created) VALUES ('h', ?, 0)", (self.uid,))
        other = dbm.connect(self.cfg.db)
        self.addCleanup(other.close)
        self.db.execute("PRAGMA busy_timeout=0")
        other.execute("BEGIN IMMEDIATE")
        try:
            self.assertFalse(crm.mark_user(self.db, self.uid, "site", NOW))
            self.assertFalse(crm.touch_device(self.db, "h", "0.1.14", NOW))
        finally:
            other.execute("ROLLBACK")
        self.assertTrue(crm.mark_user(self.db, self.uid, "site", NOW + 60))
        self.assertTrue(crm.touch_device(self.db, "h", "0.1.14", NOW + 60))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM user_days").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT version FROM devices").fetchone()[0], "0.1.14")

    def test_version_of(self):
        self.assertEqual(crm.version_of({"match_id": 1, "client_version": "0.1.13"}), "0.1.13")
        self.assertEqual(crm.version_of({"kind": "client_update", "from": "0.1.12", "to": "0.1.13"}), "0.1.13")
        self.assertIsNone(crm.version_of({"version": "x" * 30}))


def fixture(db):
    """Фикстурная база сводки: числа в TestOverview посчитаны руками по этим строкам."""
    def user(steam, created, consent=True, seat=True, source=None, new=0, matches=0, deleted=None):
        return db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, consent_version, beta, source, "
                          "new_matches, matches, deleted, name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (steam, steam + 1000, created, created, "v" if consent else None, created if seat else None,
                           source, new, matches, deleted, "Игрок %d" % steam)).lastrowid
    a = user(1, NOW - 2 * DAY, source="utm:reddit", new=3, matches=5)
    b = user(2, NOW - 10 * DAY, source="invite:Серёга")
    c = user(3, NOW - 20 * DAY, seat=False, consent=False, source="direct")
    d = user(4, NOW - 60 * DAY, new=2, matches=10)
    e = user(5, NOW - DAY, source="direct", deleted=NOW - 3600)  # удаляется: нигде не считается (и в активных)
    for uid, token, revoked, seen, version in ((a, "ta", 0, NOW - 3600, "0.1.13"), (b, "tb", 1, NOW - 3 * DAY, "0.1.12"),
                                               (d, "td", 0, NOW - 5 * DAY, "0.1.12")):
        db.execute("INSERT INTO devices(token_hash, user_id, name, created, revoked, last_seen, version) "
                   "VALUES (?, ?, 'ПК', ?, ?, ?, ?)", (token, uid, seen - 100, revoked, seen, version))
    pipeline.event(db, 1001, "gsi_ok", now=NOW - DAY)
    usage.record(db, a, "goal_result", {"match_id": 9, "rule_id": "R-DEATHS", "met": True}, NOW - DAY)
    usage.record(db, d, "goal_result", {"match_id": 8, "rule_id": "R-DEATHS", "met": False}, NOW - DAY)
    db.execute("DELETE FROM user_days")
    for uid, day in ((a, TODAY), (a, TODAY - 1), (b, TODAY - 8), (d, TODAY - 3), (d, TODAY - 40), (e, TODAY)):
        db.execute("INSERT INTO user_days(user_id, day, site) VALUES (?, ?, 1)", (uid, day))
    rows = [(TODAY - 1, "all", "", 10, 4), (TODAY - 1, "ref", "google.com", 6, 3), (TODAY - 1, "ref", crm.INTERNAL, 4, 1),
            (TODAY - 1, "section", "/", 10, 4), (TODAY - 1, "utm", "reddit", 5, 2),
            (TODAY - 10, "all", "", 5, 2), (TODAY - 10, "ref", "", 5, 2), (TODAY - 10, "section", "/u", 5, 2),
            (TODAY - 40, "all", "", 100, 50), (TODAY - 40, "ref", "old.example", 100, 50)]
    db.executemany("INSERT INTO traffic_daily(day, kind, key, visits, uniques) VALUES (?, ?, ?, ?, ?)", rows)
    for addr, ua, sec, ref, query in (("203.0.113.1", "UA1", "/", "https://google.com/", ""),
                                      ("203.0.113.1", "UA1", "/", "https://google.com/", ""),
                                      ("203.0.113.2", "UA2", "/join", "", "utm_source=x")):
        crm.count_visit(db, sec, addr, ua, ref, query, "me.example", now=NOW)
    return {"a": a, "b": b, "c": c, "d": d}


class TestOverview(DbCase):
    def test_every_number(self):
        fixture(self.db)
        o = admin.overview(self.cfg, self.db, NOW)
        g = o["guests"]
        self.assertEqual([(g[n]["uniques"], g[n]["visits"]) for n in (1, 7, 30)], [(2, 3), (6, 13), (8, 18)])
        self.assertEqual(o["new"], {1: 0, 7: 1, 30: 3})
        self.assertEqual(o["active"], {1: 1, 7: 2, 30: 3})
        self.assertEqual(o["players"], 4)
        self.assertEqual(o["seats"][0], 3)
        self.assertEqual(o["clients"], {"7d": 2, "24h": 1, "versions": {"0.1.13": 1, "0.1.12": 1}})
        self.assertEqual(o["funnel"], [("guests", 8), ("login", 3), ("consent", 2), ("client", 2), ("match", 1),
                                       ("overlay", 1), ("goal", 1)])
        self.assertEqual(o["guest_sources"], [("google.com", 4), ("", 3)])  # свой сайт не источник
        self.assertEqual(o["guest_utm"], [("reddit", 2), ("x", 1)])
        self.assertEqual(o["guest_sections"], [("/", 5), ("/u", 2), ("/join", 1)])
        self.assertEqual(o["signup_sources"], [("direct", 1), ("invite:Серёга", 1), ("utm:reddit", 1), ("—", 1)])
        one = lambda n, done=True: (n, 1, done)  # noqa: E731 — done=False: неделя идёт, доля ещё растёт
        self.assertEqual(o["retention"], [
            (TODAY - 7, 1, [one(1, False)] + [None] * 7),
            (TODAY - 14, 1, [one(0), one(0, False)] + [None] * 6),
            (TODAY - 21, 1, [one(0), one(0), one(0, False)] + [None] * 5),
            (TODAY - 63, 1, [one(0), one(0), one(1), one(0), one(0), one(0), one(0), one(1)])])
        html_ = admin.overview_html(self.db, NOW, self.cfg)
        self.assertIn("Воронка за 30 дней", html_)
        self.assertIn("100 %<span class=\"muted\"> 1 идёт</span>", html_)
        self.assertNotIn("Игрок 1", html_)  # сводка без имён

    def test_stages(self):
        ids = fixture(self.db)
        rows = {r["id"]: r for r in admin.player_rows(self.cfg, self.db, NOW)}
        self.assertEqual({k: rows[v]["stage"] for k, v in ids.items()},
                         {"a": "goal", "b": "client", "c": "login", "d": "match"})
        self.assertEqual((rows[ids["a"]]["client_version"], rows[ids["b"]]["client_version"]), ("0.1.13", None))

    def test_goal_met_read_from_json_not_text(self):
        """props без пробелов после двоеточия (иной json.dumps): цель всё равно выполнена; met не true — нет."""
        ids = fixture(self.db)
        self.db.execute("UPDATE usage SET props=? WHERE kind='goal_result' AND user_id=?",
                        ('{"match_id":9,"met":true,"rule_id":"R-DEATHS"}', ids["a"]))
        self.db.execute("UPDATE users SET new_matches=1 WHERE id=?", (ids["d"],))
        self.db.execute("INSERT INTO usage(user_id, day, kind, props) VALUES (?, ?, 'overlay_match', '{}'), "
                        "(?, ?, 'goal_result', ?)", (ids["d"], TODAY, ids["d"], TODAY, '{"met": "true", "x": 1}'))
        rows = {r["id"]: r for r in admin.player_rows(self.cfg, self.db, NOW)}
        self.assertEqual((rows[ids["a"]]["stage"], rows[ids["d"]]["stage"]), ("goal", "overlay"))

    def test_matches_filled_once_from_snapshot(self):
        uid = self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (9, 99, 150, 150)"
                              ).lastrowid
        folder = pipeline.player_dir(self.cfg, 99)
        os.makedirs(folder)
        with open(os.path.join(folder, "p99.json"), "w", encoding="utf-8") as f:
            json.dump({"matches": [{"id": 1, "t": 100}, {"id": 2, "t": 200}, {"id": 3, "t": 300}]}, f)
        row = [r for r in admin.player_rows(self.cfg, self.db, NOW) if r["id"] == uid][0]
        self.assertEqual((row["matches"], row["new_matches"]), (3, 2))
        self.assertEqual(tuple(self.db.execute("SELECT matches, new_matches FROM users WHERE id=?", (uid,)).fetchone()),
                         (3, 2))


class TestPurgeAndExport(DbCase):
    def setUp(self):
        super().setUp()
        self.ids = fixture(self.db)
        self.user = self.db.execute("SELECT * FROM users WHERE id=?", (self.ids["a"],)).fetchone()
        crm.add_note(self.db, self.user["id"], "Написал в Discord", NOW)
        crm.set_status(self.db, self.user["id"], "tester")

    def test_export_has_everything_about_player(self):
        accounts.export(self.cfg, self.db, self.user["account_id"])
        with zipfile.ZipFile(accounts.export_path(self.cfg, self.user["account_id"])) as z:
            rows = json.loads(z.read("account.json"))
        self.assertEqual((rows["user"]["source"], rows["user"]["crm_status"]), ("utm:reddit", "tester"))
        self.assertEqual([n["text"] for n in rows["admin_notes"]], ["Написал в Discord"])
        self.assertEqual([d["day"] for d in rows["days"]], [TODAY - 1, TODAY])
        self.assertEqual([u["kind"] for u in rows["usage"]], ["goal_result"])
        self.assertEqual(rows["devices"][0]["version"], "0.1.13")

    def test_purge_erases_days_and_notes(self):
        uid = self.user["id"]
        accounts.request_delete(self.db, self.user, NOW)
        self.assertTrue(accounts.purge(self.cfg, self.db, self.user["account_id"], now=NOW + 8 * DAY))
        for table in ("user_days", "admin_notes", "devices", "usage"):
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM %s WHERE user_id=?" % table, (uid,)).fetchone()[0],
                             0, table)
        self.assertGreater(self.db.execute("SELECT COUNT(*) FROM user_days").fetchone()[0], 0)  # чужие остались

    def test_cascade_without_purge(self):
        self.db.execute("DELETE FROM users WHERE id=?", (self.user["id"],))
        for table in ("user_days", "admin_notes"):
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM %s WHERE user_id=?" % table,
                                             (self.user["id"],)).fetchone()[0], 0)


class TestHttp(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")

    UA = {"User-Agent": "Mozilla/5.0 Firefox/130"}

    def wait_visits(self, n, timeout=3):
        """Визит пишется после ответа: ждём, пока строк станет n."""
        end = time.time() + timeout
        while time.time() < end:
            got = self.db.execute("SELECT COALESCE(SUM(n), 0) FROM visits").fetchone()[0]
            if got >= n:
                break
            time.sleep(0.02)
        time.sleep(0.1)  # и чтобы «лишние» успели бы записаться, если бы были
        return self.db.execute("SELECT COALESCE(SUM(n), 0) FROM visits").fetchone()[0]

    def test_guest_visits_counted_without_address(self):
        self.srv.cfg.trust_proxy = True
        for ip in ("203.0.113.9", "198.51.100.7"):
            status, r, _ = self.req("/", headers={**self.UA, "X-Real-IP": ip, "Referer": "https://www.youtube.com/watch?v=1"})
            self.assertEqual((status, r.getheader("Set-Cookie")), (200, None))  # политика: для счёта cookie нет
        status, r, _ = self.req("/terms?utm_source=tg", headers={**self.UA, "X-Real-IP": "203.0.113.9"})
        self.assertEqual((status, r.getheader("Set-Cookie")), (200, None))
        self.assertEqual(self.wait_visits(3), 3)
        rows = sorted(tuple(r) for r in self.db.execute("SELECT section, ref, utm, n FROM visits"))
        self.assertEqual(rows, [("/", "youtube.com", "", 1), ("/", "youtube.com", "", 1), ("/terms", "", "tg", 1)])
        self.assertEqual(self.db.execute("SELECT COUNT(DISTINCT hash) FROM visits").fetchone()[0], 2)
        dump = "\n".join(self.db.iterdump())
        for secret in ("203.0.113.9", "198.51.100.7", "Firefox", "watch?v"):
            self.assertNotIn(secret, dump)

    def test_not_counted(self):
        sid = self.login()
        for headers in ({**self.UA, "DNT": "1"}, {**self.UA, "Sec-GPC": "1"}, {"User-Agent": "Googlebot/2.1"},
                        {"User-Agent": "curl/8.4"}, {**self.UA, "Cookie": "sid=" + sid}):
            self.req("/terms", headers=headers)
        self.req("/terms", "HEAD", self.UA)
        self.req("/app.js", headers=self.UA)          # не страница
        self.req("/u/999/", headers=self.UA)          # 404
        self.req("/u/%d/data/p%d.json" % (AID, AID), headers=self.UA)  # данные
        self.req("/privacy", headers=self.UA)         # барьер: этот считается
        self.assertEqual(self.wait_visits(1), 1)
        self.assertEqual(self.db.execute("SELECT section FROM visits").fetchone()[0], "/privacy")

    def test_signup_source_from_login_link(self):
        _, _, body = self.req("/", headers={**self.UA, "Referer": "https://www.reddit.com/r/DotA2/"})
        self.assertIn("/auth/steam?lang=", body.decode())
        self.assertIn("&amp;src=ref:reddit.com", body.decode())
        status, r, _ = self.req("/auth/steam?lang=ru&src=ref:reddit.com")
        state = [v for k, v in r.getheaders() if k == "Set-Cookie" and v.startswith("login_state=")][0]
        value = state.split(";")[0].split("=", 1)[1]
        self.assertTrue(value.endswith(".ref:reddit.com"))
        status, r, _ = self.req("/auth/steam/callback?" + self.query(), headers={"Cookie": "login_state=s1.ref:reddit.com"})
        self.assertEqual(status, 302)
        u = self.db.execute("SELECT source, crm_status FROM users").fetchone()
        self.assertEqual(tuple(u), ("ref:reddit.com", "new"))
        self.assertEqual(self.db.execute("SELECT site FROM user_days").fetchone()[0], 1)
        # повторный вход источник не меняет
        self.req("/auth/steam/callback?" + self.query("again"), headers={"Cookie": "login_state=s1.utm:other"})
        self.assertEqual(self.db.execute("SELECT source FROM users").fetchone()[0], "ref:reddit.com")

    def query(self, tail="abc"):
        return urllib.parse.urlencode({**openid_params(self.base, **{"openid.response_nonce": nonce(tail=tail)}),
                                       "state": "s1"})

    def test_signup_source_invite_and_direct(self):
        self.srv.cfg.admins = set()  # админ получает место без кода: приглашение не гасится
        code = beta.create_invite(self.db, "Серёга с форума", NOW)
        self.req("/auth/steam/callback?" + self.query(), headers={"Cookie": "login_state=s1.utm:x; join=" + code})
        self.assertEqual(self.db.execute("SELECT source FROM users").fetchone()[0], "invite:Серёга с форума")
        self.db.execute("DELETE FROM users")
        self.req("/auth/steam/callback?" + self.query("b"), headers={"Cookie": "login_state=s1"})
        self.assertEqual(self.db.execute("SELECT source FROM users").fetchone()[0], "direct")
        self.db.execute("DELETE FROM users")
        self.req("/auth/steam/callback?" + self.query("c"), headers={"Cookie": "login_state=s1.<b>bad"})
        self.assertEqual(self.db.execute("SELECT source FROM users").fetchone()[0], "direct")

    def test_client_marks_day_device_and_version(self):
        self.login()
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.db.execute("DELETE FROM user_days")
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', 1)",
                        (devices._hash("tok"), uid))
        h = {"Authorization": "Bearer tok", "Content-Type": "application/json"}
        self.assertEqual(self.req("/api/v1/client/me", "POST", h, "{}")[0], 200)
        self.assertEqual(self.req("/api/v1/client/match_end", "POST", h,
                                  json.dumps({"match_id": 5, "client_version": "0.1.14"}))[0], 200)
        self.assertEqual(self.req("/api/v1/client/usage", "POST", h, json.dumps(
            {"kind": "client_update", "from": "0.1.14", "to": "0.1.15", "ok": False}))[0], 200)
        dev = self.db.execute("SELECT last_seen, version FROM devices").fetchone()
        self.assertGreater(dev["last_seen"], time.time() - 60)
        self.assertEqual(dev["version"], "0.1.14")  # неудачное обновление версию не меняет
        self.assertEqual(tuple(self.db.execute("SELECT site, client FROM user_days").fetchone()), (0, 1))

    def admin_sid(self):
        sid = self.login()
        self.db.execute("UPDATE users SET name='Админ'")
        return sid

    def test_admin_pages_access(self):
        self.assertEqual(self.req("/admin/players")[0], 404)
        self.srv.cfg.admins = set()
        sid = self.login()
        aid = self.db.execute("SELECT account_id FROM users").fetchone()[0]
        h = {"Cookie": "sid=" + sid}
        for path in ("/admin/players", "/admin/players/%d" % aid):
            self.assertEqual(self.req(path, headers=h)[0], 404, path)  # обычный игрок
        post = {**h, "Origin": self.base, "Content-Type": "application/x-www-form-urlencoded"}
        self.assertEqual(self.req("/admin/players/%d/note" % aid, "POST", post, "text=x")[0], 404)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM admin_notes").fetchone()[0], 0)
        self.assertEqual(self.req("/admin/players", "HEAD", h)[0], 405)

    def test_admin_players_table_card_and_forms(self):
        sid = self.admin_sid()
        ids = fixture(self.db)
        h = {"Cookie": "sid=" + sid}
        status, _, body = self.req("/admin/players?sort=name&dir=asc", headers=h)
        page = body.decode()
        self.assertEqual(status, 200)
        names = [n for n in ("Админ", "Игрок 1", "Игрок 2", "Игрок 3", "Игрок 4") if n in page]
        self.assertEqual(sorted(names, key=page.index), ["Админ", "Игрок 1", "Игрок 2", "Игрок 3", "Игрок 4"])
        self.assertNotIn("Игрок 5", page)  # удаляется
        self.assertIn("https://steamcommunity.com/profiles/1", page)
        page = self.req("/admin/players?stage=client", headers=h)[2].decode()
        self.assertIn("Игрок 2", page)
        self.assertNotIn("Игрок 1<", page)
        page = self.req("/admin/players?status=tester&stage=<x>&sort=';drop", headers=h)[2].decode()
        self.assertIn("Игроки: 0", page)
        # карточка: особый режим помечен, заметки и статус формами с Origin
        folder = pipeline.player_dir(self.srv.cfg, 1001)
        os.makedirs(folder)
        with open(os.path.join(folder, "p1001.json"), "w", encoding="utf-8") as f:
            json.dump({"matches": [{"id": 77, "t": NOW - 100, "hero": 1, "win": True, "gm": 23},
                                   {"id": 78, "t": NOW - 50, "hero": 1, "win": False}]}, f)
        status, _, body = self.req("/admin/players/1001", headers=h)
        page = body.decode()
        self.assertEqual(status, 200)
        self.assertIn("Turbo", page)
        self.assertIn("utm:reddit", page)
        self.assertIn("0.1.13", page)
        self.assertEqual(self.req("/admin/players/424242", headers=h)[0], 404)
        form = {**h, "Content-Type": "application/x-www-form-urlencoded"}
        self.assertEqual(self.req("/admin/players/1001/note", "POST", form, "text=hi")[0], 403)  # без Origin
        form["Origin"] = self.base
        status, r, _ = self.req("/admin/players/1001/note", "POST", form,
                                urllib.parse.urlencode({"text": "<script>Написал</script>"}))
        self.assertEqual((status, r.getheader("Location")), (303, "/admin/players/1001"))
        self.assertEqual(self.req("/admin/players/1001/status", "POST", form, "status=tester")[0], 303)
        self.assertEqual(self.req("/admin/players/1001/status", "POST", form, "status=boss")[0], 400)
        self.assertEqual(self.req("/admin/players/1001/note", "POST", form, "text=+")[0], 400)
        self.assertEqual(self.db.execute("SELECT crm_status FROM users WHERE id=?", (ids["a"],)).fetchone()[0],
                         "tester")
        page = self.req("/admin/players/1001", headers=h)[2].decode()
        self.assertIn("&lt;script&gt;Написал&lt;/script&gt;", page)
        self.assertNotIn("<script>", page)
        self.assertIn("заметка администратора", page)

    def test_admin_summary_still_without_names(self):
        sid = self.admin_sid()
        fixture(self.db)
        status, _, body = self.req("/admin", headers={"Cookie": "sid=" + sid})
        self.assertEqual(status, 200)
        page = body.decode()
        self.assertIn("Воронка за 30 дней", page)
        self.assertIn("/admin/players", page)
        self.assertNotIn("Игрок 1", page)


if __name__ == "__main__":
    unittest.main()
