import json
import os
import tempfile
import unittest

from tracker import coach


class CoachTest(unittest.TestCase):
    def setUp(self):
        self.phrases = []
        self.coach = coach.Coach(say=self.phrases.append, log_path=None)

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
        self.assertIn("Десять минут. Крипов 45, цель 57.", self.phrases)

    def test_ten_minutes_above_target(self):
        self.coach.handle(self.state(10, 60))
        self.assertIn("Десять минут. Крипов 60 — это уровень лучших, так держать.", self.phrases)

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
        self.assertEqual(self.phrases.count("Десять минут. Крипов 45, цель 57."), 2)

    def test_pre_game_resets_checkpoints(self):
        self.coach.handle(self.state(10, 45))
        self.coach.handle(self.state(0, game_state=coach.PRE_GAME))
        self.coach.handle(self.state(10, 45))
        self.assertEqual(self.phrases.count("Десять минут. Крипов 45, цель 57."), 2)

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


if __name__ == "__main__":
    unittest.main()
