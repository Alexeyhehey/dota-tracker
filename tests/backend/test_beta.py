"""Сервер беты: миграция 7, места и приглашения, согласие, бюджет OpenDota, пул со сборкой, client/me, каталог
наружу, чистка events, /admin/health. Без сети (кроме 127.0.0.1 и мёртвого прокси)."""
import json
import os
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from types import SimpleNamespace
from unittest.mock import patch

from server import accounts, app, beta, budget, db as dbm, devices, jobs, od_meter, pipeline

try:
    from backend.test_server import STEAM_ID, ServerCase, nonce, openid_params
    from backend.test_accounts import make_catalog, write
except ImportError:  # запуск как tests.backend.test_beta
    from tests.backend.test_server import STEAM_ID, ServerCase, nonce, openid_params
    from tests.backend.test_accounts import make_catalog, write

AID = STEAM_ID - 76561197960265728
DAY = 86400


def v6_db(path):
    db = dbm.connect(path)
    for n, script in enumerate(dbm.MIGRATIONS[:6], 1):
        db.executescript("BEGIN;" + script + "COMMIT;")
        db.execute(f"PRAGMA user_version={n}")
    return db


class TestMigration7(unittest.TestCase):
    def test_from_v6_with_data(self):
        with tempfile.TemporaryDirectory() as d:
            db = v6_db(os.path.join(d, "a.db"))
            try:
                db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, consent_version) "
                           "VALUES (1, 10, 100, 200, NULL)")
                db.execute("INSERT INTO users(steam_id, account_id, created, last_seen, role) "
                           "VALUES (2, 11, 150, 300, 'admin')")
                db.execute("INSERT INTO user_heroes(user_id, hero_id, role, pos, source) VALUES (1, 67, 1, 0, 'manual')")
                db.execute("INSERT INTO events(account_id, t, kind) VALUES (10, 5, 'synced')")
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
                self.assertEqual([tuple(r) for r in db.execute("SELECT account_id, beta, last_seen FROM users "
                                                               "ORDER BY id")], [(10, 100, 200), (11, 150, 300)])
                self.assertEqual(tuple(db.execute("SELECT hero_id, role, source, build FROM user_heroes").fetchone()),
                                 (67, 1, "manual", None))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
                db.execute("INSERT INTO invites(code, created, note) VALUES ('abcdefgh', 1, 'Серёга')")
                # игрок после миграции места сам не получает
                db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (3, 12, 400, 400)")
                self.assertIsNone(db.execute("SELECT beta FROM users WHERE account_id=12").fetchone()[0])
            finally:
                db.close()

    def test_rerun_after_crash_before_version_write(self):
        with tempfile.TemporaryDirectory() as d:
            db = v6_db(os.path.join(d, "a.db"))
            try:
                dbm.migrate(db)
                db.execute("PRAGMA user_version=6")  # процесс умер до записи номера: миграция 7 пойдёт снова
                dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.MIGRATIONS))
            finally:
                db.close()

    def test_failure_inside_migration_rolls_back_with_version(self):
        def broken(db):
            dbm._add_column(db, "users", "beta", "INTEGER")
            raise RuntimeError("сбой посреди миграции")

        with tempfile.TemporaryDirectory() as d:
            db = v6_db(os.path.join(d, "a.db"))
            try:
                with patch.object(dbm, "MIGRATIONS", dbm.MIGRATIONS[:6] + [broken]):
                    with self.assertRaises(RuntimeError):
                        dbm.migrate(db)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
                self.assertNotIn("beta", {r[1] for r in db.execute("PRAGMA table_info(users)")})
                dbm.migrate(db)
                self.assertIn("beta", {r[1] for r in db.execute("PRAGMA table_info(users)")})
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
        return self.db.execute("SELECT * FROM users WHERE account_id=?", (aid,)).fetchone()

    def row(self, aid):
        return self.db.execute("SELECT * FROM users WHERE account_id=?", (aid,)).fetchone()


class TestSeats(DbCase):
    def test_settings_from_checked_in_file(self):
        conf = beta.settings()
        self.assertEqual((conf["seats"], conf["new_per_day"], conf["open"], conf["opendota_day"]), (25, 8, False, 2200))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.json")
            write(path, {"seats": "много", "open": 1, "new_per_day": -3, "opendota_day": 100})
            self.assertEqual(beta.settings(path), dict(beta.DEFAULTS, opendota_day=100))

    def test_closed_mode_gives_seat_only_by_invite_or_admin(self):
        a, b, c = self.user(1), self.user(2), self.user(3)
        self.assertFalse(beta.grant(self.db, a["id"], 500, conf=dict(beta.DEFAULTS, open=False)))
        self.assertIsNone(self.row(1)["beta"])
        self.assertTrue(beta.grant(self.db, c["id"], 500, admin=True))
        code = beta.create_invite(self.db, "  Серёга  ", now=400)
        self.assertRegex(code, r"^[A-Za-z0-9_-]{12}$")
        self.assertTrue(beta.grant(self.db, b["id"], 600, code=code))
        self.assertEqual(self.row(2)["beta"], 600)
        self.assertFalse(beta.grant(self.db, a["id"], 700, code=code))  # погашен другим
        self.assertTrue(beta.grant(self.db, b["id"], 800, code=code))   # свой — можно снова
        self.assertFalse(beta.grant(self.db, a["id"], 700, code="nosuchcode"))
        self.assertEqual(beta.invites(self.db), [{"code": code, "note": "Серёга", "created": 400, "used_at": 600}])

    def test_invite_of_purged_player_does_not_pass_to_reused_id(self):
        """Рецензия w2, находка 6: id без AUTOINCREMENT после purge последнего игрока достаётся новому — код,
        погашенный удалённым, не должен давать место новому человеку с тем же id."""
        old = self.user(1)
        code = beta.create_invite(self.db, "был")
        self.assertTrue(beta.grant(self.db, old["id"], 10, code=code))
        self.db.execute("UPDATE users SET deleted=1 WHERE id=?", (old["id"],))
        self.assertTrue(accounts.purge(self.cfg, self.db, 1, now=10 ** 9))
        new = self.user(2)
        self.assertEqual(new["id"], old["id"])  # тот же номер строки
        self.assertFalse(beta.grant(self.db, new["id"], 20, code=code, conf=dict(beta.DEFAULTS, open=False)))
        self.assertIsNone(self.row(2)["beta"])
        self.assertIsNotNone(beta.invites(self.db)[0]["used_at"])  # код остаётся погашенным

    def test_open_mode_respects_seats_and_new_per_day(self):
        conf = dict(beta.DEFAULTS, open=True, seats=3, new_per_day=2)
        now = 10 * DAY + 50
        users = [self.user(i, created=i) for i in range(1, 6)]
        self.assertTrue(beta.grant(self.db, users[0]["id"], now, conf=conf))
        self.assertTrue(beta.grant(self.db, users[1]["id"], now, conf=conf))
        self.assertFalse(beta.grant(self.db, users[2]["id"], now, conf=conf))  # 2 новых за сутки
        self.assertTrue(beta.grant(self.db, users[2]["id"], now + DAY, conf=conf))
        self.assertFalse(beta.grant(self.db, users[3]["id"], now + 2 * DAY, conf=conf))  # 3 места заняты
        self.db.execute("UPDATE users SET deleted=1 WHERE id=?", (users[0]["id"],))  # удаляется — место свободно
        self.assertTrue(beta.grant(self.db, users[3]["id"], now + 2 * DAY, conf=conf))

    def test_queue_position(self):
        self.user(1, created=10, seat=10)
        self.user(2, created=20)
        self.user(3, created=30)
        self.assertIsNone(beta.queue_position(self.db, self.row(1)))
        self.assertEqual(beta.queue_position(self.db, self.row(3)), 2)
        self.db.execute("UPDATE users SET deleted=1 WHERE account_id=2")
        self.assertEqual(beta.queue_position(self.db, self.row(3)), 1)

    def test_schedule_skips_without_seat_or_consent(self):
        now = 10 ** 9
        self.user(1, seat=1, consent="v")
        self.user(2, seat=1)
        self.user(3, consent="v")
        self.db.execute("UPDATE users SET last_seen=?", (now - 60,))
        self.assertEqual(pipeline.schedule(self.db, now), 1)
        self.assertEqual([r[0] for r in self.db.execute("SELECT key FROM jobs WHERE kind='sync'")], ["1"])

    def test_sync_handler_does_not_touch_opendota_without_consent(self):
        self.user(1, seat=1)
        calls = []
        pipeline.sync(self.cfg, self.db, 1, lambda *a, **k: calls.append(a))
        self.assertEqual(calls, [])


class TestEventsPrune(DbCase):
    def test_old_synced_and_analyzed_go_last_stays(self):
        now = 200 * DAY
        old = now - 91 * DAY
        rows = [(1, old, "synced"), (1, old + 1, "synced"), (1, now - DAY, "synced"), (1, old, "analyzed"),
                (2, old, "synced"), (2, old + 5, "synced"), (2, old, "match_seen"), (2, old, "goal_checked")]
        self.db.executemany("INSERT INTO events(account_id, t, kind) VALUES (?, ?, ?)", rows)
        pipeline.prune_events(self.cfg, self.db, now=now)
        left = sorted(tuple(r) for r in self.db.execute("SELECT account_id, t, kind FROM events"))
        self.assertEqual(left, sorted([(1, now - DAY, "synced"), (1, old, "analyzed"), (2, old + 5, "synced"),
                                       (2, old, "match_seen"), (2, old, "goal_checked")]))


class TestBudget(DbCase):
    def setUp(self):
        super().setUp()
        self.now = 1000 * DAY + 3600
        self.user(1, seat=1, consent="v")  # первый sync
        self.user(2, seat=1, consent="v")
        pipeline.event(self.db, 2, "synced", now=self.now - DAY)  # плановый sync

    def test_counter_per_utc_day(self):
        budget.add(self.db, 5, self.now - 2 * DAY)
        budget.add(self.db, 3, self.now - DAY)
        budget.add(self.db, 7, self.now)
        budget.add(self.db, 2, self.now)
        self.assertEqual(budget.used(self.db, self.now), 9)
        self.assertEqual(budget.used(self.db, self.now + DAY), 0)
        keys = sorted(r[0] for r in self.db.execute("SELECT key FROM kv WHERE key LIKE 'od%'"))
        self.assertEqual(keys, ["od_used:1000", "od_used:999"])  # позавчерашний удалён

    def test_priorities(self):
        conf = dict(beta.DEFAULTS, opendota_day=1000)
        budget.add(self.db, 760, self.now)  # 76 %: плановый sync (75 %) и каталог (50 %) — завтра
        with patch.object(budget.beta, "settings", return_value=conf):
            self.assertEqual(budget.check(self.db, "followup", "1:5:0", self.now), (1000, "followup"))
            self.assertEqual(budget.check(self.db, "sync", "1", self.now), (900, "first_sync"))
            for kind, key, prio in (("sync", "2", "sync"), ("catalog_refresh", "weekly", "catalog_refresh")):
                with self.assertRaises(jobs.Defer) as ctx:
                    budget.check(self.db, kind, key, self.now)
                self.assertEqual(ctx.exception.run_at, 1001 * DAY + budget.OFFSET[prio])
            self.assertEqual(budget.check(self.db, "export", "1", self.now), (1000, None))
            budget.add(self.db, 140, self.now)  # 90 %: и первый sync — завтра, followup ещё идёт
            with self.assertRaises(jobs.Defer):
                budget.check(self.db, "sync", "1", self.now)
            budget.check(self.db, "followup", "1:5:0", self.now)
        order = sorted(budget.OFFSET, key=budget.OFFSET.get)
        self.assertEqual(order, ["followup", "first_sync", "sync", "catalog_refresh"])

    def test_handler_defers_without_attempt_and_status_says_tomorrow(self):
        conf = dict(beta.DEFAULTS, opendota_day=100)
        budget.add(self.db, 80, int(time.time()))
        job_id = jobs.enqueue(self.db, "sync", "2")
        job = jobs.claim(self.db)
        calls = []
        handlers = pipeline.handlers(self.cfg, lambda *a, **k: calls.append(a))
        with patch.object(budget.beta, "settings", return_value=conf):
            try:
                handlers["sync"](job)
            except jobs.Defer as d:
                jobs.defer(self.db, job, d.run_at, d.reason)
        self.assertEqual(calls, [])
        row = self.db.execute("SELECT state, attempts, run_at, error FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual((row["state"], row["attempts"], row["error"]), ("queued", 0, "budget"))
        self.assertGreater(row["run_at"], time.time())
        st = app.status(self.db, 2)
        self.assertEqual((st["error_code"], st["retry"], st["queued"]), ("budget", False, True))

    def test_worker_requeues_deferred(self):
        import threading
        jobs.enqueue(self.db, "sync", "2")
        stop, seen = threading.Event(), []

        def handler(job):
            seen.append(job["id"])
            stop.set()
            raise jobs.Defer(time.time() + 3600, "budget")

        t = threading.Thread(target=jobs.worker, args=(self.cfg.db, {"sync": handler}, stop))
        t.start()
        t.join(10)
        row = self.db.execute("SELECT state, attempts, error FROM jobs").fetchone()
        self.assertEqual(tuple(row), ("queued", 0, "budget"))

    def test_deferred_collect_keeps_match_seen(self):
        """Рецензия w2, находка 3: бюджет кончился посреди collect — скачанное уже в снимке; match_seen пишется
        сразу, иначе назавтра эти матчи были бы «старыми»."""
        folder = pipeline.player_dir(self.cfg, 2)
        write(os.path.join(folder, "p2.json"), {"matches": [{"id": 1, "t": 10}]})

        def fake(cfg, account_id, script, args=(), timeout=0, keys=False):
            write(os.path.join(folder, "p2.json"), {"matches": [{"id": 1, "t": 10}, {"id": 2, "t": 20, "dur": 5}]})
            raise jobs.Defer(self.now + DAY, budget.REASON)
        with self.assertRaises(jobs.Defer):
            pipeline.sync(self.cfg, self.db, 2, fake)
        seen = [tuple(r) for r in self.db.execute("SELECT match_id, payload FROM events WHERE kind='match_seen'")]
        self.assertEqual(seen, [(2, '{"ended": 25}')])
        synced = self.db.execute("SELECT COUNT(*) FROM events WHERE account_id=2 AND kind='synced'").fetchone()[0]
        self.assertEqual(synced, 1)  # только прежний: сбор не закончен
        pipeline.sync(self.cfg, self.db, 2, lambda *a, **k: None)  # назавтра — без повторной отметки
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE kind='match_seen'").fetchone()[0], 1)

    def test_first_sync_limits_fetch(self):
        make_catalog(self.cfg.data)
        seen = []

        def fake(cfg, account_id, script, args=(), timeout=0, keys=False):
            if script == "collect.py":
                with open(os.path.join(pipeline.player_dir(cfg, account_id), "config.json"), encoding="utf-8") as f:
                    seen.append(json.load(f).get("max_fetch"))
        pipeline.sync(self.cfg, self.db, 1, fake)
        pipeline.sync(self.cfg, self.db, 1, fake)
        self.assertEqual(seen, [pipeline.FIRST_FETCH, None])


class TestMeter(DbCase):
    def test_install_counts_only_opendota_and_stops_at_allow(self):
        with tempfile.TemporaryDirectory() as d:
            count = os.path.join(d, "n")
            calls = []
            with patch.object(urllib.request, "urlopen", lambda req, *a, **k: calls.append(req) or "ok"):
                od_meter.install(count, allow=2)
                self.assertEqual(urllib.request.urlopen("https://api.opendota.com/api/a"), "ok")
                urllib.request.urlopen(urllib.request.Request("https://api.opendota.com/api/b"))
                urllib.request.urlopen("https://steamcommunity.com/x")  # не OpenDota — не считается
                with self.assertRaises(RuntimeError) as ctx:
                    urllib.request.urlopen("https://api.opendota.com/api/c")
                self.assertEqual(type(ctx.exception).__name__, "OpenDotaLimit")
            self.assertEqual(os.path.getsize(count), 2)
            self.assertEqual(len(calls), 3)

    def script(self, body):
        path = os.path.join(self.cfg.data, "s.py")
        write(path, {})
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        return path

    def test_spawn_moves_count_to_budget(self):
        """Настоящий процесс: попытка запроса к OpenDota (через мёртвый прокси) считается в бюджет суток."""
        path = self.script("import urllib.request\ntry:\n    urllib.request.urlopen('https://api.opendota.com/api/x',"
                           " timeout=5)\nexcept Exception as e:\n    print(type(e).__name__)\n")
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if os.environ.get(k)}
        env.update(HTTPS_PROXY="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9")
        out = pipeline.spawn(self.cfg, path, [], env, 60)
        self.assertIn("Error", out)
        self.assertEqual(budget.used(self.db), 1)
        self.assertEqual([f for f in os.listdir(os.path.join(self.cfg.data, "_cache")) if f.startswith("od-count")], [])

    def test_unrelated_failure_with_zero_allow_is_not_budget(self):
        """Рецензия w2, находка 5: порог исчерпан, но скрипт упал не на OpenDota — это сбой (попытка очереди),
        а не «обновим завтра»."""
        path = self.script("raise ValueError('битый конфиг')\n")
        budget.add(self.db, 10)
        with budget.scope(10, "sync"):
            with self.assertRaises(RuntimeError) as ctx:
                pipeline.spawn(self.cfg, path, [], {k: os.environ[k] for k in ("PATH", "SYSTEMROOT")
                                                    if os.environ.get(k)}, 60)
        self.assertNotIsInstance(ctx.exception, jobs.Defer)
        self.assertIn("ValueError", str(ctx.exception))

    def test_counts_survive_failed_unlink_and_restart(self):
        cache = os.path.join(self.cfg.data, "_cache")
        os.makedirs(cache, exist_ok=True)
        path = os.path.join(cache, "od-count-1-aa")
        with open(path, "wb") as f:
            f.write(b"....")
        with patch.object(pipeline.os, "unlink", side_effect=OSError("занят")):
            self.assertEqual(pipeline.take_count(path), 0)  # не удалился — не считаем сейчас, досчитает старт
        open(path + ".limit", "w").close()
        with open(os.path.join(cache, "od-count-2-bb"), "wb") as f:
            f.write(b"..")
        self.assertEqual(pipeline.orphan_counts(self.cfg, self.db), 6)
        self.assertEqual(budget.used(self.db), 6)
        self.assertEqual([n for n in os.listdir(cache) if n.startswith("od-count")], [])

    def test_spawn_over_budget_defers(self):
        path = self.script("import sys, urllib.request\nsys.path.insert(0, %r)\nimport od\n"
                           "try:\n    urllib.request.urlopen('https://api.opendota.com/api/x')\n"
                           "except od.OpenDotaLimit as e:\n    sys.exit(str(e))\n"
                           % os.path.join(pipeline.ROOT, "tracker"))
        budget.add(self.db, 10)
        with budget.scope(10, "sync"):
            with self.assertRaises(jobs.Defer) as ctx:
                pipeline.spawn(self.cfg, path, [], {k: os.environ[k] for k in ("PATH", "SYSTEMROOT")
                                                    if os.environ.get(k)}, 60)
        self.assertEqual(ctx.exception.reason, "budget")
        self.assertEqual(budget.used(self.db), 10)


    PAUSED = ("import sys\nsys.path.insert(0, %r)\nimport od\ntry:\n    od._start_cooldown({})\n"
              "except od.OpenDotaLimit as e:\n    sys.exit('каталог не собран до конца: %%s' %% e)\n"
              % os.path.join(pipeline.ROOT, "tracker"))

    def env(self):
        return dict({k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if os.environ.get(k)},
                    PYTHONIOENCODING="utf-8")

    def test_opendota_pause_defers_catalog_until_it_ends_without_attempt(self):
        """429 посреди сборки каталога: задача ждёт конца паузы OpenDota, а не тратит попытку очереди (раньше пять
        «попыток» за час переводили catalog_refresh в failed, и каталог на сервере оставался старым)."""
        import threading
        path = self.script(self.PAUSED)
        stop = threading.Event()
        caught = []

        def run_catalog(cfg):
            stop.set()  # рабочий поток выйдет после этой задачи
            try:
                return pipeline.spawn(cfg, path, [], self.env(), 60)
            except jobs.Defer as d:
                caught.append(d)
                raise
        job_id = jobs.enqueue(self.db, "catalog_refresh", "weekly")
        jobs.worker(self.cfg.db, pipeline.handlers(self.cfg, run_catalog=run_catalog), stop)
        until = pipeline.od_pause(os.path.join(self.cfg.data, "_cache"))
        self.assertIsNotNone(until)  # настоящий tracker/od записал паузу туда, где её ищет сервер
        self.assertEqual(len(caught), 1)
        self.assertIn("пауза OpenDota", caught[0].reason)
        row = self.db.execute("SELECT state, attempts, run_at, error FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual((row["state"], row["attempts"]), ("queued", 0))
        self.assertEqual(row["run_at"], until + pipeline.PAUSE_MARGIN)
        self.assertIn("пауза OpenDota", row["error"])

    def test_unrelated_failure_during_pause_is_a_failure(self):
        cache = os.path.join(self.cfg.data, "_cache")
        os.makedirs(cache, exist_ok=True)
        with open(os.path.join(cache, pipeline.OD_COOLDOWN), "w", encoding="utf-8") as f:
            json.dump({"until": time.time() + 900, "strikes": 1}, f)
        path = self.script("raise ValueError('битый конфиг')\n")
        with self.assertRaises(RuntimeError) as ctx:
            pipeline.spawn(self.cfg, path, [], self.env(), 60)
        self.assertNotIsInstance(ctx.exception, jobs.Defer)

    def test_failure_after_pause_ended_is_a_failure(self):
        """Пауза уже кончилась: падение с текстом про OpenDota — обычная попытка очереди, а не новая отсрочка."""
        cache = os.path.join(self.cfg.data, "_cache")
        os.makedirs(cache, exist_ok=True)
        with open(os.path.join(cache, pipeline.OD_COOLDOWN), "w", encoding="utf-8") as f:
            json.dump({"until": time.time() - 5, "strikes": 1}, f)
        path = self.script("import sys\nsys.exit('OpenDota: лимит запросов исчерпан')\n")
        with self.assertRaises(RuntimeError) as ctx:
            pipeline.spawn(self.cfg, path, [], self.env(), 60)
        self.assertNotIsInstance(ctx.exception, jobs.Defer)

    def test_od_pause_reads_only_running_pause(self):
        with tempfile.TemporaryDirectory() as cache:
            self.assertIsNone(pipeline.od_pause(cache))
            path = os.path.join(cache, pipeline.OD_COOLDOWN)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"until": 1000.5}, f)
            self.assertIsNone(pipeline.od_pause(cache, now=1001))
            self.assertEqual(pipeline.od_pause(cache, now=999), 1000)
            with open(path, "w", encoding="utf-8") as f:
                f.write("{битый")
            self.assertIsNone(pipeline.od_pause(cache, now=0))


class TestBetaApi(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")

    def enter(self, tail="a", cookie=""):
        status, r, _ = self.req("/auth/steam/callback?" + urllib.parse.urlencode(
            {**openid_params(self.base, **{"openid.response_nonce": nonce(tail=tail)}), "state": "s1"}),
            headers={"Cookie": "login_state=s1" + cookie})
        self.assertEqual(status, 302)
        return [v for k, v in r.getheaders() if k == "Set-Cookie" and v.startswith("sid=")][0].split(";")[0][4:]

    def h(self, sid):
        return {"Cookie": "sid=" + sid, "Origin": self.base, "Content-Type": "application/json"}

    def me(self, sid):
        return json.loads(self.req("/api/me", headers=self.h(sid))[2])["user"]

    def syncs(self):
        return self.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='sync' AND state='queued'").fetchone()[0]

    def test_admin_without_consent_gets_no_sync_until_consent(self):
        sid = self.enter()
        self.assertEqual(self.syncs(), 0)
        me = self.me(sid)
        self.assertEqual((me["consent"], me["consent_current"], me["beta"]),
                         (None, beta.CONSENT_VERSION, {"seat": True, "queue": None}))
        self.assertEqual(self.req("/api/sync", "POST", self.h(sid), "{}")[0], 403)
        self.assertEqual(self.req("/api/me/consent", "POST", self.h(sid), '{"version": "2020-01-01"}')[0], 400)
        self.assertEqual(self.req("/api/me/consent", "POST", {**self.h(sid), "Origin": "http://evil"},
                                  json.dumps({"version": beta.CONSENT_VERSION}))[0], 403)
        status, _, body = self.req("/api/me/consent", "POST", self.h(sid), json.dumps({"version": beta.CONSENT_VERSION}))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["user"]["consent"], beta.CONSENT_VERSION)
        self.assertEqual(self.syncs(), 1)

    def test_player_without_seat_waits_and_owner_gets_site(self):
        self.srv.cfg.admins = set()
        sid = self.enter()
        self.req("/api/me/consent", "POST", self.h(sid), json.dumps({"version": beta.CONSENT_VERSION}))
        self.assertEqual(self.syncs(), 0)
        self.assertEqual(self.me(sid)["beta"], {"seat": False, "queue": 1})
        self.assertEqual(self.req("/api/sync", "POST", self.h(sid), "{}")[2], b"no seat\n")
        status, _, body = self.req("/u/%d/" % AID, headers=self.h(sid))
        self.assertEqual(status, 200)
        self.assertIn(b'src="/app.js?v=', body)  # сайт: лист ожидания рисует app.js по /api/me
        # чужой видит прежнюю страницу без снимка, а не сайт владельца
        self.assertNotIn(b"app.js", self.req("/u/%d/" % AID)[2])
        # конец матча от клиента без места — успех без задачи
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', 1)",
                        (devices._hash("tok"), uid))
        status, _, body = self.req("/api/v1/client/match_end", "POST", {"Authorization": "Bearer tok",
                                   "Content-Type": "application/json"}, '{"match_id": 77}')
        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "queued": False, "reason": "seat"}))
        me = json.loads(self.req("/api/v1/client/me", "POST", {"Authorization": "Bearer tok",
                                                               "Content-Type": "application/json"}, "{}")[2])
        self.assertEqual((me["consent_needed"], me["seat"], me["queue"]), (False, False, 1))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE kind='followup'").fetchone()[0], 0)

    def test_client_learns_consent_is_needed(self):
        """Игрок только с клиентом: после выкладки сбор встаёт до согласия — клиент должен узнать причину."""
        sid = self.enter()
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', 1)",
                        (devices._hash("tok"), uid))
        auth = {"Authorization": "Bearer tok", "Content-Type": "application/json"}
        me = json.loads(self.req("/api/v1/client/me", "POST", auth, "{}")[2])
        self.assertEqual((me["consent_needed"], me["seat"], me["queue"]), (True, True, None))
        got = json.loads(self.req("/api/v1/client/match_end", "POST", auth, '{"match_id": 77}')[2])
        self.assertEqual(got, {"ok": True, "queued": False, "reason": "consent"})
        self.req("/api/me/consent", "POST", self.h(sid), json.dumps({"version": beta.CONSENT_VERSION}))
        self.assertFalse(json.loads(self.req("/api/v1/client/me", "POST", auth, "{}")[2])["consent_needed"])
        self.assertEqual(json.loads(self.req("/api/v1/client/match_end", "POST", auth, '{"match_id": 77}')[2]),
                         {"ok": True})

    def test_join_link_before_login_gives_seat(self):
        self.srv.cfg.admins = set()
        code = beta.create_invite(self.db, "друг")
        status, r, body = self.req("/join/" + code)
        self.assertEqual(status, 200)
        self.assertIn(b'src="/app.js?v=', body)  # каркас сайта: «Тебя пригласили»
        cookie = [v for k, v in r.getheaders() if k == "Set-Cookie" and v.startswith("join=")][0]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Max-Age=%d" % app.JOIN_TTL, cookie)
        sid = self.enter(cookie="; join=" + code)
        self.assertEqual(self.me(sid)["beta"], {"seat": True, "queue": None})
        self.assertEqual(self.req("/join/short")[0], 404)  # не код — «приглашение не найдено» (test_join_bad_code_explains)

    def test_join_bad_code_explains(self):
        """Неизвестный или погашенный другим код: 404 с понятным текстом и ссылкой на главную, cookie join не ставится.
        Свой погашенный код — снова обычная страница."""
        self.srv.cfg.admins = set()
        for lang, words in (("ru", "Приглашение не найдено или уже использовано"),
                            ("en", "This invitation wasn't found or has already been used")):
            # неизвестный код и адреса, не похожие на код (короткий, лишние знаки, пустой): тот же ответ
            for path in ("/join/nosuchcode1", "/join/short", "/join/bad%20code!", "/join/", "/join/a/b"):
                status, r, body = self.req(path, headers={"Accept-Language": lang})
                page = body.decode()
                self.assertEqual(status, 404, path)
                self.assertIn(words, page, path)
                self.assertIn('<a href="/">', page)
                self.assertNotIn("app.js", page)
                self.assertFalse([v for k, v in r.getheaders() if k == "Set-Cookie"], path)
        code = beta.create_invite(self.db, None)
        sid = self.enter(cookie="; join=" + code)  # код погашен этим игроком
        self.assertEqual(self.req("/join/" + code, headers=self.h(sid))[0], 200)
        self.assertEqual(self.req("/join/" + code)[0], 404)  # гостю (другому человеку) — уже использован
        self.assertEqual(self.req("/join/nosuchcode1", headers=self.h(sid))[0], 404)

    def test_join_link_when_logged_in(self):
        self.srv.cfg.admins = set()
        sid = self.enter()
        self.req("/api/me/consent", "POST", self.h(sid), json.dumps({"version": beta.CONSENT_VERSION}))
        code = beta.create_invite(self.db, None)
        status, r, _ = self.req("/join/" + code, headers=self.h(sid))
        self.assertEqual(status, 200)
        self.assertFalse([v for k, v in r.getheaders() if k == "Set-Cookie"])
        self.assertTrue(self.me(sid)["beta"]["seat"])
        self.assertEqual(self.syncs(), 1)  # место и согласие есть — первый сбор

    def test_admin_creates_invite(self):
        sid = self.enter()
        form = {**self.h(sid), "Content-Type": "application/x-www-form-urlencoded"}
        status, r, _ = self.req("/admin/invites", "POST", form, "note=%D0%A1%D0%B5%D1%80%D1%91%D0%B3%D0%B0")
        self.assertEqual((status, r.getheader("Location")), (303, "/admin"))
        code, note = self.db.execute("SELECT code, note FROM invites").fetchone()
        self.assertEqual(note, "Серёга")
        page = self.req("/admin", headers=self.h(sid))[2].decode()
        self.assertIn(self.base + "/join/" + code, page)
        self.assertIn("Занято 1 из 25", page)
        self.assertEqual(self.req("/admin/invites", "POST", {**form, "Origin": "http://evil"}, "note=x")[0], 403)
        self.db.execute("UPDATE users SET role='player'")
        self.assertEqual(self.req("/admin/invites", "POST", form, "note=x")[0], 404)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM invites").fetchone()[0], 1)
        self.assertEqual(self.req("/admin/invites", "HEAD")[0], 405)

    def test_terms_and_privacy_are_site_pages(self):
        for path in ("/terms", "/privacy"):
            status, r, body = self.req(path)
            self.assertEqual((status, r.getheader("Cache-Control")), (200, "no-cache"))
            self.assertIn(b'src="/app.js?v=', body)
        self.assertIn('href="/terms"', self.req("/", headers={"Accept-Language": "en"})[2].decode())

    def test_owner_without_snapshot_gets_site_even_with_consent(self):
        sid = self.enter()
        self.req("/api/me/consent", "POST", self.h(sid), json.dumps({"version": beta.CONSENT_VERSION}))
        body = self.req("/u/%d/" % AID, headers=self.h(sid))[2]
        self.assertIn(b'src="/app.js?v=', body)
        # метка «снимка нет»: app.js не просит index/const/p<id>.json (шесть 404 у каждого новичка); со снимком
        # её нет — test_pipeline сверяет страницу с index.html байт в байт
        self.assertIn(b'<main id="app" data-snapshot="none"', body)
        self.assertEqual(self.req("/u/%d/data/p%d.json" % (AID, AID), headers=self.h(sid))[0], 404)

    def test_gsi_ok_after_first_overlay_match(self):
        sid = self.enter()
        self.assertIsNone(self.me(sid)["gsi_ok"])
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', 1)",
                        (devices._hash("tok"), uid))
        auth = {"Authorization": "Bearer tok", "Content-Type": "application/json"}
        for mid in (5, 6):
            self.assertEqual(self.req("/api/v1/client/usage", "POST", auth,
                                      json.dumps({"kind": "overlay_match", "match_id": mid}))[0], 200)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE kind='gsi_ok'").fetchone()[0], 1)
        self.assertTrue(abs(self.me(sid)["gsi_ok"] - time.time()) < 60)
        # до этой версии было только сырое overlay_match: время — по его дню
        self.db.execute("DELETE FROM events WHERE kind='gsi_ok'")
        self.db.execute("UPDATE usage SET day=100")
        self.assertEqual(self.me(sid)["gsi_ok"], 100 * DAY)

    def test_gsi_ok_after_game_link_without_match(self):
        """Лобби с ботами и драфт матча не заканчивают: отметку ставит первое «данные игры пришли»."""
        sid = self.enter()
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', 1)",
                        (devices._hash("tok"), uid))
        auth = {"Authorization": "Bearer tok", "Content-Type": "application/json"}
        for _ in range(2):  # каждый запуск клиента шлёт заново — отметка одна
            self.assertEqual(self.req("/api/v1/client/usage", "POST", auth,
                                      json.dumps({"kind": "game_link", "version": "0.1.13"}))[0], 200)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE kind='gsi_ok'").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM usage WHERE kind='game_link'").fetchone()[0], 0)
        self.assertTrue(abs(self.me(sid)["gsi_ok"] - time.time()) < 60)

    def test_health(self):
        self.assertEqual(self.req("/admin/health")[0], 404)  # секрета нет в окружении
        self.srv.cfg.health_token = "s3cret"
        self.assertEqual(self.req("/admin/health", headers={"Authorization": "Bearer wrong"})[0], 404)
        self.assertEqual(self.req("/admin/health")[0], 404)
        now = int(time.time())
        self.db.executemany("INSERT INTO jobs(kind, key, state, run_at, created, finished) VALUES (?, ?, ?, ?, 0, ?)",
                            [("sync", "1", "failed", 0, now - 60), ("sync", "2", "failed", 0, now - 2 * DAY),
                             ("sync", "3", "queued", now - 300, None), ("sync", "4", "queued", now + DAY, None)])
        budget.add(self.db, 42)
        status, _, body = self.req("/admin/health", headers={"Authorization": "Bearer s3cret"})
        got = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual((got["failed_24h"], got["queued"], got["budget_used"], got["budget_day"]), (1, 2, 42, 2200))
        self.assertTrue(300 <= got["oldest_queued_age"] < 400)


class TestBuildsAndCatalog(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")
        self.sid = self.login()
        self.h = {"Cookie": "sid=" + self.sid, "Origin": self.base, "Content-Type": "application/json"}
        self.uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        make_catalog(self.srv.cfg.data, heroes=(1, 114, 67))
        write(os.path.join(self.srv.cfg.data, "_catalog", "v2", "heroes", "114.json"),
              {"patches": ["7.40", "7.39e"], "roles": {"1": {"core": "echo_sabre", "builds": [
                  {"core": "echo_sabre", "default": True}, {"core": "radiance"}]}}})

    def put(self, heroes):
        return self.req("/api/me/heroes", "PUT", self.h, json.dumps({"heroes": heroes}))

    def items(self):
        write(os.path.join(self.srv.cfg.data, "_cache", "constants%2Fitems.json"),
              {"radiance": {"id": 1, "cost": 4700}, "black_king_bar": {"id": 2, "cost": 4050},
               "magic_wand": {"id": 3, "cost": 450}})

    def test_pool_build_saved_checked_and_sent_to_config(self):
        self.items()
        self.assertEqual(self.put([{"hero_id": 114, "pos": 1, "build": "magic_wand"}])[2], b"bad build\n")
        for bad in ("nope", 5, "RADIANCE", "../x", ""):
            self.assertEqual(self.put([{"hero_id": 114, "build": bad}])[0], 400, bad)
        status, _, body = self.put([{"hero_id": 114, "pos": 1, "build": "radiance"}, {"hero_id": 67, "pos": 2}])
        self.assertEqual(status, 200)
        heroes = json.loads(body)["user"]["pool"]
        self.assertEqual([(h["hero_id"], h["build"]) for h in heroes], [(114, "radiance"), (67, None)])
        user = self.db.execute("SELECT * FROM users").fetchone()
        with open(pipeline.write_config(self.srv.cfg, user, accounts.manual_pool(self.db, self.uid)),
                  encoding="utf-8") as f:
            conf = json.load(f)
        self.assertEqual([(p["hero_id"], p["build"]) for p in conf["pool"]], [(114, "radiance"), (67, None)])

    def test_build_without_item_table_only_catalog_cores(self):
        self.assertEqual(self.put([{"hero_id": 114, "build": "radiance"}])[0], 200)
        self.assertEqual(self.put([{"hero_id": 114, "build": "black_king_bar"}])[0], 400)

    def test_build_auto_from_snapshot(self):
        self.put([{"hero_id": 114, "pos": 1}, {"hero_id": 67}])
        write(os.path.join(pipeline.player_dir(self.srv.cfg, AID), "p%d.json" % AID), {"matches": [], "heroes": {
            "114": {"build": {"core": "radiance", "source": "auto", "n": 6, "catalog": True, "timing": 16.6}},
            "67": {"build": {"core": "radiance", "source": "manual"}}}})
        me = json.loads(self.req("/api/me", headers=self.h)[2])["user"]
        self.assertEqual([(h["build"], h["build_auto"]) for h in me["pool"]], [(None, "radiance"), (None, None)])
        self.assertNotIn("heroes", me)

    def test_client_me(self):
        self.put([{"hero_id": 114, "pos": 1}, {"hero_id": 67, "pos": 2}, {"hero_id": 1}])
        flag = {"id": "R-CORE", "sev": "bad", "text": "Radiance на 21-й", "text_en": "Radiance at min 21",
                "ev": {"item": "radiance", "pro_median": 16.6}}
        matches = [
            {"id": 100, "t": 1000, "hero": 114, "parsed": True, "buys": {"radiance": 21.0}, "flags": [flag]},
            {"id": 90, "t": 900, "hero": 114, "parsed": True, "buys": {"radiance": 15.0}, "flags": []},
            {"id": 80, "t": 800, "hero": 67, "parsed": True, "flags": []},
        ]
        write(os.path.join(pipeline.player_dir(self.srv.cfg, AID), "p%d.json" % AID), {
            "catalog_version": "v2", "matches": matches, "heroes": {
                "114": {"build": {"core": "radiance", "source": "auto", "n": 6, "catalog": True, "timing": 16.6}}}})
        self.db.execute("INSERT INTO devices(token_hash, user_id, name, created) VALUES (?, ?, 'ПК', 1)",
                        (devices._hash("tok"), self.uid))
        auth = {"Authorization": "Bearer tok", "Content-Type": "application/json"}
        got = json.loads(self.req("/api/v1/client/me", "POST", auth, "{}")[2])
        self.assertEqual(got["catalog_version"], "v2")
        self.assertEqual([h["hero_id"] for h in got["heroes"]], [114, 67, 1])
        mk = got["heroes"][0]
        self.assertEqual((mk["pos"], mk["build"]), (1, {"core": "radiance", "timing": 16.6, "catalog": True}))
        self.assertEqual(mk["goal"], {"rule_id": "R-CORE", "kind": "item", "item": "radiance", "target": 16.6,
                                      "text": "Radiance на 21-й", "match_id": 100})
        self.assertEqual((got["heroes"][1]["build"], got["heroes"][1]["goal"]), (None, None))
        self.db.execute("UPDATE users SET lang='en'")
        got = json.loads(self.req("/api/v1/client/me", "POST", auth, "{}")[2])
        self.assertEqual(got["heroes"][0]["goal"]["text"], "Radiance at min 21")
        self.assertEqual(self.req("/api/v1/client/me", "POST", {"Content-Type": "application/json"}, "{}")[0], 401)

    def test_catalog_files_public_and_immutable(self):
        status, r, body = self.req("/catalog/v2/index.json")
        self.assertEqual(status, 200)
        self.assertEqual(r.getheader("Cache-Control"), "public, max-age=31536000, immutable")
        self.assertIn("114", json.loads(body)["heroes"])
        self.assertEqual(json.loads(self.req("/catalog/v2/heroes/114.json")[2])["patches"], ["7.40", "7.39e"])
        for bad in ("/catalog/v3/index.json", "/catalog/v2/heroes/5.json", "/catalog/v2/../current.json",
                    "/catalog/v2.tmp/index.json", "/catalog/current.json", "/catalog/v2/heroes/%2e%2e%2findex.json"):
            self.assertEqual(self.req(bad)[0], 404, bad)
        self.assertEqual(self.req("/catalog/v2/index.json", "HEAD")[0], 200)

    def test_api_catalog_patches_from_pack(self):
        cat = json.loads(self.req("/api/catalog")[2])
        self.assertEqual(cat["heroes"]["114"]["patches"], ["7.40", "7.39e"])
        self.assertNotIn("patches", cat["heroes"]["67"])  # пакета нет (каталог v1) — поля нет


if __name__ == "__main__":
    unittest.main()
