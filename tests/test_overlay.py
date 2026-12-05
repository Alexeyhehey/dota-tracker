import os
import tempfile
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


class StructuredFrameTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.m = overlay.OverlayModel(config=CONFIG, bench=BENCH, levels={67: {"10": 0, "20": 0, "30": 0}},
                                      item_ru={"radiance": "Radiance"}, last_goals={67: "Не умирай"},
                                      clock=self.clock)

    def test_hidden_frame_has_all_keys(self):
        f = self.m.frame()
        self.assertEqual(f, overlay.hidden_frame())
        self.assertFalse(f["visible"])

    def test_header_and_cs_block(self):
        self.m.handle(state(10, 50))
        f = self.m.frame()
        self.assertEqual(f["header"], {"hero": "Спектр", "clock": "10:00"})
        cs = f["cs"]
        self.assertEqual((cs["lh"], cs["pace"], cs["diff"], cs["color"]), (50, 48, 2, overlay.GOOD))
        nxt = cs["next"]
        self.assertEqual((nxt["minute"], nxt["target"], nxt["left"], nxt["label"]), (15, 88, 38, "медиана профи"))
        self.assertAlmostEqual(nxt["progress"], 50 / 88)
        self.assertAlmostEqual(nxt["pace_mark"], 48 / 88)
        self.assertIsNone(f["end"])

    def test_cs_colors_by_gap(self):
        for lh, color in ((48, overlay.GOOD), (40, overlay.WARN), (30, overlay.BAD)):
            self.m.handle(state(10, lh))
            self.assertEqual(self.m.frame()["cs"]["color"], color)

    def test_progress_is_clamped(self):
        self.m.handle(state(14, 500))
        self.assertEqual(self.m.frame()["cs"]["next"]["progress"], 1.0)
        self.assertEqual(overlay.ratio(5, 0), 0.0)

    def test_pre_horn_header_and_no_cs(self):
        self.m.handle(state(0, 0, game_state=overlay.PRE_GAME))
        f = self.m.frame()
        self.assertEqual(f["header"]["clock"], "до горна")
        self.assertIsNone(f["cs"])
        self.assertEqual(f["note"]["kind"], "goal")

    def test_item_states(self):
        self.m.handle(state(15, 70))
        self.assertEqual(self.m.frame()["item"], {"name": "Radiance", "state": "wait", "time": "3:12",
                                                  "pro": "18:12", "color": overlay.TEXT})
        self.m.handle(state(20, 90))
        it = self.m.frame()["item"]
        self.assertEqual((it["state"], it["time"], it["color"]), ("late", "1:48", overlay.BAD))
        self.m.handle(state(21, 95, items={"slot2": {"name": "item_radiance"}}))
        it = self.m.frame()["item"]
        self.assertEqual((it["state"], it["time"], it["color"]), ("done", "21:00", overlay.WARN))

    def test_deaths_toast_and_note(self):
        self.m.handle(state(10, 40, deaths=2))
        f = self.m.frame()
        self.assertEqual(f["deaths"], {"count": 2, "limit": 4, "color": overlay.GOOD})
        self.assertTrue(f["toast"].startswith("Десять минут"))
        self.assertEqual(f["note"]["kind"], "tip")
        self.m.handle(state(11, 44, deaths=4))
        self.assertEqual(self.m.frame()["deaths"]["color"], overlay.WARN)
        self.m.handle(state(12, 50, deaths=5))
        self.assertEqual(self.m.frame()["deaths"]["color"], overlay.BAD)

    def test_deaths_hidden_when_zero(self):
        self.m.handle(state(5, 20))
        self.assertIsNone(self.m.frame()["deaths"])

    def test_end_frame_results(self):
        self.m.handle(state(10, 50))
        self.m.handle(state(40, 200, game_state=overlay.POST_GAME))
        f = self.m.frame()
        self.assertIsNone(f["cs"])
        res = {r["minute"]: r for r in f["end"]["results"]}
        self.assertEqual(res[10], {"minute": 10, "last_hits": 50, "target": 48, "color": overlay.GOOD})
        self.assertEqual(res[30], {"minute": 30, "last_hits": 200, "target": 240, "color": overlay.BAD})

    def test_lines_match_structure(self):
        self.m.handle(state(10, 50, deaths=1))
        f = self.m.frame()
        self.assertEqual(f["lines"], overlay.frame_lines(f))
        self.assertEqual(f["lines"][0], ("Спектр · 10:00", overlay.MUTED))


class SelfUpdateTest(unittest.TestCase):
    def test_restart_only_when_changed_and_hidden(self):
        old = {"overlay.py": 1.0, "coach.py": 1.0, "rules.py": 1.0}
        new = {**old, "coach.py": 2.0}
        self.assertTrue(overlay.should_restart(old, new, window_hidden=True))
        self.assertFalse(overlay.should_restart(old, new, window_hidden=False))  # в игре не перезапускаем
        self.assertFalse(overlay.should_restart(old, dict(old), window_hidden=True))
        self.assertFalse(overlay.should_restart(old, dict(old), window_hidden=False))

    def test_deleted_or_new_file_counts_as_change(self):
        old = {"overlay.py": 1.0, "coach.py": 1.0, "rules.py": 1.0}
        self.assertTrue(overlay.should_restart(old, {**old, "rules.py": None}, True))

    def test_watched_mtimes_and_compile_check(self):
        with tempfile.TemporaryDirectory() as d:
            for name in overlay.WATCHED_FILES:
                with open(os.path.join(d, name), "w") as fh:
                    fh.write("x = 1\n")
            before = overlay.watched_mtimes(d)
            self.assertTrue(all(v is not None for v in before.values()))
            self.assertTrue(overlay.code_compiles(d))
            path = os.path.join(d, "coach.py")
            os.utime(path, (before["coach.py"] + 5, before["coach.py"] + 5))
            self.assertTrue(overlay.should_restart(before, overlay.watched_mtimes(d), True))
            with open(path, "w") as fh:
                fh.write("def broken(:\n")
            self.assertFalse(overlay.code_compiles(d))  # недописанный файл — не перезапускаемся
            os.remove(path)
            self.assertIsNone(overlay.watched_mtimes(d)["coach.py"])
            self.assertFalse(overlay.code_compiles(d))


class ColorHelpersTest(unittest.TestCase):
    def test_mix(self):
        self.assertEqual(overlay.mix("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(overlay.mix("#102030", "#102030", 0.7), "#102030")

    def test_rounded_points_pairs(self):
        pts = overlay.rounded_points(0, 0, 100, 50, 10)
        self.assertEqual(len(pts) % 2, 0)
        self.assertTrue(all(0 <= v <= 100 for v in pts[0::2]) and all(0 <= v <= 50 for v in pts[1::2]))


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
