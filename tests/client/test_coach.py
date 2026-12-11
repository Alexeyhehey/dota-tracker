import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tracker import coach, paths


def fixed_bench():
    """Живой bench.json, но крипы Спектра к 10-й зафиксированы: ночное обновление данных не должно краснить тесты."""
    bench = json.loads(json.dumps(coach.load_json(os.path.join(paths.DATA_DIR, "bench.json"))))
    hero = bench.setdefault("heroes", {}).setdefault("67", {})
    hero.setdefault("lh", {})["10"] = [48, 57, 64]
    return bench


class CoachTest(unittest.TestCase):
    def setUp(self):
        self.phrases = []
        self.coach = coach.Coach(say=self.phrases.append, log_path=None, levels={67: {"10": 1, "20": 1, "30": 1}},
                                 bench=fixed_bench())

    def state(self, minute, last_hits=0, match_id="1", game_state="DOTA_GAMERULES_STATE_GAME_IN_PROGRESS",
              hero="npc_dota_hero_spectre", items=None):
        return {
            "map": {"clock_time": minute * 60, "game_state": game_state, "matchid": match_id},
            "hero": {"name": hero},
            "player": {"last_hits": last_hits, "gold": 1000},
            "items": items or {},
        }

    def test_ten_minutes_below_target(self):
        self.coach.handle(self.state(10, 45))
        self.assertIn("Десять минут. Крипов 45, цель 57 — лучшая четверть профи.", self.phrases)

    def test_flag_and_coach_use_same_pro_labels(self):
        from tracker import rules
        m = {"dur": 40 * 60, "d": 2, "gpm": 500, "parsed": True, "lh5": [20, 36, 60, 103, 140, 182], "lh": 200}
        bench = {"lh": {"10": [48, 57, 64], "20": [128, 152, 167], "30": [240, 283, 312]}}
        texts = [f["text"] for f in rules.flags(m, {}, bench, None, str, str) if f["id"] == "R-CS10"]
        self.assertEqual(texts, ["Крипы к 10-й: 36 (медиана профи 48, лучшая четверть профи 57)."])

    def test_first_step_goal_is_pro_median(self):
        phrases = []
        c = coach.Coach(say=phrases.append, log_path=None, levels={67: {"10": 0, "20": 1, "30": 1}}, bench=fixed_bench())
        c.handle(self.state(10, 45))
        c.handle(self.state(10, 50, match_id="2"))
        self.assertIn("Десять минут. Крипов 45, цель 48 — медиана профи.", phrases)
        self.assertIn("Десять минут. Крипов 50 — не ниже медианы профи, так держать.", phrases)

    def test_missing_goal_level_uses_pro_median(self):
        self.coach.levels.clear()
        self.coach.handle(self.state(10, 45))
        self.assertIn("Десять минут. Крипов 45, цель 48 — медиана профи.", self.phrases)

    def test_cs_goal_steps_up_and_back(self):
        from tracker import rules
        self.assertEqual(rules.cs_goal([], 48), (0, 0))
        self.assertEqual(rules.cs_goal([50, 49, None, 30, 48, 60], 48), (0, 2))
        self.assertEqual(rules.cs_goal([48, 50, 52, None, 60, 49], 48), (1, 0))
        self.assertEqual(rules.cs_goal([48, 50, 52, 60, 49, 40, 30], 48), (1, 2))
        self.assertEqual(rules.cs_goal([48, 50, 52, 60, 49, 40, 30, 20, 10, 47], 48), (0, 0))

    def test_ten_minutes_above_target(self):
        self.coach.handle(self.state(10, 60))
        self.assertIn("Десять минут. Крипов 60 — уровень лучшей четверти профи, так держать.", self.phrases)

    def test_each_checkpoint_speaks_once(self):
        radiance = {"slot0": {"name": "item_radiance"}}
        for _ in range(2):
            for minute in coach.CHECKPOINTS:
                self.coach.handle(self.state(minute, items=radiance))
        self.assertEqual(len(self.phrases), len(coach.CHECKPOINTS))
        self.assertEqual(len(self.coach.said_checkpoints), len(coach.CHECKPOINTS))

    def test_new_match_resets_checkpoints(self):
        self.coach.handle(self.state(10, 45))
        self.coach.handle(self.state(10, 45, match_id="2"))
        self.assertEqual(self.phrases.count("Десять минут. Крипов 45, цель 57 — лучшая четверть профи."), 2)

    def test_pre_game_resets_checkpoints(self):
        self.coach.handle(self.state(10, 45))
        self.coach.handle(self.state(0, game_state=coach.PRE_GAME))
        self.coach.handle(self.state(10, 45))
        self.assertEqual(self.phrases.count("Десять минут. Крипов 45, цель 57 — лучшая четверть профи."), 2)

    def test_core_reminder_speaks_once(self):
        self.coach.handle(self.state(20))
        self.coach.handle(self.state(21))
        reminders = [phrase for phrase in self.phrases if phrase.startswith("Радиант")]
        self.assertEqual(reminders, ["Радиант опаздывает: у профи он к 18-й минуте."])

    def test_core_in_stash_has_no_reminder(self):
        items = {"stash0": {"name": "item_radiance"}}
        self.coach.handle(self.state(20, items=items))
        self.assertFalse(any(phrase.startswith("Радиант") for phrase in self.phrases))

    def test_unsupported_hero_is_silent(self):
        self.coach.handle(self.state(30, hero="npc_dota_hero_axe"))
        self.assertEqual(self.phrases, [])

    def test_non_local_request_is_ignored(self):
        body = json.dumps(self.state(10, 45)).encode("utf-8")
        handled = coach.handle_request("192.168.1.20", body, self.coach)
        self.assertFalse(handled)
        self.assertEqual(self.phrases, [])
        self.assertEqual(self.coach.said_checkpoints, set())

    def test_bundled_gsi_auth_is_optional(self):
        cfg = Path(coach.ROOT, "gsi", "gamestate_integration_tracker.cfg").read_text(encoding="utf-8")
        auth = [line.strip() for line in cfg.splitlines() if '"auth"' in line]
        self.assertEqual(len(auth), 1)
        self.assertTrue(auth[0].startswith("//"))
        self.assertTrue(coach.handle_request("127.0.0.1", b'{"map": {}}', self.coach))

    def test_gsi_authentication_and_response_status(self):
        import http.client
        import threading
        received = []
        target = type("Target", (), {"handle": lambda _, state: received.append(state)})()
        with coach.GSIServer(("127.0.0.1", 0), target, token="test-token") as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                client = http.client.HTTPConnection(*server.server_address, timeout=5)
                for token, status in (("wrong", 400), ("test-token", 200)):
                    payload = json.dumps({"map": {}, "auth": {"token": token}})
                    client.request("POST", "/", body=payload)
                    reply = client.getresponse()
                    self.assertEqual(reply.status, status)
                    reply.read()
                client.close()
            finally:
                server.shutdown()
                thread.join(5)
        self.assertEqual(received, [{"map": {}}])

    def test_gsi_rejects_browser_and_foreign_host(self):
        import http.client
        import threading
        received = []
        target = type("Target", (), {"handle": lambda _, state: received.append(state)})()
        with coach.GSIServer(("127.0.0.1", 0), target) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            try:
                for headers, status in (({"Origin": "https://example.com"}, 403), ({"Origin": "null"}, 403),
                                        ({"Host": "evil.example:%d" % port}, 403), ({"Host": "evil.example"}, 403),
                                        ({"Host": "localhost:%d" % port}, 200), ({"Host": "127.0.0.1:%d" % port}, 200),
                                        ({}, 200)):
                    client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    client.request("POST", "/", body=json.dumps({"map": {}}), headers=headers)
                    reply = client.getresponse()
                    self.assertEqual(reply.status, status, headers)
                    reply.read()
                    client.close()
            finally:
                server.shutdown()
                thread.join(5)
        self.assertEqual(len(received), 3)

    def test_post_game_writes_one_log_line(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "coach.log")
            self.coach.log_path = path
            self.coach.handle(self.state(10, 45))
            self.coach.handle(self.state(10, 45, game_state=coach.POST_GAME))
            self.coach.handle(self.state(10, 45, game_state=coach.POST_GAME))
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("матч 1 | герой Spectre", lines[0])
        self.assertIn("10 мин: 45/57", lines[0])


class VoiceQueueTest(unittest.TestCase):
    def test_close_returns_even_when_speech_is_blocked(self):
        started, release = threading.Event(), threading.Event()
        timeouts = []

        def blocked_run(*args, timeout=None, **kwargs):
            timeouts.append(timeout)
            started.set()
            release.wait()

        with mock.patch.object(coach.subprocess, "run", side_effect=blocked_run), \
                mock.patch.object(coach, "SPEECH_TIMEOUT_SEC", 0.01, create=True):
            voice = coach.VoiceQueue()
            voice.say("Проверка")
            closing = threading.Thread(target=voice.close, daemon=True)
            try:
                self.assertTrue(started.wait(1))
                closing.start()
                closing.join(2)
                self.assertFalse(closing.is_alive())
                self.assertEqual(timeouts, [0.01])
            finally:
                release.set()
                voice.thread.join(1)


if __name__ == "__main__":
    unittest.main()
