"""Шанс победы: формула, поиск драк, строка в оверлее и подгонка на синтетике."""
import importlib.util
import json
import math
import os
import random
import tempfile
import unittest

from tracker import overlay, winprob

MODEL = {"draft": {"bias": 0.1, "heroes": {"67": 0.2, "18": -0.3, "26": 0.1}},
         "live": {"bias": 0.05, "draft": 1.0, "kills": 0.1, "kills_time": -0.06, "max_min": 60}}
CONST = {"heroes": {"67": ["Spectre", "/x/spectre.png"], "18": ["Sven", "/x/sven.png"], "26": ["Lion", "/x/lion.png"]},
         "items": {}}
ALLIES = ("spectre", "ally_a", "ally_b", "ally_c", "ally_d")
FOES = ("sven", "lion", "enemy_a", "enemy_b", "enemy_c")
for ident, name in enumerate(ALLIES[1:] + FOES[2:], 200):
    CONST["heroes"][str(ident)] = [name, "/x/" + name + ".png"]
    MODEL["draft"]["heroes"][str(ident)] = 0.0
CONFIG = {"heroes": {}, "goals": {"deaths_max": 9}}


def complete_draft(game_state):
    packet = state(game_state)
    packet["draft"] = {team: {"pick%d_class" % i: hero for i, hero in enumerate(heroes)}
                       for team, heroes in (("team2", ALLIES), ("team3", FOES))}
    return packet


def sig(z):
    return 1 / (1 + math.exp(-z))


def state(game_state, seconds=0, own=0, enemy=0, side="radiant", enemies=("sven",), match="7", hero="spectre"):
    other = "dire" if side == "radiant" else "radiant"
    st = {"map": {"clock_time": seconds, "game_state": game_state, "matchid": match,
                  side + "_score": own, other + "_score": enemy},
          "hero": {"name": "npc_dota_hero_" + hero if hero else ""}, "player": {"team_name": side}, "items": {}}
    if game_state != overlay.IN_GAME:
        st["draft"] = {"team3" if side == "radiant" else "team2":
                       {"pick%d_class" % n: "npc_dota_hero_" + key for n, key in enumerate(enemies)}}
    return st


class ChanceTest(unittest.TestCase):
    def test_draft_only(self):
        self.assertAlmostEqual(winprob.chance(MODEL, True, [67], [18]), sig(0.1 + 0.2 + 0.3))
        self.assertAlmostEqual(winprob.chance(MODEL, False, [67], [18]), sig(-0.1 + 0.2 + 0.3))
        self.assertAlmostEqual(winprob.chance(MODEL, True, [67, 999], []), sig(0.1 + 0.2))  # незнакомый герой — ноль

    def test_in_game(self):
        self.assertAlmostEqual(winprob.chance(MODEL, True, [67], [18], 30, 5), sig(0.05 + 5 * (0.1 - 0.03)))
        self.assertAlmostEqual(winprob.chance(MODEL, False, [67], [18], 0, -4), sig(-0.05 - 4 * 0.1))
        self.assertEqual(winprob.chance(MODEL, True, [], [], 90, 3), winprob.chance(MODEL, True, [], [], 60, 3))
        self.assertGreater(winprob.chance(MODEL, True, [], [], 10, 3), winprob.chance(MODEL, True, [], [], 10, 2))

    def test_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "w.json")
            self.assertIsNone(winprob.load(path))
            for text in ("{", "[]", json.dumps({"draft": {"bias": 0, "heroes": {}}})):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertIsNone(winprob.load(path), text)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(MODEL, f)
            self.assertEqual(winprob.load(path), MODEL)


class FightsTest(unittest.TestCase):
    def test_three_deaths_in_30_seconds(self):
        f = winprob.Fights()
        f.feed(100, 0, 0, 0.5, 0.5)
        f.feed(110, 1, 0, 0.5, 0.52)
        f.feed(120, 2, 0, 0.52, 0.55)
        self.assertIsNone(f.recent(120))  # двух смертей мало
        f.feed(125, 2, 1, 0.55, 0.53)
        fight = f.recent(125)
        self.assertEqual((fight["won"], fight["lost"]), (2, 1))
        self.assertAlmostEqual(fight["delta"], 0.03)  # от шанса до первой смерти драки
        self.assertIsNotNone(f.recent(125 + winprob.FIGHT_SHOW))
        self.assertIsNone(f.recent(125 + winprob.FIGHT_SHOW + 1))

    def test_slow_deaths_are_not_a_fight(self):
        f = winprob.Fights()
        f.feed(100, 0, 0, 0.5, 0.5)
        for clock, own in ((110, 1), (135, 2), (166, 3)):
            f.feed(clock, own, 0, 0.5, 0.5)
        self.assertIsNone(f.last)
        f.feed(170, 4, 0, 0.5, 0.6)
        self.assertIsNone(f.last)  # 166 и 170 — только две смерти в окне

    def test_several_deaths_in_one_packet(self):
        f = winprob.Fights()
        f.feed(100, 5, 5, 0.5, 0.5)
        f.feed(101, 5, 8, 0.5, 0.4)
        self.assertEqual((f.last["won"], f.last["lost"], round(f.last["delta"], 2)), (0, 3, -0.1))


class OverlayChanceTest(unittest.TestCase):
    def setUp(self):
        self.m = overlay.OverlayModel(config=CONFIG, bench={}, levels={}, item_ru={}, last_goals={}, const=CONST,
                                      draft_data={"heroes": {}}, sample_path=None, winprob_model=MODEL)

    def line(self, st, model=None):
        model = model or self.m
        model.handle(st)
        return next((t for t, _ in model.frame()["lines"] if t.startswith("Шанс победы")), None)

    def test_draft_then_game_then_fight(self):
        self.assertEqual(self.line(complete_draft(overlay.HERO_SELECTION)), "Шанс победы %d %% · по драфту 5×5" % round(100 * sig(0.5)))
        self.assertEqual(self.line(state(overlay.IN_GAME, 600)),  # в игре модель использует счёт
                         "Шанс победы %d %% · счёт 0:0" % round(100 * sig(0.05)))
        self.line(state(overlay.IN_GAME, 610, own=1))
        self.line(state(overlay.IN_GAME, 620, own=2))
        text = self.line(state(overlay.IN_GAME, 625, own=3))
        z = 0.05 + 3 * (0.1 - 0.06 * 625 / 3600)
        delta = round(100 * (sig(z) - sig(0.05)))
        self.assertEqual(text, "Шанс победы %d %% · счёт 3:0 · драка 3:0 +%d" % (round(100 * sig(z)), delta))
        self.assertGreater(delta, 0)
        self.assertNotIn("драка", self.line(state(overlay.IN_GAME, 625 + winprob.FIGHT_SHOW + 1, own=3)))

    def test_dire_side_and_lost_fight(self):
        self.line(state(overlay.STRATEGY_TIME, side="dire"))
        self.line(state(overlay.IN_GAME, 300, side="dire"))
        text = self.line(state(overlay.IN_GAME, 301, own=0, enemy=3, side="dire"))
        self.assertIn("счёт 0:3 · драка 0:3 −", text)

    def test_score_change_updates_frame(self):
        before = self.line(state(overlay.IN_GAME, 600))
        self.assertNotEqual(self.line(state(overlay.IN_GAME, 600, own=4)), before)

    def test_no_line_without_model_side_or_heroes(self):
        plain = overlay.OverlayModel(config=CONFIG, bench={}, levels={}, item_ru={}, last_goals={}, const=CONST,
                                     draft_data={"heroes": {}}, sample_path=None)
        self.assertIsNone(self.line(state(overlay.IN_GAME, 600), plain))
        self.assertIsNone(self.line(state(overlay.HERO_SELECTION, enemies=(), hero="")))  # ни своего героя, ни врагов
        st = state(overlay.IN_GAME, 600)
        st["player"] = {}
        self.assertIsNone(self.line(st))

    def test_draft_with_all_enemies_but_missing_allies_hides_percentage(self):
        packet = state(overlay.STRATEGY_TIME, enemies=FOES)
        self.assertIsNone(self.line(packet))
        self.assertTrue(self.m.frame()["draft"]["known"])
        self.assertIn("5/5", self.m.frame()["draft"]["status"])

    def test_confirmed_screen_and_gsi_together_make_full_draft(self):
        class Screen:
            def picks(self):
                return {"slots": {}, "confirmed_slots": {
                    "radiant": dict(enumerate(ALLIES)),
                    "dire": {**dict(enumerate(FOES)), 0: "spectre"},
                }}
            def reset(self, *_): pass
            def start(self, **_): pass

        self.m.screen_draft = Screen()
        packet = state(overlay.STRATEGY_TIME, enemies=())
        self.assertIsNone(self.line(packet))  # cross-team duplicate leaves the Dire slot empty
        packet["draft"]["team3"]["pick0_class"] = "sven"
        self.assertIn("по драфту 5×5", self.line(packet))

    def test_single_kill_waits_until_the_next_minute(self):
        first = self.line(state(overlay.IN_GAME, 600, own=1))
        self.assertEqual(self.line(state(overlay.IN_GAME, 617, own=2)), first)
        self.assertIn("счёт 2:0", self.line(state(overlay.IN_GAME, 660, own=2)))

    def test_visible_objectives_update_between_minutes(self):
        name = "dota_badguys_tower1_mid"
        started = state(overlay.IN_GAME, 600, own=12, enemy=9)
        own = {"dota_goodguys_tower1_mid": {"health": 1800}}
        started["buildings"] = {"radiant": own, "dire": {name: {"health": 80}}}
        before = self.line(started)
        self.assertEqual(before, self.line(state(overlay.IN_GAME, 610, own=12, enemy=9)))
        death = state(overlay.IN_GAME, 613, own=12, enemy=9)
        death["buildings"] = {"radiant": own, "dire": {name: {"health": 0}}}
        self.assertIn("башня врага", self.line(death))
        self.assertIsNotNone(self.m.frame()["chance"]["event"])
        repeat = state(overlay.IN_GAME, 626, own=12, enemy=9)
        repeat["buildings"] = death["buildings"]
        self.assertNotIn("башня врага", self.line(repeat))
        self.assertIn("карта", self.line(repeat))

    def test_buildings_of_one_team_only_do_not_move_the_chance(self):
        # Матч 08.12: игроку Dota отдаёт только свои здания. За 45 минут победы пришло четыре «башня команды»
        # и ни одной вражеской — поправка «карта» только занижала шанс.
        name = "dota_goodguys_tower1_mid"
        started = state(overlay.IN_GAME, 600, own=12, enemy=9)
        started["buildings"] = {"radiant": {name: {"health": 80}}}
        before = self.line(started)
        death = state(overlay.IN_GAME, 613, own=12, enemy=9)
        death["buildings"] = {"radiant": {name: {"health": 0}}}
        self.assertEqual(self.line(death), before)
        self.assertNotIn("карта", self.line(state(overlay.IN_GAME, 660, own=12, enemy=9)))

    def test_roshan_packet_is_deduplicated_and_old_events_do_not_trigger(self):
        self.line(state(overlay.IN_GAME, 600))
        then = state(overlay.IN_GAME, 608)
        then["map"]["game_time"] = 1750
        then["events"] = [{"event_type": "roshan_killed", "game_time": 1748, "killed_by_team": 2}]
        self.assertIn("Рошан", self.line(then))
        later = state(overlay.IN_GAME, 623)
        later["map"]["game_time"] = 1765
        later["events"] = then["events"]
        self.assertNotIn("Рошан", self.line(later))

    def test_missing_score_hides_percentage_and_resets_fight(self):
        self.assertIn("счёт 12:9", self.line(state(overlay.IN_GAME, 600, own=12, enemy=9)))
        packet = state(overlay.IN_GAME, 603, own=12)
        del packet["map"]["dire_score"]
        self.assertIsNone(self.line(packet))
        recovered = self.line(state(overlay.IN_GAME, 606, own=12, enemy=13))
        self.assertIn("счёт 12:13", recovered)
        self.assertNotIn("драка", recovered)

    def test_score_correction_clears_fight(self):
        self.line(state(overlay.IN_GAME, 600, own=12, enemy=9))
        self.assertIn("драка", self.line(state(overlay.IN_GAME, 603, own=15, enemy=9)))
        corrected = self.line(state(overlay.IN_GAME, 606, own=12, enemy=9))
        self.assertNotIn("драка", corrected)
        self.assertNotIn("драка", self.line(state(overlay.IN_GAME, 609, own=13, enemy=9)))

    def test_new_match_forgets_enemies_and_fight(self):
        self.line(state(overlay.HERO_SELECTION))
        self.line(state(overlay.IN_GAME, 600))
        self.line(state(overlay.IN_GAME, 601, own=3))
        text = self.line(state(overlay.HERO_SELECTION, match="8", enemies=("lion",)))
        self.assertIsNone(text)
        self.assertNotIn("драка", self.line(state(overlay.IN_GAME, 602, match="8")))


def tk_available():
    try:
        import tkinter
        tkinter.Tk().destroy()
        return True
    except Exception:  # noqa: BLE001 — нет tkinter или дисплея
        return False


@unittest.skipUnless(tk_available(), "нужен tkinter и дисплей")
class WindowChanceTest(unittest.TestCase):
    def test_row_is_drawn_and_redrawn_on_change(self):
        m = overlay.OverlayModel(config=CONFIG, bench={}, levels={}, item_ru={}, last_goals={}, const=CONST,
                                 draft_data={"heroes": {}}, sample_path=None, winprob_model=MODEL)
        temp = self.enterContext(tempfile.TemporaryDirectory())
        win = overlay.OverlayWindow(m, x=10, y=10, icons=overlay.IconStore(const={}, cache_dir=temp, fetch=lambda u: None),
                                    backdrop="#334455")
        self.addCleanup(win.root.destroy)

        def texts(st):
            m.handle(st)
            win.update(m.frame())
            return [win.canvas.itemcget(i, "text") for i in win.canvas.find_all() if win.canvas.type(i) == "text"]

        shown = texts(complete_draft(overlay.HERO_SELECTION))
        self.assertIn("ШАНС ПОБЕДЫ", shown)
        self.assertIn("%d %%" % round(100 * sig(0.5)), shown)
        self.assertIn("по драфту 5×5", shown)
        texts(state(overlay.IN_GAME, 600))
        height = win._geom[1]
        shown = texts(state(overlay.IN_GAME, 601, own=3))
        self.assertTrue(any(t.startswith("счёт 3:0 · драка 3:0 +") for t in shown), shown)
        self.assertEqual(win._geom[1], height)  # строка той же высоты: окно не прыгает
        full = win.stats["full"]
        texts(state(overlay.IN_GAME, 602, own=3))
        self.assertEqual(win.stats["full"], full)  # шанс не изменился — без полной перерисовки


class FitTest(unittest.TestCase):
    def setUp(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools", "winprob_fit.py")
        spec = importlib.util.spec_from_file_location("winprob_fit", path)
        self.fit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fit)

    def test_solve(self):
        x = self.fit.solve([[4.0, 1.0], [1.0, 3.0]], [1.0, 2.0])
        self.assertAlmostEqual(x[0], 1 / 11)
        self.assertAlmostEqual(x[1], 7 / 11)

    def test_fit_recovers_weights(self):
        rnd = random.Random(1)
        true = [0.3, 1.5, -1.0]
        rows = []
        for _ in range(4000):
            x = [(0, 1.0), (1, rnd.choice((-1.0, 0.0, 1.0))), (2, rnd.choice((-1.0, 0.0, 1.0)))]
            rows.append((x, int(rnd.random() < sig(sum(true[i] * v for i, v in x)))))
        w = self.fit.fit_logistic(rows, 3, 0.0)
        for got, want in zip(w, true):
            self.assertAlmostEqual(got, want, delta=0.15)
        strong = self.fit.fit_logistic(rows, 3, 1000.0)
        self.assertLess(abs(strong[1]), abs(w[1]))  # штраф прижимает веса…
        self.assertAlmostEqual(strong[0], w[0], delta=0.3)  # …но не смещение
        s = self.fit.score(rows, w)
        self.assertLess(s["logloss"], math.log(2))
        self.assertEqual(sum(b[0] for b in s["calibration"]), 4000)


if __name__ == "__main__":
    unittest.main()
