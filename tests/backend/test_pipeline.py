"""Тесты server/pipeline.py и маршрутов игрока. Скрипты tracker/ не запускаются: run подменён."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from server import app, beta, db as dbm, jobs, pipeline

try:
    from backend.test_server import STEAM_ID, ServerCase, openid_params
except ImportError:  # запуск как tests.test_pipeline
    from tests.backend.test_server import STEAM_ID, ServerCase, openid_params

AID = STEAM_ID - 76561197960265728
ROOT = pipeline.ROOT


def snapshot(cfg, account_id, ids, parsed=True):
    """Пишет снимок игрока так, как это сделал бы collect.py."""
    folder = pipeline.player_dir(cfg, account_id)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "p%d.json" % account_id), "w", encoding="utf-8") as f:
        json.dump({"matches": [{"id": i, "t": 1000 * i, "dur": 600, "parsed": parsed} for i in ids]}, f)


class PipelineCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = SimpleNamespace(db=os.path.join(self.tmp.name, "t.db"), data=os.path.join(self.tmp.name, "data"))
        self.db = dbm.connect(self.cfg.db)
        self.addCleanup(self.db.close)
        dbm.migrate(self.db)
        self.db.execute("INSERT INTO users(steam_id, account_id, created, last_seen) VALUES (?, ?, 500, 500)",
                        (STEAM_ID, AID))
        self.db.execute("UPDATE users SET beta=created, consent_version=?", (beta.CONSENT_VERSION,))  # игрок беты с согласием
        self.calls, self.ids = [], [1, 2]

    def run_fake(self, cfg, account_id, script, args=(), timeout=0, keys=False):
        self.calls.append((script, list(args), keys))
        if script == "collect.py":
            snapshot(cfg, account_id, self.ids)

    def events(self, kind):
        return [(r["match_id"], json.loads(r["payload"])) for r in
                self.db.execute("SELECT * FROM events WHERE kind=? ORDER BY id", (kind,))]

    def queued(self, kind):
        return [(r["key"], r["run_at"] - r["created"]) for r in
                self.db.execute("SELECT * FROM jobs WHERE kind=? AND state='queued' ORDER BY id", (kind,))]


class TestPaths(unittest.TestCase):
    def paths(self, env):
        code = ("import sys; sys.path.insert(0, 'tracker'); import collect, draft, ai; "
                "print(collect.DATA); print(ai.DATA); print(draft.OUTPUT); print(draft.CONFIG)")
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("DOTA_")}, **env}
        return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True,
                              check=True).stdout.split()

    def test_default_and_overridden(self):
        data = os.path.join(ROOT, "docs", "data")
        self.assertEqual(self.paths({}), [data, data, os.path.join(data, "draft.json"),
                                          os.path.join(ROOT, "config.json")])
        self.assertEqual(self.paths({"DOTA_DATA": "X", "DOTA_CONFIG": "Y"}), ["X", "X", os.path.join("X", "draft.json"), "Y"])

    def test_collect_and_ai_read_config_from_env(self):
        for script in ("collect.py", "ai.py"):
            with open(os.path.join(ROOT, "tracker", script), encoding="utf-8") as f:
                self.assertIn('load(os.environ.get("DOTA_CONFIG") or os.path.join(ROOT, "config.json"), None)', f.read())


class TestMmrWithoutAnchor(unittest.TestCase):
    def test_new_player_without_anchor(self):
        sys.path.insert(0, os.path.join(ROOT, "tracker"))
        import collect
        won = {"t": 600, "ranked": True, "win": True}
        block = collect.mmr_block({"anchor_time": 500}, [won, {**won, "t": 100}], {"rank_tier": 44})
        floor, ceil = collect.rt_range(44)
        self.assertEqual((block["anchor"], block["est"], block["target"], block["w"]), (floor, floor + 25, ceil + 1, 1))
        self.assertEqual(collect.mmr_block({"anchor_time": 500}, [], {})["anchor"], 0)  # медали нет
        mine = {"anchor_time": 500, "mmr_anchor": 3000, "mmr_per_game": 30, "mmr_target": 4000}
        self.assertEqual(collect.mmr_block(mine, [won], {})["est_raw"], 3030)


class TestConfigAndRun(PipelineCase):
    def test_write_config(self):
        user = self.db.execute("SELECT * FROM users").fetchone()
        with open(pipeline.write_config(self.cfg, user), encoding="utf-8") as f:
            conf = json.load(f)
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            base = json.load(f)
        self.assertEqual(conf["players"], [{"account_id": AID, "name": "Игрок", "anchor_time": 500}])
        self.assertEqual(conf["heroes"], base["heroes"])
        self.assertEqual(conf["lang"], "ru")
        self.db.execute("UPDATE users SET lang='en'")
        with open(pipeline.write_config(self.cfg, self.db.execute("SELECT * FROM users").fetchone()), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["lang"], "en")
        self.db.execute("UPDATE users SET lang='ru'")
        self.db.execute("UPDATE users SET name='Вася', config_json=?",
                        (json.dumps({"mmr_anchor": 3000, "anchor_time": 9, "secret": 1}),))
        user = self.db.execute("SELECT * FROM users").fetchone()
        with open(pipeline.write_config(self.cfg, user), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["players"],
                             [{"account_id": AID, "name": "Вася", "anchor_time": 9, "mmr_anchor": 3000}])

    def child_env(self, keys):
        code = "import os, json; print(json.dumps(dict(os.environ)))"
        secret = {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m", "GH_TOKEN": "t", "GITHUB_TOKEN": "t2", "DT_SECRET": "s"}
        real = pipeline.subprocess.run  # настоящий дочерний процесс, но вместо скрипта — печать окружения
        with patch.dict(os.environ, secret), patch.object(
                pipeline.subprocess, "run", side_effect=lambda cmd, **kw: real([cmd[0], "-c", code], **kw)):
            return json.loads(pipeline.run(self.cfg, AID, "collect.py", keys=keys))

    def test_run_environment(self):
        env = self.child_env(keys=False)
        folder = pipeline.player_dir(self.cfg, AID)
        self.assertEqual((env["DOTA_DATA"], env["DOTA_CONFIG"]), (folder, os.path.join(folder, "config.json")))
        self.assertEqual(env["DOTA_OD_CACHE"], os.path.join(self.cfg.data, "_cache"))
        for name in ("GROQ_API_KEY", "GEMINI_API_KEY", "GH_TOKEN", "GITHUB_TOKEN", "DT_SECRET"):
            self.assertNotIn(name, env)
        env = self.child_env(keys=True)
        self.assertEqual((env["GROQ_API_KEY"], env["GEMINI_API_KEY"]), ("g", "m"))
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("DT_SECRET", env)

    def test_run_failure_raises_with_output_tail(self):
        real = pipeline.subprocess.run
        code = "import sys; print('x' * 2000 + ' OpenDota не отвечает', file=sys.stderr); sys.exit(3)"
        with patch.object(pipeline.subprocess, "run", side_effect=lambda cmd, **kw: real([cmd[0], "-c", code], **kw)):
            with self.assertRaises(RuntimeError) as e:
                pipeline.run(self.cfg, AID, "collect.py")
        self.assertIn("OpenDota не отвечает", str(e.exception))
        self.assertLess(len(str(e.exception)), 450)


class TestHandlers(PipelineCase):
    def test_first_sync_marks_no_new_matches(self):
        pipeline.sync(self.cfg, self.db, AID, self.run_fake)
        self.assertEqual(self.calls, [("collect.py", [], False), ("draft.py", ["build"], False)])
        self.assertTrue(os.path.isfile(os.path.join(pipeline.player_dir(self.cfg, AID), "config.json")))
        self.assertEqual((self.events("match_seen"), len(self.events("synced"))), ([], 1))
        self.assertEqual(self.queued("analyze"), [(str(AID), 0)])

    def test_next_sync_marks_only_new_matches(self):
        pipeline.sync(self.cfg, self.db, AID, self.run_fake)
        self.ids = [1, 2, 3]
        pipeline.sync(self.cfg, self.db, AID, self.run_fake)
        self.assertEqual(self.events("match_seen"), [(3, {"ended": 3600})])
        self.assertEqual(len(self.events("synced")), 2)

    def test_failed_collect_leaves_no_marks(self):
        def broken(*a, **kw):
            raise RuntimeError("collect.py: OpenDota не отвечает")
        with self.assertRaises(RuntimeError):
            pipeline.sync(self.cfg, self.db, AID, broken)
        self.assertEqual((self.events("synced"), self.queued("analyze")), ([], []))

    def test_unknown_player_is_skipped(self):
        pipeline.sync(self.cfg, self.db, 777, self.run_fake)
        self.assertEqual(self.calls, [])

    def test_analyze_passes_keys(self):
        pipeline.analyze(self.cfg, self.db, AID, self.run_fake)
        self.assertEqual(self.calls, [("ai.py", ["--limit", "5", "--fail-on-provider-error"], True)])
        self.assertEqual(len(self.events("analyzed")), 1)

    def test_analyze_with_provider_error_is_retried_by_the_queue(self):
        def failing(cfg, account_id, script, args=(), **kw):
            raise RuntimeError("ai.py: ai: ошибок провайдера: 1")
        job_id = jobs.enqueue(self.db, "analyze", str(AID), now=1000)
        handler = pipeline.handlers(self.cfg, failing)["analyze"]
        job = jobs.claim(self.db, now=1000)
        with self.assertRaises(RuntimeError):
            handler(job)
        jobs.finish(self.db, job, error="RuntimeError", now=1000)
        row = self.db.execute("SELECT state, attempts, run_at FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(tuple(row), ("queued", 1, 1000 + jobs.RETRY[0]))
        self.assertEqual(self.events("analyzed"), [])

    def test_followup_repeats_until_parsed_then_stops(self):
        self.assertIsNotNone(pipeline.match_ended(self.db, AID, 9))
        self.assertEqual(self.queued("followup"), [("%d:9:0" % AID, 120)])
        for step in range(len(pipeline.FOLLOWUP)):  # матча 9 в снимке так и нет
            self.db.execute("UPDATE jobs SET state='done' WHERE kind='followup'")  # рабочий поток её выполнил
            pipeline.followup(self.cfg, self.db, "%d:9:%d" % (AID, step), self.run_fake)
            rest = self.queued("followup")
            if step + 1 < len(pipeline.FOLLOWUP):
                self.assertEqual(rest, [("%d:9:%d" % (AID, step + 1), pipeline.FOLLOWUP[step + 1])])
            else:
                self.assertEqual(rest, [])
        self.assertEqual(pipeline.FOLLOWUP, (120, 300, 600, 1200, 2700))

    def test_followup_stops_when_match_parsed(self):
        self.ids = [9]
        pipeline.followup(self.cfg, self.db, "%d:9:0" % AID, self.run_fake)
        self.assertEqual(self.queued("followup"), [])

    def test_followup_waits_for_parsed_replay(self):
        def unparsed(cfg, account_id, script, args=(), timeout=0, keys=False):
            if script == "collect.py":
                self.assertEqual(args, ["--refetch", "9"])
                snapshot(cfg, account_id, [9], parsed=False)
        pipeline.followup(self.cfg, self.db, "%d:9:0" % AID, unparsed)
        self.assertEqual(self.queued("followup"), [("%d:9:1" % AID, 300)])

    def test_repeat_match_end_keeps_followup_that_already_advanced(self):
        first = pipeline.match_ended(self.db, AID, 9)
        self.assertEqual(pipeline.match_ended(self.db, AID, 9), first)
        job = jobs.claim(self.db, now=10 ** 12)
        pipeline.followup(self.cfg, self.db, job["key"], self.run_fake)
        jobs.finish(self.db, job)
        next_job = self.db.execute("SELECT * FROM jobs WHERE key=?", ("%d:9:1" % AID,)).fetchone()
        self.assertEqual(pipeline.match_ended(self.db, AID, 9), next_job["id"])
        self.assertEqual(self.queued("followup"), [("%d:9:1" % AID, 300)])
        jobs.finish(self.db, next_job)
        self.assertEqual(pipeline.match_ended(self.db, AID, 9), next_job["id"])
        self.assertEqual(self.queued("followup"), [])

    def test_next_match_replaces_waiting_followup(self):
        """Катка B закончилась, пока цепочка A ждёт разбора реплея: проверки идут по B, а не по A."""
        pipeline.match_ended(self.db, AID, 9)
        job = jobs.claim(self.db, now=10 ** 12)
        unparsed = lambda cfg, aid, script, args=(), timeout=0, keys=False: (  # noqa: E731
            snapshot(cfg, aid, [9], parsed=False) if script == "collect.py" else None)
        pipeline.followup(self.cfg, self.db, job["key"], unparsed)
        jobs.finish(self.db, job)
        self.assertEqual(self.queued("followup"), [("%d:9:1" % AID, 300)])
        pipeline.match_ended(self.db, AID, 10)
        self.assertEqual(self.queued("followup"), [("%d:10:0" % AID, 120)])

    def test_running_old_step_does_not_continue_after_next_match(self):
        pipeline.match_ended(self.db, AID, 9)
        job = jobs.claim(self.db, now=10 ** 12)  # шаг A идёт
        pipeline.match_ended(self.db, AID, 10)  # сигнал B во время сбора
        pipeline.followup(self.cfg, self.db, job["key"], self.run_fake)  # матча 9 в снимке нет
        jobs.finish(self.db, job)
        self.assertEqual(self.queued("followup"), [("%d:10:0" % AID, 120)])

    def test_repeat_match_end_can_retry_failed_followup(self):
        first = pipeline.match_ended(self.db, AID, 9)
        self.db.execute("UPDATE jobs SET state='failed' WHERE id=?", (first,))
        self.assertNotEqual(pipeline.match_ended(self.db, AID, 9), first)
        self.assertEqual(self.queued("followup"), [("%d:9:0" % AID, 120)])

    def test_handlers_run_through_worker_contract(self):
        handlers = pipeline.handlers(self.cfg, self.run_fake)
        self.assertEqual(set(handlers), {"sync", "analyze", "followup", "catalog_refresh", "export", "purge", "goal_check", "usage_rollup", "backup",
                                         "events_prune"})
        handlers["sync"]({"key": str(AID)})
        handlers["analyze"]({"key": str(AID)})
        handlers["followup"]({"key": "%d:1:4" % AID})
        self.assertEqual([c[0] for c in self.calls], ["collect.py", "draft.py", "ai.py", "collect.py", "draft.py"])

    def test_schedule(self):
        now = 10 ** 9
        add = ("INSERT INTO users(steam_id, account_id, created, last_seen, beta, consent_version) "
               "VALUES (?, ?, 0, ?, 0, 'v')")
        self.db.execute(add, (1, 11, now - 8 * 86400))  # давно не заходил
        self.db.execute(add, (2, 12, now - 60))         # собирался час назад
        self.db.execute(add, (3, 13, now - 60))         # собирался 4 часа назад
        self.db.execute("UPDATE users SET last_seen=? WHERE account_id=?", (now - 60, AID))  # не собирался ни разу
        pipeline.event(self.db, 12, "synced", now=now - 3600)
        pipeline.event(self.db, 13, "synced", now=now - 4 * 3600)
        self.assertEqual(pipeline.schedule(self.db, now), 2)
        self.assertEqual(sorted(k for k, _ in self.queued("sync")), sorted([str(AID), "13"]))

    def test_schedule_prunes_old_done_jobs_only(self):
        """Планировщик удаляет done старше 7 дней; failed, свежие done и долгий running остаются как были."""
        now = 10 ** 9
        old = now - jobs.KEEP_DONE - 1
        add = "INSERT INTO jobs(kind, key, state, run_at, created, started, finished) VALUES (?, ?, ?, 0, 0, ?, ?)"
        self.db.executemany(add, [("analyze", "1", "done", old, old), ("analyze", "2", "done", now - 60, now - 60),
                                  ("export", "3", "failed", old, old), ("catalog_refresh", "w", "running",
                                                                        now - 3 * 3600, None)])
        with patch.object(pipeline.accounts, "cleanup"):
            pipeline.schedule(self.db, now, cfg=self.cfg)
        left = {(r[0], r[1]) for r in self.db.execute("SELECT key, state FROM jobs WHERE kind != 'sync'")}
        self.assertNotIn(("1", "done"), left)
        self.assertLessEqual({("2", "done"), ("3", "failed"), ("w", "running")}, left)


    def test_schedule_rebuilds_catalog_of_older_format(self):
        """Каталог прежнего формата (без format или меньше CATALOG_FORMAT) и каталог, собранный с другими авторскими
        текстами (отпечаток authored не совпал или его нет), пересобираются сразу; свежий с тем же отпечатком — нет."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("catalog_tool", os.path.join(pipeline.ROOT, "tools", "catalog.py"))
        self.assertIn("FORMAT = %d" % pipeline.CATALOG_FORMAT, open(spec.origin, encoding="utf-8").read())
        catalog_tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(catalog_tool)
        same = pipeline.authored_digest()
        self.assertEqual(same, catalog_tool.authored_digest())  # один расчёт в сервере и в сборке каталога
        self.assertEqual(len(same), 16)
        now = 10 ** 9
        root = os.path.join(self.cfg.data, "_catalog")
        os.makedirs(root, exist_ok=True)
        fmt = pipeline.CATALOG_FORMAT
        for current, expected in (({"version": "v1", "built": now - 3600}, True),
                                  ({"version": "v2", "built": now - 3600, "format": fmt, "authored": same}, False),
                                  ({"version": "v2", "built": now - 3600, "format": fmt}, True),
                                  ({"version": "v2", "built": now - 3600, "format": fmt, "authored": "0" * 16}, True),
                                  ({"version": "v2", "built": now - 8 * 86400, "format": fmt, "authored": same}, True)):
            self.db.execute("DELETE FROM jobs")
            with open(os.path.join(root, "current.json"), "w", encoding="utf-8") as f:
                json.dump(current, f)
            with patch.object(pipeline.accounts, "cleanup"):
                pipeline.schedule(self.db, now, cfg=self.cfg)
            self.assertEqual(expected, bool(self.queued("catalog_refresh")), current)

class TestRoutes(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.cfg.data = os.path.join(self.tmp.name, "data")
        self.folder = pipeline.player_dir(self.srv.cfg, AID)

    def put(self, name, body):
        os.makedirs(self.folder, exist_ok=True)
        with open(os.path.join(self.folder, name), "w", encoding="utf-8") as f:
            f.write(body)

    def test_login_queues_sync_and_root_redirects(self):
        status, _, body = self.req("/")
        self.assertEqual(status, 200)
        self.assertIn('href="/auth/steam?lang=ru"', body.decode())
        sid = self.login()
        row = self.db.execute("SELECT kind, key, state FROM jobs").fetchone()
        self.assertEqual(tuple(row), ("sync", str(AID), "queued"))
        status, r, _ = self.req("/", headers={"Cookie": "sid=" + sid})
        self.assertEqual((status, r.getheader("Location")), (302, "/u/%d/" % AID))

    def test_waiting_page_then_site(self):
        self.login()
        self.db.execute("UPDATE users SET visibility='public'")  # страницы гостя открытого профиля
        self.assertEqual(self.req("/u/%d" % AID)[1].getheader("Location"), "/u/%d/" % AID)
        status, _, body = self.req("/u/%d/" % AID)
        self.assertEqual(status, 200)
        self.assertIn("Импортируем матчи из OpenDota", body.decode())
        self.assertIn('http-equiv="refresh"', body.decode())
        self.db.execute("UPDATE jobs SET error='RuntimeError: collect.py: C:\\\\secret OpenDota не отвечает', attempts=1")
        body = self.req("/u/%d/" % AID)[2].decode()
        self.assertIn("OpenDota сейчас не отвечает. Повторим сами.", body)
        self.assertNotIn("secret", body)
        self.assertEqual(json.loads(self.req("/api/u/%d/status" % AID)[2]),
                         {"synced": None, "queued": True, "followup": False,
                          "error": "Источник данных OpenDota сейчас не отвечает. Повторим сами.",
                          "error_code": "source", "retry": True})
        self.put("p%d.json" % AID, '{"matches": []}')
        with open(os.path.join(app.ROOT, "docs", "index.html"), "rb") as f:
            index = f.read()
        # тот же index.html, только скрипт и стили по абсолютным адресам: один кэш браузера на все профили
        want = index.replace(b'src="app.js?v=', b'src="/app.js?v=').replace(b'href="style.css?v=', b'href="/style.css?v=')
        self.assertNotEqual(want, index)
        self.assertEqual(self.req("/u/%d/" % AID)[2], want)
        self.assertEqual(self.req("/u/%d/index.html" % AID)[2], want)
        self.assertEqual(self.req("/index.html")[2], index)  # сам файл сайта (и GitHub Pages) — как был
        self.assertEqual(self.req("/u/%d/app.js" % AID)[0], 200)  # старые страницы в кэше браузеров
        self.db.execute("UPDATE users SET visibility='link', share_token='tok12345abc' WHERE account_id=?", (AID,))
        status, r, body = self.req("/s/tok12345abc/")
        self.assertEqual((status, body), (200, want))
        self.assertEqual(r.getheader("Referrer-Policy"), "no-referrer")
        self.assertEqual(self.req("/u/%d/" % AID)[0], 404)

    def test_status_after_success(self):
        self.login()
        self.db.execute("UPDATE users SET visibility='public'")
        pipeline.event(self.db, AID, "synced", now=1234)
        self.db.execute("UPDATE jobs SET state='done', error='старая ошибка'")
        self.assertEqual(json.loads(self.req("/api/u/%d/status" % AID)[2]), {"synced": 1234, "queued": False, "followup": False, "error": None,
                          "error_code": None, "retry": False})

    def test_player_data_whitelist(self):
        self.login()
        self.db.execute("UPDATE users SET visibility='public'")
        self.put("p%d.json" % AID, '{"matches": [1]}')
        self.put("index.json", '{"players": []}')
        self.put("config.json", '{"private": 1}')
        self.put("p999.json", "{}")
        base = "/u/%d/data/" % AID
        self.assertEqual(self.req(base + "p%d.json" % AID)[2], b'{"matches": [1]}')
        self.assertEqual(self.req(base + "index.json")[2], b'{"players": []}')
        self.assertEqual((self.req(base + "votes.json")[0], self.req(base + "votes.json")[2]), (200, b"{}"))
        for name in ("config.json", "p999.json", "ai.json", "index", "..%2Fp" + str(AID) + ".json", "..%2F..%2Ft.db",
                     "index.json%00", "nope.json"):
            self.assertEqual(self.req(base + name)[0], 404, name)
        self.assertEqual(self.req("/u/999/")[0], 404)  # не зарегистрирован
        self.assertEqual(self.req("/u/999/data/index.json")[0], 404)

    def test_sync_now(self):
        post = lambda cookie: self.req("/api/sync", "POST", {"Origin": self.base, "Cookie": cookie})[0]  # noqa: E731
        self.assertEqual(post(""), 401)
        sid = self.login()
        self.assertEqual(post("sid=" + sid), 429)  # вход только что поставил сбор
        self.db.execute("UPDATE jobs SET state='done', created=created-61")
        self.assertEqual(post("sid=" + sid), 200)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE state='queued'").fetchone()[0], 1)
        self.assertEqual(post("sid=" + sid), 429)
        self.assertEqual(self.req("/api/sync", "POST", {"Origin": "http://evil", "Cookie": "sid=" + sid})[0], 403)

    def test_visit_refreshes_last_seen(self):
        sid = self.login()
        self.db.execute("UPDATE users SET last_seen=5")
        self.req("/api/me", headers={"Cookie": "sid=" + sid})
        self.assertGreater(self.db.execute("SELECT last_seen FROM users").fetchone()[0], 5)


class TestReviewPart2PipelineJobs(unittest.TestCase):
    def test_corrupt_snapshot_and_config_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SimpleNamespace(data=tmp)
            pdir = pipeline.player_dir(cfg, 42)
            os.makedirs(pdir, exist_ok=True)
            with open(os.path.join(pdir, "p42.json"), "w", encoding="utf-8") as f:
                f.write("{broken")
            self.assertIsNone(pipeline.matches(cfg, 42))
            db = dbm.connect(os.path.join(tmp, "t.db"))
            try:
                dbm.migrate(db)
                pipeline.save_profile(cfg, db, 42)
                db.execute("INSERT INTO users(steam_id, account_id, name, created, last_seen, config_json) "
                           "VALUES (1, 42, 'P', 100, 100, '{bad')")
                user = db.execute("SELECT * FROM users WHERE account_id=42").fetchone()
                pipeline.write_config(cfg, user)
            finally:
                db.close()

    def test_enqueue_null_raises_integrity_and_worker_survives_lock(self):
        import sqlite3
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "j.db")
            db = dbm.connect(path)
            try:
                dbm.migrate(db)
                with self.assertRaises(sqlite3.IntegrityError):
                    jobs.enqueue(db, None, "k")
                jobs.enqueue(db, "ok", "1", now=0)
            finally:
                db.close()
            done = threading.Event()
            stop = threading.Event()
            orig_claim = jobs.claim
            calls = [0]

            def flaky_claim(conn, now=None):
                calls[0] += 1
                if calls[0] == 1:
                    raise sqlite3.OperationalError("database is locked")
                return orig_claim(conn, now=now)

            jobs.claim = flaky_claim
            try:
                t = threading.Thread(target=jobs.worker, args=(path, {"ok": lambda j: (done.set(), stop.set())}, stop))
                t.start()
                self.assertTrue(done.wait(5))
                stop.set()
                t.join(5)
                self.assertGreaterEqual(calls[0], 2)
            finally:
                jobs.claim = orig_claim


if __name__ == "__main__":
    unittest.main()
