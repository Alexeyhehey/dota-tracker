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

    def run_watch(self, recent, detail=None, changes=False, state=None, request_error=None, push_code=0):
        if state is not None:
            watch.save_state(state)
        self.commands = []

        def fake_get(path):
            if path == "players/1/recentMatches":
                return recent
            if path.startswith("matches/"):
                return detail or {}
            raise AssertionError(path)

        def fake_run(checkout, cmd, *args, **kwargs):
            self.commands.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        def fake_publish(root, paths, message, generate):
            actions = generate(Path(self.tmp.name))
            if changes:
                self.commands.append((["publish", message, *paths], {}))
            if push_code:
                raise RuntimeError("git push")
            return actions

        get = Mock(side_effect=fake_get)
        post = Mock(side_effect=request_error)
        run = Mock(side_effect=fake_run)
        with patch.object(watch.od, "get", get), patch.object(watch.od, "post", post), \
                patch.object(watch.publish, "run", run), patch.object(watch.publish, "publish", side_effect=fake_publish):
            watch.main()
        return get, post, run

    def state(self):
        with open(watch.STATE, encoding="utf-8") as f:
            return json.load(f)

    def assert_collect(self, match_id):
        expected = [sys.executable, "tracker/collect.py", "--refetch", str(match_id)]
        self.assertTrue(any(cmd == expected for cmd, _ in self.commands))

    def test_first_run_only_remembers_last(self):
        _, post, run = self.run_watch([
            {"match_id": 102, "hero_id": 67},
            {"match_id": 101, "hero_id": 67},
        ])
        self.assertEqual({"last": 102, "pending": {}}, self.state())
        post.assert_not_called()
        run.assert_not_called()

    def test_new_config_hero_is_requested_and_pending(self):
        _, post, _ = self.run_watch(
            [{"match_id": 101, "hero_id": 67}], detail={"version": None},
            state={"last": 100, "pending": {}},
        )
        post.assert_called_once_with("request/101")
        self.assertEqual({"last": 101, "pending": {"101": NOW}}, self.state())

    def test_request_failure_is_durable_and_retried_after_cursor_moves(self):
        self.run_watch([{"match_id": 101, "hero_id": 67}], state={"last": 100, "pending": {}},
                       request_error=OSError("temporary"))
        self.assertEqual(self.state(), {"last": 101, "pending": {"101": None}})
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
        self.assertEqual({"last": 101, "pending": {}}, self.state())

    def test_version_refetches_and_commits(self):
        self.run_watch(
            [], detail={"version": 1}, changes=True,
            state={"last": 101, "pending": {"101": NOW - 60}},
        )
        self.assert_collect(101)
        self.assertTrue(any(cmd == ["publish", "watch: катка 101", "docs/data"] for cmd, _ in self.commands))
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


if __name__ == "__main__":
    unittest.main()
