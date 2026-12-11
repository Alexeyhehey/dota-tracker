import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from pathlib import Path

from tracker import watch

NOW = 1_800_000_000


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        paths = {
            "CONFIG": os.path.join(self.tmp.name, "config.json"),
            "STATE": os.path.join(self.tmp.name, ".cache", "watch.json"),
            "LOG": os.path.join(self.tmp.name, ".cache", "watch.log"),
            "ROOT": self.tmp.name,
        }
        for name, path in paths.items():
            patcher = patch.object(watch, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        clock = patch.object(watch.time, "time", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        env = patch.dict(os.environ, {"GROQ_API_KEY": "", "GEMINI_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        cfg = {"players": [{"account_id": 1}], "heroes": {"67": {}}}
        with open(watch.CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f)

    def run_watch(self, recent, detail=None, changes=False, state=None, request_error=None, push_code=0,
                  collect_out=None, ai_code=0):
        if state is not None:
            watch.save_state(state)
        self.commands = []

        def fake_get(path):
            if path.endswith("/recentMatches"):
                return recent(path) if callable(recent) else recent
            if path.startswith("matches/"):
                return detail(path) if callable(detail) else detail or {}
            raise AssertionError(path)

        def fake_run(checkout, cmd, *args, **kwargs):
            self.commands.append((cmd, kwargs))
            if cmd[1] == "tracker/ai.py":
                return subprocess.CompletedProcess(cmd, ai_code, stdout="ошибка модели", stderr="предупреждение AI")
            stdout, stderr = collect_out or ("refetched: [%s]" % cmd[-1], "")
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr=stderr)

        def fake_update_private(root, generate, names=None):
            self.assertEqual(root, self.tmp.name)
            actions = generate(Path(self.tmp.name) / "data")
            if changes:
                label = "ai" if names else "collect " + self.commands[-1][0][-1]
                self.commands.append((["private", label], {}))
            if push_code:
                raise RuntimeError("запись не удалась")
            return actions, ["p1.json"] if changes else []

        get = Mock(side_effect=fake_get)
        post = Mock(side_effect=request_error)
        run = Mock(side_effect=fake_run)
        with patch.object(watch.od, "get", get), patch.object(watch.od, "post", post), \
                patch.object(watch.publish, "run", run), \
                patch.object(watch.publish, "update_private", side_effect=fake_update_private):
            watch.main()
        return get, post, run

    def state(self):
        with open(watch.STATE, encoding="utf-8") as f:
            return json.load(f)

    def assert_collect(self, match_id):
        expected = [sys.executable, "tracker/collect.py", "--refetch", str(match_id)]
        self.assertTrue(any(cmd == expected for cmd, _ in self.commands))

    def test_first_run_only_remembers_recent_ids(self):
        _, post, run = self.run_watch([
            {"match_id": 102, "hero_id": 67},
            {"match_id": 101, "hero_id": 67},
        ])
        self.assertEqual({"last": 0, "pending": {}, "seen": {"1": [101, 102]}}, self.state())
        post.assert_not_called()
        run.assert_not_called()

    def test_new_config_hero_is_requested_published_and_pending(self):
        _, post, _ = self.run_watch(
            [{"match_id": 101, "hero_id": 67}], detail={"version": None}, changes=True,
            state={"last": 100, "pending": {}},
        )
        post.assert_called_once_with("request/101")
        self.assert_collect(101)  # на сайт сразу, не дожидаясь разбора
        self.assertTrue(any(cmd == ["private", "collect 101"] for cmd, _ in self.commands))
        self.assertEqual({"last": 100, "pending": {"101": NOW}, "seen": {"1": [101]}}, self.state())

    def test_legacy_last_blocks_only_matches_at_or_below_it(self):
        _, post, _ = self.run_watch(
            [{"match_id": mid, "hero_id": 67} for mid in (99, 100, 101)],
            state={"last": 100, "pending": {}},
        )
        post.assert_called_once_with("request/101")
        self.assertEqual(self.state()["pending"], {"101": NOW})

    def test_seen_keeps_only_latest_hundred_ids_per_player(self):
        self.run_watch([{"match_id": 101, "hero_id": 67}],
                       state={"last": 0, "pending": {}, "seen": {"1": list(range(1, 101)), "2": [7]}})
        self.assertEqual(self.state()["seen"], {"1": list(range(2, 102)), "2": [7]})

    def test_request_failure_is_durable_and_retried_after_discovery(self):
        self.run_watch([{"match_id": 101, "hero_id": 67}], state={"last": 100, "pending": {}},
                       request_error=OSError("temporary"))
        self.assertEqual(self.state(), {"last": 100, "pending": {"101": None}, "seen": {"1": [101]}})
        _, post, _ = self.run_watch([])
        post.assert_called_once_with("request/101")
        self.assertEqual(self.state()["pending"], {"101": NOW})

    def test_failed_push_is_retried_without_new_commit(self):
        self.run_watch([], detail={"version": 1}, changes=True, push_code=1,
                       state={"last": 101, "pending": {"101": NOW}})
        self.assertEqual(self.state()["pending"], {"101": NOW})
        self.run_watch([], detail={"version": 1})
        self.assert_collect(101)
        self.assertEqual(self.state()["pending"], {})

    def test_other_hero_is_not_requested(self):
        _, post, run = self.run_watch(
            [{"match_id": 101, "hero_id": 8}], state={"last": 100, "pending": {}},
        )
        post.assert_not_called()
        run.assert_not_called()
        self.assertEqual({"last": 100, "pending": {}, "seen": {"1": [101]}}, self.state())

    def test_version_refetches_and_commits(self):
        self.run_watch(
            [], detail={"version": 1}, changes=True,
            state={"last": 101, "pending": {"101": NOW - 60}},
        )
        self.assert_collect(101)
        self.assertTrue(any(cmd == ["private", "collect 101"] for cmd, _ in self.commands))
        self.assertEqual({}, self.state()["pending"])

    def test_no_git_changes_means_no_commit(self):
        self.run_watch(
            [], detail={"version": 1}, changes=False,
            state={"last": 101, "pending": {"101": NOW - 60}},
        )
        self.assert_collect(101)
        self.assertFalse(any(cmd[0] == "publish" for cmd, _ in self.commands))
        self.assertEqual({}, self.state()["pending"])

    def test_timeout_after_45_minutes(self):
        self.run_watch(
            [], detail={"version": None},
            state={"last": 101, "pending": {"101": NOW - 45 * 60 - 1}},
        )
        self.assert_collect(101)
        self.assertEqual({}, self.state()["pending"])


    def test_pending_updates_from_another_writer_survive_detail_wait(self):
        def detail(_):
            with watch.publish.update_lock(watch.ROOT):
                state, _ = watch.read_state()
                state["pending"]["102"] = NOW
                watch.save_state(state)
            return {"version": 1}

        self.run_watch([], detail=detail, state={"last": 100, "pending": {"101": NOW}})
        self.assertEqual(self.state()["pending"], {"102": NOW})

    def test_poll_does_not_refetch_match_removed_during_detail_wait(self):
        def detail(_):
            with watch.publish.update_lock(watch.ROOT):
                state, _ = watch.read_state()
                del state["pending"]["101"]
                watch.save_state(state)
            return {"version": 1}

        _, _, run = self.run_watch([], detail=detail, state={"last": 100, "pending": {"101": NOW}})
        self.assertEqual(self.state()["pending"], {})
        self.assertEqual(run.call_count, 0)

    def test_partial_refetch_publishes_ready_match_and_keeps_expired_unavailable_one(self):
        def detail(path):
            if path == "matches/101":
                raise OSError("детали недоступны")
            return {"version": 1}

        self.run_watch([], detail=detail, changes=True, collect_out=("refetched: [102]", ""),
                       state={"last": 100, "pending": {"101": NOW - 45 * 60, "102": NOW}})
        self.assert_collect("101,102")
        self.assertIn((["private", "collect 101,102"], {}), self.commands)
        self.assertEqual(self.state()["pending"], {"101": NOW - 45 * 60})

    def test_model_failure_happens_after_data_publication_and_queue_update(self):
        self.run_watch([], detail={"version": 1}, changes=True, ai_code=1,
                       state={"last": 100, "pending": {"101": NOW}})
        self.assertEqual([cmd[1] for cmd, _ in self.commands],
                         ["tracker/collect.py", "collect 101", "tracker/ai.py"])
        self.assertEqual(self.state()["pending"], {})
        self.assertIn("локально обновлены: p1.json", self.log())
        self.assertIn("ошибка модели", self.log())

    def test_model_keys_reach_only_ai_child(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "groq-test", "GEMINI_API_KEY": "gemini-test"}):
            self.run_watch([], detail={"version": 1}, state={"last": 100, "pending": {"101": NOW}})
        collect_env, ai_env = [kwargs["env"] for _, kwargs in self.commands]
        for key in ("GROQ_API_KEY", "GEMINI_API_KEY"):
            self.assertNotIn(key, collect_env)
            self.assertTrue(ai_env[key])

    def test_late_lower_id_for_another_player_is_discovered(self):
        with open(watch.CONFIG, "w", encoding="utf-8") as f:
            json.dump({"players": [{"account_id": 1}, {"account_id": 2}], "heroes": {"67": {}}}, f)

        def first(path):
            if path.startswith("players/2/"):
                raise OSError("временно недоступно")
            return [{"match_id": 110, "hero_id": 67}]

        self.run_watch(first, detail={"version": 1}, state={"last": 100, "pending": {}})
        _, post, _ = self.run_watch(lambda path: [{"match_id": 105 if "/2/" in path else 110, "hero_id": 67}])
        post.assert_called_once_with("request/105")

    def test_invalid_pending_ids_do_not_block_valid_match(self):
        bad = {"-1": None, "0": None, "bad": "ошибочная запись"}
        _, post, _ = self.run_watch([], detail={"version": 1}, state={"last": 100, "pending": {**bad, "101": NOW}})
        post.assert_not_called()
        self.assert_collect(101)
        self.assertEqual(self.state()["pending"], bad)
        self.assertIn("некорректный ID", self.log())

    def test_child_warnings_from_stdout_and_stderr_are_bounded(self):
        self.run_watch([], detail={"version": 1},
                       collect_out=("эталоны не обновлены: " + "x" * 900 + "\nrefetched: [101]", "stderr collect"),
                       state={"last": 100, "pending": {"101": NOW}})
        log = self.log()
        for warning in ("эталоны не обновлены", "stderr collect", "предупреждение AI"):
            self.assertIn(warning, log)
        self.assertNotIn("x" * 401, log)

    def run_after_game(self, appear_after, changes=True, state=None, post_error=None, busy=0):
        """appear_after — с какой по счёту проверки катка видна в списке матчей (None — не появится)."""
        watch.save_state(state or {"last": 100, "pending": {}})
        self.commands, self.sleeps, checks = [], [], []
        clock = [NOW]
        busy_left = [busy]

        def fake_get(path):
            self.assertEqual("players/1/matches?significant=0&limit=5", path)
            checks.append(path)
            seen = appear_after is not None and len(checks) >= appear_after
            return [{"match_id": 105 if seen else 101}]

        def fake_run(checkout, cmd, *args, **kwargs):
            self.commands.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        def fake_update_private(root, generate, names=None):
            actions = generate(Path(self.tmp.name) / "data")
            if changes:
                self.commands.append(["private", "ai" if names else "collect " + self.commands[-1][-1]])
            return actions, ["p1.json"] if changes else []

        real_lock = watch.publish.update_lock

        def fake_lock(root):
            if busy_left[0]:
                busy_left[0] -= 1
                raise watch.publish.Busy("занято")
            return real_lock(root)

        def sleep(sec):
            self.sleeps.append(sec)
            clock[0] += sec

        post = Mock(side_effect=post_error)
        with patch.object(watch.od, "get", Mock(side_effect=fake_get)), patch.object(watch.od, "post", post), \
                patch.object(watch.publish, "run", Mock(side_effect=fake_run)), \
                patch.object(watch.publish, "update_private", side_effect=fake_update_private), \
                patch.object(watch.publish, "update_lock", side_effect=fake_lock), \
                patch.object(watch.time, "time", side_effect=lambda: clock[0]):
            found = watch.after_game(105, sleep=sleep)
        return found, post, checks

    def log(self):
        with open(watch.LOG, encoding="utf-8") as f:
            return f.read()

    def test_after_game_waits_for_opendota_then_publishes(self):
        found, post, checks = self.run_after_game(appear_after=3, state={"last": 100, "pending": {},
                                                                      "seen": {"1": [105]}})
        self.assertTrue(found)
        post.assert_called_once_with("request/105")
        self.assertEqual(3, len(checks))
        self.assertEqual([watch.AFTER_GAME_STEP_SEC] * 2, self.sleeps)
        self.assertIn([sys.executable, "tracker/collect.py", "--refetch", "105"], self.commands)
        self.assertIn(["private", "collect 105"], self.commands)
        # Плановый запуск её не перепубликует сразу, но после разбора — да.
        self.assertEqual({"last": 100, "pending": {"105": NOW}, "seen": {"1": [105]}}, self.state())
        self.assertIn("после игры за 60 с", self.log())

    def test_after_game_does_not_publish_match_finished_during_wait(self):
        def get(_):
            with watch.publish.update_lock(watch.ROOT):
                state, _ = watch.read_state()
                del state["pending"]["105"]
                watch.save_state(state)
            return [{"match_id": 105}]

        watch.save_state({"last": 100, "pending": {"105": NOW}})
        with patch.object(watch.od, "get", side_effect=get), patch.object(watch.od, "post"), \
                patch.object(watch.publish, "publish") as publish:
            self.assertTrue(watch.after_game(105))
        self.assertEqual(self.state()["pending"], {})
        publish.assert_not_called()

    def test_after_game_retries_request_when_steam_is_late(self):
        found, post, _ = self.run_after_game(appear_after=2, post_error=[RuntimeError("OpenDota 500"), None])
        self.assertTrue(found)
        self.assertEqual(2, post.call_count)
        self.assertIn(["private", "collect 105"], self.commands)

    def test_after_game_waits_for_scheduled_run_lock(self):
        found, _, _ = self.run_after_game(appear_after=1, busy=2)
        self.assertTrue(found)
        self.assertEqual([5, 5], self.sleeps)
        self.assertIn(["private", "collect 105"], self.commands)

    def test_after_game_gives_up_and_keeps_state(self):
        found, _, checks = self.run_after_game(appear_after=None)
        self.assertFalse(found)
        self.assertEqual([], self.commands)
        self.assertGreater(len(checks), 30)
        self.assertEqual({"last": 100, "pending": {}}, self.state())
        self.assertIn("не появилась", self.log())

    def test_scheduled_run_skips_match_published_after_game(self):
        self.run_after_game(appear_after=1)
        _, post, run = self.run_watch([{"match_id": 105, "hero_id": 67}], detail={"version": None})
        post.assert_not_called()
        run.assert_not_called()
        self.assertIn("105", self.state()["pending"])

    def write_raw_state(self, raw):
        os.makedirs(os.path.dirname(watch.STATE), exist_ok=True)
        with open(watch.STATE, "wb") as f:
            f.write(raw)

    def test_zeroed_state_is_set_aside_and_watcher_restarts(self):
        self.write_raw_state(b"\0" * 32)
        _, post, _ = self.run_watch([{"match_id": 102, "hero_id": 67}, {"match_id": 101, "hero_id": 67}])
        post.assert_not_called()  # старые катки заново не заказываются
        self.assertIn("повреждён", self.log())
        with open(watch.STATE + ".bad", "rb") as f:
            self.assertEqual(b"\0" * 32, f.read())
        self.assertEqual({"last": 0, "pending": {}, "seen": {"1": [101, 102]}}, self.state())

    def test_wrong_type_state_is_corrupt(self):
        for raw in (b"[]", b'{"last": "x"}', b'{"last": 1, "pending": []}', b'{"last": true}',
                    b'{"last": -1}', b'{"last": 1, "pending": {"5": "x"}}'):
            with self.subTest(raw=raw):
                self.write_raw_state(raw)
                state, problem = watch.read_state()
                self.assertIn("повреждён", problem)
                self.assertEqual({"last": 0, "pending": {}}, state)
                self.assertFalse(os.path.exists(watch.STATE))
                with open(watch.STATE + ".bad", "rb") as f:
                    self.assertEqual(raw, f.read())

    def test_valid_state_has_no_problem(self):
        self.write_raw_state(b'{"pending": {"5": null, "6": 12}}')
        self.assertEqual(({"last": 0, "pending": {"5": None, "6": 12}}, None), watch.read_state())

    def test_poll_crash_is_logged(self):
        with patch.object(watch, "poll", side_effect=RuntimeError("boom")):
            watch.main()
        log = self.log()
        self.assertIn("boom", log)
        self.assertIn("RuntimeError", log)

    def test_write_log_accepts_exception_objects(self):
        watch.write_log(1, 0, [], [RuntimeError("x")], False)
        self.assertIn("ошибки: x", self.log())

    def test_after_game_with_corrupt_state_logs_and_continues(self):
        self.write_raw_state(b"\0" * 32)
        clock = [NOW]

        def tick():  # каждое обращение к часам — плюс 5 минут: ожидание катки истекает само
            clock[0] += 300
            return clock[0]

        with patch.object(watch.od, "get", return_value=[]), patch.object(watch.od, "post"), \
                patch.object(watch.time, "time", side_effect=tick):
            self.assertFalse(watch.after_game(105, sleep=lambda sec: None))
        self.assertIn("повреждён", self.log())
        with open(watch.STATE + ".bad", "rb") as f:
            self.assertEqual(b"\0" * 32, f.read())
        self.assertEqual({"last": 0, "pending": {}}, self.state())
        # Следующий плановый проход не должен принять все недавние катки за новые.
        _, post, run = self.run_watch([{"match_id": 102, "hero_id": 67}, {"match_id": 101, "hero_id": 67}])
        post.assert_not_called()
        run.assert_not_called()
        self.assertEqual({"last": 0, "pending": {}, "seen": {"1": [101, 102]}}, self.state())

    def test_cli_after_game_failure_goes_to_log(self):
        with patch.object(watch, "after_game", side_effect=RuntimeError("kaput")) as after:
            watch.cli(["--after-game", "105"])
        after.assert_called_once_with(105)
        self.assertIn("kaput", self.log())

    def test_cli_without_args_runs_main(self):
        with patch.object(watch, "main") as main:
            watch.cli([])
        main.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
