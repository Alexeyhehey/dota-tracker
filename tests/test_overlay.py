import unittest

from tracker import collect, overlay

BENCH = {"heroes": {"67": {"lh": {"10": [48, 57, 64], "20": [128, 152, 167], "30": [240, 283, 312]},
                           "timing": {"radiance": 18.2}}}}
CONFIG = {"heroes": {"67": {"core": "radiance"}}, "goals": {"deaths_max": 4}}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def state(minute, lh=0, game_state=overlay.IN_GAME, items=None, deaths=0, match="1", alive=True):
    return {"map": {"clock_time": minute * 60, "game_state": game_state, "matchid": match},
            "hero": {"name": "npc_dota_hero_spectre", "alive": alive},
            "player": {"last_hits": lh, "deaths": deaths}, "items": items or {}}


class OverlayTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.m = overlay.OverlayModel(config=CONFIG, bench=BENCH, levels={67: {"10": 0, "20": 0, "30": 0}},
                                      item_ru={"radiance": "Radiance"}, last_goals={67: "Не умирай"},
                                      clock=self.clock)

    def texts(self):
        return [t for t, _ in self.m.frame()["lines"]]

    def test_hidden_without_data_and_when_stale(self):
        self.assertFalse(self.m.frame()["visible"])
        self.m.handle(state(5, 20))
        self.assertTrue(self.m.frame()["visible"])
        self.clock.t += overlay.STALE_SEC + 1
        self.assertFalse(self.m.frame()["visible"])

    def test_cs_pace_against_pro_median(self):
        self.m.handle(state(10, 50))
        lines = self.m.frame()["lines"]
        self.assertIn(("Крипы 50 · темп цели 48 (+2)", overlay.GOOD), lines)
        self.assertIn("К 15:00 нужно 88 (ещё 38) — медиана профи", self.texts())

    def test_checkpoint_toast_expires(self):
        self.m.handle(state(10, 40))
        self.assertTrue(any(t.startswith("» Десять минут") for t in self.texts()))
        self.clock.t += overlay.TOAST_SEC + 1
        self.m.handle(state(11, 44))
        self.assertFalse(any(t.startswith("»") for t in self.texts()))

    def test_core_timer_late_and_done(self):
        self.m.handle(state(15, 70))
        self.assertIn("Radiance: профи к 18:12, осталось 3:12", self.texts())
        self.m.handle(state(20, 90))
        self.assertIn(("Radiance опаздывает на 1:48", overlay.BAD), self.m.frame()["lines"])
        self.m.handle(state(21, 95, items={"slot2": {"name": "item_radiance"}}))
        self.assertIn("Radiance ✓ 21:00 (профи 18:12)", self.texts())

    def test_last_game_goal_at_start_then_tips(self):
        self.m.handle(state(1, 3))
        self.assertIn("Цель с прошлой катки: Не умирай", self.texts())
        self.m.handle(state(25, 150, deaths=5, alive=False))
        t = self.texts()
        self.assertIn("Смертей 5 из лимита 4", t)
        self.assertTrue(any(x.startswith("Совет: ") for x in t))

    def test_post_game_summary_then_hide(self):
        self.m.handle(state(10, 50))
        self.m.handle(state(40, 200, game_state=overlay.POST_GAME))
        self.assertTrue(any(t.startswith("Игра окончена") for t in self.texts()))
        self.clock.t += overlay.POST_GAME_SEC + 1
        self.m.handle(state(40, 200, game_state=overlay.POST_GAME))
        self.assertFalse(self.m.frame()["visible"])

    def test_unknown_hero_shows_plain_cs(self):
        st = state(10, 30)
        st["hero"]["name"] = "npc_dota_hero_axe"
        self.m.handle(st)
        self.assertIn("Крипы 30 · 3.0 в минуту", self.texts())


class MmrTest(unittest.TestCase):
    P = {"mmr_anchor": 2730, "anchor_time": 100, "mmr_per_game": 25, "mmr_target": 4000}

    def test_rank_ranges(self):
        self.assertEqual(collect.rt_range(44), (2772, 2925))
        self.assertEqual(collect.rt_range(11), (0, 153))
        self.assertEqual(collect.rt_range(80), (5390, None))
        self.assertEqual(collect.rt_range(None), (None, None))

    def test_estimate_clamped_to_medal_and_unranked_counted(self):
        ms = [{"t": 200, "ranked": False, "win": True}, {"t": 300, "ranked": True, "win": True}]
        b = collect.mmr_block(self.P, ms, {"rank_tier": 44})
        self.assertEqual((b["est_raw"], b["est"], b["unranked"]), (2755, 2772, 1))
        self.assertIn("Archon IV", b["note"])

    def test_estimate_inside_medal_untouched(self):
        ms = [{"t": 300 + i, "ranked": True, "win": True} for i in range(4)]
        b = collect.mmr_block(self.P, ms, {"rank_tier": 44})
        self.assertEqual((b["est"], b["note"]), (2830, None))

    def test_lobby_mmr(self):
        players = [{"rank_tier": 44}] * 3 + [{"rank_tier": None}]
        self.assertIsNone(collect.lobby_mmr(players))
        self.assertEqual(collect.lobby_mmr([{"rank_tier": 44}] * 4), 2848)


if __name__ == "__main__":
    unittest.main()
