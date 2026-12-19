import json
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from tracker import collect, draft, overlay

BENCH = {"heroes": {"67": {"lh": {"10": [48, 57, 64], "20": [128, 152, 167], "30": [240, 283, 312]},
                           "timing": {"radiance": 18.2}}}}
CONFIG = {"heroes": {"67": {"core": "radiance"}}, "goals": {"deaths_max": 4}}
CONST = {"heroes": {"67": ["Spectre", "/apps/dota2/images/dota_react/heroes/spectre.png"],
                    "18": ["Sven", "/apps/dota2/images/dota_react/heroes/sven.png"],
                    "26": ["Lion", "/apps/dota2/images/dota_react/heroes/lion.png"],
                    "32": ["Riki", "/apps/dota2/images/dota_react/heroes/riki.png"],
                    "2": ["Axe", "/apps/dota2/images/dota_react/heroes/axe.png"]}, "items": {}}
HEROES = {"67": ["Spectre", "spectre"], "18": ["Sven", "sven"], "26": ["Lion", "lion"], "32": ["Riki", "riki"],
          "2": ["Axe", "axe"], "5": ["Crystal Maiden", "crystal_maiden"]}
DRAFT_DATA = {"heroes": HEROES, "pro": {}, "me": {}, "playbook": {}, "cats": {}, "counters": {},
              "core": {"67": {"boots": "power_treads", "core": "radiance", "key_items": []}}}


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
                                      clock=self.clock, const=CONST, draft_data=DRAFT_DATA, sample_path=None)

    def texts(self):
        return [t for t, _ in self.m.frame()["lines"]]

    def test_hidden_without_data_and_when_stale(self):
        self.assertFalse(self.m.frame()["visible"])
        self.m.handle(state(5, 20))
        self.assertTrue(self.m.frame()["visible"])
        self.clock.t += 31  # heartbeat приходит каждые 30 секунд
        self.assertTrue(self.m.frame()["visible"])
        self.clock.t += overlay.STALE_SEC
        self.assertFalse(self.m.frame()["visible"])

    def test_cs_pace_against_pro_median(self):
        self.m.handle(state(10, 50))
        lines = self.m.frame()["lines"]
        self.assertIn(("Крипы 50 / 48 (+2)", overlay.GOOD), lines)
        self.assertFalse(any(t.startswith("К 15:00") for t in self.texts()))

    def test_missing_farm_benchmark_keeps_raw_checkpoints(self):
        self.m.bench = self.m.coach.bench = {}
        self.m.handle(state(10, 45))
        self.assertEqual(self.m.frame()["cs"]["lh"], 45)
        self.assertIsNone(self.m.frame()["cs"]["pace"])
        self.m.handle(state(12, 56, game_state=overlay.POST_GAME))
        self.assertIn("10 мин 45 крипов", self.texts()[-1])

    def test_checkpoints_are_kept_for_heroes_outside_the_old_four(self):
        # Coach знал только HERO_IDS (4 героя): Sven с темпом профи в bench получал в итоге матча «нет данных».
        bench = {"heroes": {"18": {"lh": {"10": [40, 50, 60]}}}}
        m = overlay.OverlayModel(config=CONFIG, bench=bench, levels={18: {"10": 0}}, item_ru={}, last_goals={},
                                 clock=self.clock, const=CONST, draft_data=DRAFT_DATA, sample_path=None)
        sven = lambda minute, lh, gs=overlay.IN_GAME: dict(state(minute, lh, gs), hero={"name": "npc_dota_hero_sven"})  # noqa: E731
        m.handle(sven(10, 44))
        self.assertEqual(m.frame()["cs"]["pace"], 40)
        m.handle(sven(12, 56, overlay.POST_GAME))
        ten = [r for r in m.frame()["end"]["results"] if r["minute"] == 10][0]
        self.assertEqual((ten["last_hits"], ten["target"]), (44, 40))

    def test_no_toast_during_game(self):
        self.m.handle(state(10, 40))
        self.assertFalse(any(t.startswith("»") for t in self.texts()))
        self.assertIsNone(self.m.frame()["toast"])
        self.m.handle(state(11, 44))
        self.assertFalse(any(t.startswith("»") for t in self.texts()))

    def test_core_timer_late_and_done(self):
        self.m.handle(state(15, 70))
        self.assertIn("Radiance через 3:12", self.texts())
        self.m.handle(state(20, 90))
        self.assertIn(("Radiance опоздал на 1:48", overlay.BAD), self.m.frame()["lines"])
        self.m.handle(state(21, 95, items={"slot2": {"name": "item_radiance"}}))
        self.assertIn("Radiance ✓ 21:00", self.texts())

    def test_item_bought_and_later_sold_stays_done_in_stages(self):
        # Матч 08.12: к 45-й минуте Power Treads и Radiance заменены — оверлей писал «Дальше Power Treads · опоздал на 38:00».
        cfg = overlay.load_json(Path(overlay.ROOT, "config.json"))
        m = overlay.OverlayModel(config=cfg, bench=BENCH, levels={}, item_ru={}, last_goals={}, clock=Clock(),
                                 const=CONST, draft_data=DRAFT_DATA, sample_path=None)
        m.handle(state(20, 120, items={"slot0": {"name": "item_power_treads"}, "slot1": {"name": "item_radiance"}}))
        m.handle(state(45, 380, items={"slot0": {"name": "item_travel_boots"}}))
        stage = m.frame()["stage"]
        self.assertNotIn(stage["next"]["key"], ("power_treads", "radiance"))
        self.assertFalse([c["key"] for c in stage["items"] if c["key"] in ("power_treads", "radiance") and not c["done"]])
        m.handle(state(1, 2, match="2"))  # новый матч начинается с пустого списка
        self.assertEqual(m.frame()["stage"]["next"]["key"], "power_treads")

    def test_juggernaut_farming_items_share_one_slot(self):
        cfg = overlay.load_json(Path(overlay.ROOT, "config.json"))
        stages = cfg["heroes"]["8"]["stages"]
        timing = {"bfury": 14, "maelstrom": 12, "manta": 24}
        for farm in ("bfury", "maelstrom", "mjollnir", "gungir"):
            items = {"phase_boots", farm}
            later = overlay.stage_frame(stages, 21, items, timing, {})
            self.assertEqual((later["next"]["key"], later["next"]["status"]), ("manta", "у про к 24:00"))
            self.assertIsNone(overlay.stage_frame(stages, 21, items | {"manta"}, timing, {})["next"])
            early = overlay.stage_frame(stages, 13, items, timing, {})
            self.assertEqual([(c["key"], c["done"]) for c in early["items"]], [("phase_boots", True), (farm, True)])

    def test_load_goal_uses_only_latest_match_for_each_hero(self):
        advice = {"B": {"ok": True, "out": {"goals": [{"actionRu": "Ставь варды"}]}}}
        index = {"players": [{"account_id": 1}]}
        matches = {"matches": [{"id": 1, "hero": 67, "t": 10}, {"id": 2, "hero": 67, "t": 20},
                               {"id": 3, "hero": 8, "t": 15}]}
        ai = {"matches": {"1": advice, "3": advice}}
        with unittest.mock.patch.object(overlay, "load_json", side_effect=[index, matches, ai]):
            self.assertEqual(overlay.load_last_goal(), {8: "Ставь варды"})

    def test_last_game_goal_only_before_first_minute_and_no_tips(self):
        self.m.handle(state(0, 3))
        self.assertIn("Цель на игру: Не умирай", self.texts())
        self.m.handle(state(25, 150, deaths=5, alive=False))
        t = self.texts()
        self.assertIn("Смертей 5 — лимит 4", t)
        self.assertFalse(any(x.startswith("Совет: ") for x in t))
        self.assertFalse(any(x.startswith("Цель") for x in t))

    def test_post_game_summary_then_hide(self):
        self.m.handle(state(10, 50))
        self.m.handle(state(40, 200, game_state=overlay.POST_GAME))
        self.assertTrue(any(t.startswith("Игра окончена") for t in self.texts()))
        self.clock.t += overlay.POST_GAME_SEC - 1
        self.assertTrue(self.m.frame()["visible"])
        self.clock.t += 2
        self.assertFalse(self.m.frame()["visible"])

    def test_publishes_once_when_game_ends(self):
        published = []
        self.m.publisher = published.append
        self.m.handle(state(10, 50, match="9120506981"))
        self.assertEqual([], published)
        self.m.handle(state(40, 200, game_state=overlay.POST_GAME, match="9120506981"))
        self.clock.t += 5
        self.m.handle(state(40, 201, game_state=overlay.POST_GAME, match="9120506981"))
        self.assertEqual(["9120506981"], published)

    def test_no_publish_for_demo_or_empty_match(self):
        published = []
        self.m.publisher = published.append
        for match in ("", "0", "demo"):
            self.m.handle(state(40, 200, game_state=overlay.POST_GAME, match=match))
        demo = state(40, 200, game_state=overlay.POST_GAME, match="77")
        demo["map"]["name"] = "hero_demo_main"
        self.m.handle(demo)
        self.assertEqual([], published)

    def test_publisher_error_does_not_break_overlay(self):
        def boom(match_id):
            raise OSError("нет pythonw")
        self.m.publisher = boom
        with unittest.mock.patch.object(overlay, "LOG_PATH", os.path.join(tempfile.mkdtemp(), "o.log")):
            self.m.handle(state(40, 200, game_state=overlay.POST_GAME, match="5"))
        self.assertTrue(any(t.startswith("Игра окончена") for t in self.texts()))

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
                                      clock=self.clock, const=CONST, draft_data=DRAFT_DATA, sample_path=None)

    def test_hidden_frame_has_all_keys(self):
        f = self.m.frame()
        self.assertEqual(f, overlay.hidden_frame())
        self.assertFalse(f["visible"])

    def test_header_and_cs_block(self):
        self.m.handle(state(10, 50))
        f = self.m.frame()
        self.assertEqual(f["header"], {"hero": "Spectre", "hero_icon": "heroes/spectre", "clock": "10:00"})
        cs = f["cs"]
        self.assertEqual((cs["lh"], cs["pace"], cs["diff"], cs["color"]), (50, 48, 2, overlay.GOOD))
        self.assertNotIn("next", cs)
        self.assertIsNone(f["end"])

    def test_cs_colors_by_gap(self):
        for lh, color in ((48, overlay.GOOD), (40, overlay.WARN), (30, overlay.BAD)):
            self.m.handle(state(10, lh))
            self.assertEqual(self.m.frame()["cs"]["color"], color)

    def test_pre_horn_header_and_no_cs(self):
        self.m.handle(state(0, 0, game_state=overlay.PRE_GAME))
        f = self.m.frame()
        self.assertEqual(f["header"]["clock"], "до горна")
        self.assertIsNone(f["cs"])
        self.assertEqual(f["note"]["kind"], "goal")

    def test_item_states(self):
        self.m.handle(state(15, 70))
        self.assertEqual(self.m.frame()["item"], {"name": "Radiance", "state": "wait", "time": "3:12",
                                                  "pro": "18:12", "color": overlay.TEXT, "icon": "items/radiance"})
        self.m.handle(state(20, 90))
        it = self.m.frame()["item"]
        self.assertEqual((it["state"], it["time"], it["color"]), ("late", "1:48", overlay.BAD))
        self.m.handle(state(21, 95, items={"slot2": {"name": "item_radiance"}}))
        it = self.m.frame()["item"]
        self.assertEqual((it["state"], it["time"], it["color"]), ("done", "21:00", overlay.WARN))

    def test_deaths_block_only_from_limit_and_no_toast(self):
        self.m.handle(state(10, 40, deaths=2))
        f = self.m.frame()
        self.assertIsNone(f["deaths"])
        self.assertIsNone(f["toast"])
        self.assertIsNone(f["note"])
        self.m.handle(state(11, 44, deaths=4))
        self.assertEqual(self.m.frame()["deaths"]["color"], overlay.WARN)
        self.m.handle(state(12, 50, deaths=5))
        self.assertEqual(self.m.frame()["deaths"]["color"], overlay.BAD)

    def test_deaths_hidden_when_zero(self):
        self.m.handle(state(5, 20))
        self.assertIsNone(self.m.frame()["deaths"])

    def test_end_frame_keeps_missed_checkpoints_unknown(self):
        self.m.handle(state(10, 50))
        self.m.handle(state(21, 150))
        self.m.handle(state(30, 200))
        self.m.handle(state(40, 210, game_state=overlay.POST_GAME))
        f = self.m.frame()
        self.assertIsNone(f["cs"])
        res = {r["minute"]: r for r in f["end"]["results"]}
        self.assertEqual(res[10], {"minute": 10, "last_hits": 50, "target": 48, "color": overlay.GOOD})
        self.assertEqual(res[30], {"minute": 30, "last_hits": 200, "target": 240, "color": overlay.BAD})
        self.assertEqual(set(self.m.coach.checkpoint_results), {10, 30})
        self.assertIn("20 мин нет данных", f["lines"][1][0])

    def test_lines_match_structure(self):
        self.m.handle(state(10, 50, deaths=1))
        f = self.m.frame()
        self.assertEqual(f["lines"], overlay.frame_lines(f))
        self.assertEqual(f["lines"][0], ("Spectre · 10:00", overlay.MUTED))


def draft_state(gs, enemy_picks, team="radiant", hero="spectre", match="9"):
    st = state(0, game_state=gs, match=match)
    st["hero"]["name"] = "npc_dota_hero_" + hero if hero else ""
    st["player"]["team_name"] = team
    enemy_team = {"home_team": False}
    for i, p in enumerate(enemy_picks):
        enemy_team.update(p if isinstance(p, dict) else {"pick%d_class" % i: p, "pick%d_id" % i: 0})
    st["draft"] = {"activeteam": 2, "pick": True, "team2": {"home_team": True, "pick0_id": 67,
                                                            "pick0_class": "npc_dota_hero_spectre"},
                   "team3": enemy_team}
    if team == "dire":
        st["draft"]["team2"], st["draft"]["team3"] = st["draft"]["team3"], st["draft"]["team2"]
    return st


class DraftPanelTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.sample = os.path.join(self.dir.name, "cache", "gsi_draft_sample.json")
        config = dict(CONFIG, overlay={"capture_debug": True})
        self.m = overlay.OverlayModel(config=config, bench=BENCH, levels={67: {"10": 0, "20": 0, "30": 0}},
                                      item_ru={"radiance": "Radiance"}, last_goals={67: "Не умирай"},
                                      clock=self.clock, const=CONST, draft_data=DRAFT_DATA, sample_path=self.sample)
        self.heroes = self.m.heroes

    def test_enemy_picks_by_class_and_by_id(self):
        st = draft_state(overlay.HERO_SELECTION, ["npc_dota_hero_sven", "lion", {"pick2_id": 32}])
        self.assertEqual(overlay.enemy_picks(st, self.heroes), ("dire", {0: "sven", 1: "lion", 2: "riki"}))

    def test_enemy_picks_dire_side(self):
        st = draft_state(overlay.HERO_SELECTION, ["sven"], team="dire")
        # свои пики радиант-блок: мы dire, значит враг — team2 (здесь это блок с sven после обмена)
        self.assertEqual(overlay.enemy_picks(st, self.heroes), ("radiant", {0: "sven"}))
        self.assertEqual(overlay.enemy_picks({**st, "player": {"team_name": "radiant"}}, self.heroes),
                         ("dire", {0: "spectre"}))

    def test_enemy_picks_own_team_from_hero_when_team_name_missing(self):
        st = draft_state(overlay.HERO_SELECTION, ["sven"])
        del st["player"]["team_name"]
        self.assertEqual(overlay.enemy_picks(st, self.heroes, own_key="spectre"), ("dire", {0: "sven"}))
        self.assertEqual(overlay.enemy_picks(st, self.heroes), (None, {}))

    def test_enemy_picks_defensive(self):
        for bad in (None, [], "x", {"team2": 5, "team3": None}, {"team3": {"pick0_class": 7, "pick1_id": "abc",
                                                                          "pick2_class": "", "pick2_id": 0,
                                                                          "pick3_class": "../x y"}}):
            st = {"player": {"team_name": "radiant"}, "draft": bad}
            self.assertEqual(overlay.enemy_picks(st, self.heroes), ("dire", {}))

    def test_frame_with_enemies_has_icons_and_three_tips(self):
        self.m.handle(draft_state(overlay.STRATEGY_TIME, ["sven", "lion", "riki"]))
        f = self.m.frame()
        self.assertTrue(f["visible"])
        self.assertEqual(f["header"]["clock"], "стратегия")
        d = f["draft"]
        self.assertTrue(d["known"])
        self.assertEqual([e["icon"] for e in d["enemies"]], ["heroes/sven", "heroes/lion", "heroes/riki"])
        self.assertEqual([e["name"] for e in d["enemies"]], ["Sven", "Lion", "Riki"])
        self.assertEqual(len(d["tips"]), 3)
        self.assertIsNone(f["note"])  # цель на игру заменена советами
        self.assertIn(("ВРАГИ 3/5 · Sven, Lion, Riki", overlay.MUTED), f["lines"])

    def test_frame_without_enemy_data_shows_goal_and_muted_line(self):
        st = state(0, game_state=overlay.HERO_SELECTION)
        self.m.handle(st)
        f = self.m.frame()
        self.assertEqual(f["header"]["clock"], "выбор героев")
        self.assertEqual(f["draft"], {"known": False, "source": "screen", "status": overlay.no_draft_text(), "pick": None, "threat": None,
                                      "tips": [], "enemies": []})
        self.assertEqual(f["note"]["text"], "Не умирай")
        self.assertIn((overlay.no_draft_text(), overlay.MUTED), f["lines"])

    def test_panel_stays_in_pre_game_and_goes_with_horn(self):
        self.m.handle(draft_state(overlay.PRE_GAME, ["sven"]))
        self.assertTrue(self.m.frame()["draft"]["known"])
        self.m.handle(state(1, 3, game_state=overlay.IN_GAME))
        self.assertIsNone(self.m.frame()["draft"])

    def test_unknown_own_hero_in_hero_selection(self):
        self.m.handle(draft_state(overlay.HERO_SELECTION, ["sven", "lion"], hero=None))
        f = self.m.frame()
        self.assertEqual((f["header"]["hero"], f["header"]["hero_icon"]), ("Dota", None))
        self.assertEqual(len(f["draft"]["tips"]), 3)

    def test_hero_outside_hardcoded_list_gets_name_and_icon_from_const(self):
        st = state(10, 30)
        st["hero"]["name"] = "npc_dota_hero_axe"
        self.m.handle(st)
        h = self.m.frame()["header"]
        self.assertEqual((h["hero"], h["hero_icon"]), ("Axe", "heroes/axe"))
        st["hero"]["name"] = "npc_dota_hero_nobody"
        self.m.handle(st)
        h = self.m.frame()["header"]
        self.assertEqual((h["hero"], h["hero_icon"]), ("Nobody", None))

    def test_missing_draft_data_still_shows_enemies(self):
        m = overlay.OverlayModel(config=CONFIG, bench=BENCH, item_ru={}, last_goals={}, clock=self.clock,
                                 const=CONST, draft_data={}, sample_path=None)
        m.handle(draft_state(overlay.STRATEGY_TIME, ["sven"]))
        d = m.frame()["draft"]
        self.assertEqual((d["known"], d["tips"]), (True, []))

    def test_sample_written_once_per_match_and_overwritten_when_draft_appears(self):
        self.m.handle(state(0, game_state=overlay.HERO_SELECTION, match="1"))
        with open(self.sample, encoding="utf-8") as fh:
            self.assertNotIn("draft", json.load(fh))
        os.remove(self.sample)
        self.m.handle(state(0, game_state=overlay.HERO_SELECTION, match="1"))
        self.assertFalse(os.path.exists(self.sample))  # повторно в том же матче без draft — не пишем
        self.m.handle(draft_state(overlay.STRATEGY_TIME, ["sven"], match="1"))
        with open(self.sample, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["draft"]["team3"]["pick0_class"], "sven")
        os.remove(self.sample)
        self.m.handle(draft_state(overlay.STRATEGY_TIME, ["lion"], match="1"))
        self.assertFalse(os.path.exists(self.sample))
        self.m.handle(draft_state(overlay.HERO_SELECTION, ["lion"], match="2"))  # новый матч
        self.assertTrue(os.path.exists(self.sample))

    def test_sample_requires_debug_and_retries_failed_write(self):
        st = draft_state(overlay.HERO_SELECTION, ["sven"])
        disabled = overlay.OverlayModel(config=CONFIG, bench=BENCH, levels={}, sample_path=self.sample)
        disabled.handle(st)
        self.assertFalse(os.path.exists(self.sample))
        with unittest.mock.patch.object(overlay.os, "replace", side_effect=OSError("файл занят")):
            self.m.handle(st)
        self.assertFalse(os.path.exists(self.sample))
        self.m.handle(st)
        with open(self.sample, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["draft"], st["draft"])

    def test_sample_not_written_in_game_and_size_capped(self):
        self.m.handle(state(5, 20, match="3"))
        self.assertFalse(os.path.exists(self.sample))
        big = draft_state(overlay.HERO_SELECTION, ["sven"], match="4")
        big["junk"] = "я" * (overlay.SAMPLE_MAX * 2)
        self.m.handle(big)
        self.assertLessEqual(os.path.getsize(self.sample), overlay.SAMPLE_MAX)
        with open(self.sample, encoding="utf-8") as fh:
            self.assertTrue(json.load(fh)["truncated"])


class FakeScreenDraft:
    def __init__(self, radiant=None, dire=None):
        self.data = {"slots": {"radiant": dict(enumerate(radiant or [])), "dire": dict(enumerate(dire or []))}}
        self.data["confirmed_slots"] = self.data["slots"]  # по умолчанию всё прочитанное уже подтверждено
        self.started = []
        self.stopped = 0
        self.finished = 0
        self.resets = []

    def start(self, match_id=None, own_team=None, *, pregame=False, deadline=None, own_hero=None):
        self.started.append((match_id, own_team))
        self.own_hero = own_hero
        self.extended = getattr(self, "extended", 0) + int(pregame)

    def stop(self):
        self.stopped += 1

    def finish(self):
        self.finished += 1

    def reset(self, match_id=None):
        self.resets.append(match_id)

    def picks(self):
        return self.data


class ScreenDraftPanelTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.screen = FakeScreenDraft(dire=["sven", "lion", "riki"])

    def model(self):
        return overlay.OverlayModel(config=CONFIG, bench=BENCH, levels={}, item_ru={}, last_goals={},
                                    clock=self.clock, const=CONST, draft_data=DRAFT_DATA, sample_path=None,
                                    screen_draft=self.screen)

    def test_hero_demo_never_captures_or_shows_enemies(self):
        # 05.12: в демо героя пустые слоты верхней полосы распознавались как Ogre Magi / Razor / Spirit Breaker
        m = self.model()
        st = state(0, game_state=overlay.HERO_SELECTION, match="0")
        st["player"]["team_name"] = "radiant"
        st["map"].update(name="hero_demo_frostivus", customgamename="D:\\dota 2 beta\\game\\dota_addons\\hero_demo")
        m.handle(st)
        self.assertEqual(self.screen.started, [])
        self.assertEqual(m.frame()["draft"] and m.frame()["draft"].get("enemies") or [], [])
        st2 = state(0, game_state=overlay.IN_GAME, match="0")
        st2["player"]["team_name"] = "radiant"
        st2["map"].update(name="hero_demo_frostivus")
        m.handle(st2)
        self.assertEqual(self.screen.started, [])

    def test_pregame_extends_capture_and_horn_finishes_it(self):
        m = self.model()
        for gs in (overlay.HERO_SELECTION, overlay.PRE_GAME):
            st = state(-1 if gs == overlay.PRE_GAME else 0, game_state=gs, match="5")
            st["player"]["team_name"] = "dire"
            m.handle(st)
        self.assertEqual(self.screen.extended, 1)
        self.assertEqual(len(self.screen.started), 2)
        self.assertEqual(self.screen.finished, 0)
        st = state(0, game_state=overlay.IN_GAME, match="5")
        st["player"]["team_name"] = "dire"
        m.handle(st)
        self.assertEqual(self.screen.finished, 1)

    def test_enemy_portrait_covered_by_an_in_frame_overlay_is_named(self):
        # 09.12: счётчик RTSS поверх полосы героев — игрок должен понять, почему врагов меньше пяти.
        self.screen.data["occluded"] = {"radiant": [], "dire": [3, 4]}
        m = self.model()
        m.handle(draft_state(overlay.STRATEGY_TIME, [], hero="spectre"))
        self.assertEqual(self.screen.own_hero, "spectre")  # свой герой сужает кандидатов закрытых слотов врага
        self.assertIn(("ВРАГИ 3/5 · портрет закрыт оверлеем · Sven, Lion, Riki", overlay.MUTED), m.frame()["lines"])
        self.screen.data["occluded"] = {"radiant": [4], "dire": []}  # закрыт свой слот — врагам это не мешает
        m.handle(draft_state(overlay.STRATEGY_TIME, [], hero="spectre"))
        self.assertIn(("ВРАГИ 3/5 · Sven, Lion, Riki", overlay.MUTED), m.frame()["lines"])

    def test_demo_map_detection(self):
        self.assertTrue(overlay.is_demo_map({"name": "hero_demo_frostivus"}))
        self.assertTrue(overlay.is_demo_map({"name": "start", "customgamename": "x\\dota_addons\\arcade"}))
        self.assertFalse(overlay.is_demo_map({"name": "start", "customgamename": ""}))
        self.assertFalse(overlay.is_demo_map({}))

    def test_gsi_fills_its_slots_and_full_draft_stops_capture(self):
        self.screen.data["slots"]["dire"] = {0: "riki", 2: "axe", 4: "sven"}
        m = self.model()
        m.handle(draft_state(overlay.HERO_SELECTION, [{"pick2_class": "lion"}]))
        d = m.frame()["draft"]
        self.assertEqual(d["source"], "gsi")
        self.assertEqual([e["icon"] for e in d["enemies"]], ["heroes/riki", "heroes/lion", "heroes/sven"])
        self.assertEqual(len(self.screen.started), 1)
        full = draft_state(overlay.STRATEGY_TIME, ["sven", "lion", "riki", "axe", "juggernaut"])
        m.handle(full)
        self.assertEqual((len(self.screen.started), self.screen.finished), (2, 0))
        final = dict(full, draft={**full["draft"], "team2": {
            "pick%d_class" % i: key for i, key in enumerate(("spectre", "ursa", "tidehunter", "bane", "enigma"))
        }})
        m.handle(final)
        m.handle(final)
        self.assertEqual(len(m.frame()["draft"]["enemies"]), 5)
        self.assertEqual((len(self.screen.started), self.screen.finished), (2, 1))

    def test_hero_read_from_a_single_shot_is_not_shown(self):
        # lesha-pc, 08.12: кадр сразу после разворачивания Dota прочитался как Ogre Magi и Venomancer.
        self.screen.data["confirmed_slots"] = {"radiant": {}, "dire": {}}
        self.screen.data["slots"]["dire"] = {1: "ogre_magi", 3: "venomancer"}
        m = self.model()
        m.handle(draft_state(overlay.STRATEGY_TIME, []))
        frame = m.frame()
        self.assertEqual(frame["draft"]["enemies"], [])
        self.assertIn("Пики врагов 0/5", " ".join(text for text, _ in frame["lines"]))
        self.screen.data["confirmed_slots"] = {"radiant": {}, "dire": {1: "lion"}}  # второй снимок подтвердил героя
        m.handle(draft_state(overlay.STRATEGY_TIME, []))
        self.assertEqual([e["icon"] for e in m.frame()["draft"]["enemies"]], ["heroes/lion"])

    def test_screen_does_not_duplicate_hero_known_from_gsi(self):
        self.screen.data["slots"]["dire"] = {0: "lion"}  # снимок увидел того же героя в другом слоте
        m = self.model()
        m.handle(draft_state(overlay.HERO_SELECTION, [{"pick2_class": "lion"}]))
        self.assertEqual([e["icon"] for e in m.frame()["draft"]["enemies"]], ["heroes/lion"])

    def test_three_screen_enemies_already_produce_three_tips(self):
        m = self.model()
        st = state(0, game_state=overlay.HERO_SELECTION)
        st["player"]["team_name"] = "radiant"
        m.handle(st)
        d = m.frame()["draft"]
        self.assertEqual(d["source"], "screen")
        self.assertEqual([e["name"] for e in d["enemies"]], ["Sven", "Lion", "Riki"])
        self.assertEqual(len(d["tips"]), 3)

    def test_capture_lifecycle_and_early_game_panel(self):
        m = self.model()
        st = state(0, game_state=overlay.STRATEGY_TIME, match="10")
        st["player"]["team_name"] = "radiant"
        m.handle(st)
        self.assertEqual(self.screen.resets, ["10"])
        self.assertEqual(self.screen.started, [("10", "radiant")])
        self.assertEqual(m.frame()["draft"]["source"], "screen")
        m.handle(state(0.5, game_state=overlay.IN_GAME, match="10"))  # герой под управлением — съёмка закрыта
        self.assertEqual(self.screen.finished, 1)
        self.assertEqual(m.frame()["draft"]["source"], "screen")  # уже распознанное ещё видно до 2:00
        m.handle(state(2, game_state=overlay.IN_GAME, match="10"))
        self.assertIsNone(m.frame()["draft"])

    def test_capture_only_in_draft_and_strategy_never_with_hero_in_control(self):
        # Снимок экрана фризил Доту (замер 05.12): до горна — только ограниченный extend(), с горна не снимаем
        m = self.model()
        for gs, minute in ((overlay.HERO_SELECTION, 0), (overlay.STRATEGY_TIME, 0), (overlay.PRE_GAME, -1),
                           (overlay.IN_GAME, 0.5)):
            m.handle(state(minute, game_state=gs, match="20"))
        self.assertEqual(len(self.screen.started), 3)  # выбор, стратегия, до горна (extend ограничивает снимки)
        for minute in (1, 1.1, 5, 30):
            m.handle(state(minute, game_state=overlay.IN_GAME, match="20"))
        m.handle(state(30, game_state=overlay.PRE_GAME, match="20"))  # странный откат состояния — всё равно нет
        m.handle(state(40, game_state=overlay.POST_GAME, match="20"))
        self.assertEqual(len(self.screen.started), 3)
        self.assertEqual(self.screen.finished, 1)  # finish один раз, а не на каждый пакет
        m.handle(state(0, game_state=overlay.HERO_SELECTION, match="21"))  # новый матч — снова можно
        self.assertEqual(self.screen.started[-1][0], "21")

    def test_pregame_without_clock_waits_for_fresh_countdown(self):
        m = self.model()
        unknown = state(0, game_state=overlay.PRE_GAME, match="20")
        unknown["map"].pop("clock_time")
        m.handle(unknown)
        self.assertFalse(self.screen.started)
        self.assertEqual(self.screen.finished, 0)
        m.handle(state(-1, game_state=overlay.PRE_GAME, match="20"))
        self.assertEqual(len(self.screen.started), 1)

    def test_delayed_draft_packet_does_not_reopen_capture(self):
        model = self.model()
        current = state(1, game_state=overlay.IN_GAME, match="20")
        current["provider"] = {"timestamp": 100}
        model.handle(current)
        old = state(0, game_state=overlay.HERO_SELECTION, match="19")
        old["provider"] = {"timestamp": 99}
        model.handle(old)
        ambiguous = state(0, game_state=overlay.HERO_SELECTION, match="20")
        model.handle(ambiguous)
        self.assertEqual(self.screen.started, [])
        self.assertEqual(model.match_id, "20")

    def test_capture_reopens_on_new_draft_with_same_or_empty_matchid(self):
        for mid in ("0", ""):
            self.screen = FakeScreenDraft(dire=["sven"])
            m = self.model()
            m.handle(state(0, game_state=overlay.HERO_SELECTION, match=mid))
            m.handle(state(2, game_state=overlay.IN_GAME, match=mid))
            m.handle(state(30, game_state=overlay.POST_GAME, match=mid))
            self.assertEqual(self.screen.finished, 1)
            before = len(self.screen.started)
            m.handle(state(0, game_state=overlay.HERO_SELECTION, match=mid))  # следующая игра с тем же id
            self.assertEqual(len(self.screen.started), before + 1, mid)
            self.assertEqual(self.screen.resets[-1] or "", mid)

    def test_zero_id_draft_after_abandoned_game_reopens_capture(self):
        m = self.model()
        m.handle(state(0, game_state=overlay.HERO_SELECTION, match="11"))
        m.handle(state(5, game_state=overlay.IN_GAME, match="11"))  # вышел из игры: POST_GAME не пришёл
        before = len(self.screen.started)
        m.handle(state(0, game_state=overlay.HERO_SELECTION, match="0"))  # следующий драфт, ID ещё нет
        self.assertEqual(len(self.screen.started), before + 1)
        self.assertEqual(self.screen.resets, ["11", "0"])

    def test_failed_packet_does_not_mute_identical_next_one(self):
        m = self.model()
        st = state(0, game_state=overlay.HERO_SELECTION, match="30")
        with tempfile.TemporaryDirectory() as d, \
                unittest.mock.patch.object(overlay, "LOG_PATH", os.path.join(d, "overlay.log")), \
                unittest.mock.patch.object(m.coach, "handle", side_effect=RuntimeError("кривой пакет")):
            m.handle(st)  # ошибка пишется во временный лог, а не в настоящий .cache/overlay.log
        self.assertIsNone(m.state)
        m.handle(st)
        self.assertIs(m.state, st)


class SelfUpdateTest(unittest.TestCase):
    def test_stale_match_does_not_allow_reload(self):
        clock = Clock()
        model = overlay.OverlayModel(clock=clock, sample_path=None, levels={})
        self.assertTrue(model.idle())
        model.handle(state(8))
        clock.t += overlay.STALE_SEC + 1
        self.assertFalse(model.frame()["visible"])
        self.assertFalse(model.idle())
        model.handle(state(20, game_state=overlay.POST_GAME))
        self.assertFalse(model.idle())
        clock.t += overlay.POST_GAME_SEC
        self.assertTrue(model.idle())

    def test_abandoned_match_allows_reload(self):
        """Матч брошен без экрана итогов: в меню Dota шлёт пакеты без map, а закрытая Dota молчит."""
        clock = Clock()
        model = overlay.OverlayModel(clock=clock, sample_path=None, levels={})
        model.handle(state(8))
        self.assertFalse(model.idle())
        model.handle({"provider": {"name": "Dota 2"}, "player": {}})  # главное меню
        self.assertTrue(model.idle())
        model.handle(state(1, match="2"))  # новая игра — снова занят
        self.assertFalse(model.idle())
        clock.t += overlay.IDLE_AFTER_SEC - 1
        self.assertFalse(model.idle())
        clock.t += 1
        self.assertTrue(model.idle())

    def test_failed_exec_leaves_gsi_and_capture_running(self):
        window = overlay.OverlayWindow.__new__(overlay.OverlayWindow)
        screen = FakeScreenDraft()
        window.model = overlay.OverlayModel(config=CONFIG, bench=BENCH, levels={}, screen_draft=screen)
        window.server = unittest.mock.Mock()
        with unittest.mock.patch.object(overlay.os, "execv", side_effect=OSError("сбой запуска")):
            with self.assertRaises(OSError):
                window.restart()
        self.assertEqual(screen.stopped, 0)
        self.assertEqual(window.server.mock_calls, [])

    def test_data_snapshot_rejects_corruption_and_mid_read_updates(self):
        # данные игрока (index, p<id>, ai) в открытом репозитории не лежат: копия общих файлов + синтетический игрок
        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp_root:
            root = Path(tmp_root)
            data = root / "docs" / "data"
            data.mkdir(parents=True)
            (root / "config.json").write_bytes((repo / "config.json").read_bytes())
            for name in ("const", "bench", "draft"):
                (data / (name + ".json")).write_bytes((repo / "docs" / "data" / (name + ".json")).read_bytes())
            (data / "index.json").write_text('{"players":[{"account_id":7,"name":"X"}]}', encoding="utf-8")
            (data / "p7.json").write_text('{"heroes":{},"matches":[]}', encoding="utf-8")
            (data / "ai.json").write_text('{"matches":{}}', encoding="utf-8")
            self.check_data_snapshot(overlay.watched_data(root))
            (data / "p7.json").write_text('{"heroes":{}}', encoding="utf-8")  # снимок игрока без матчей не годен
            self.assertFalse(overlay.data_ready(overlay.watched_data(root)))

    def check_data_snapshot(self, baseline):
        self.assertTrue(overlay.data_ready(baseline))
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "ai.json"
            copy.write_text("{}", encoding="utf-8")
            data = {path if path.name != "ai.json" else copy: stamp for path, stamp in baseline.items()}
            data[copy] = copy.stat().st_mtime_ns
            self.assertFalse(overlay.data_ready(data))
            copy.write_text('{"matches":{}}', encoding="utf-8")
            data[copy] = copy.stat().st_mtime_ns
            self.assertTrue(overlay.data_ready(data))
            copy.write_text("{", encoding="utf-8")
            self.assertFalse(overlay.data_ready(data))

    def test_restart_only_when_changed_and_hidden(self):
        old = {name: 1.0 for name in overlay.WATCHED_FILES}
        new = {**old, "coach.py": 2.0}
        self.assertTrue(overlay.should_restart(old, new, idle=True))
        self.assertFalse(overlay.should_restart(old, new, idle=False))  # в игре не перезапускаем
        self.assertFalse(overlay.should_restart(old, dict(old), idle=True))
        self.assertFalse(overlay.should_restart(old, dict(old), idle=False))

    def test_deleted_or_new_file_counts_as_change(self):
        old = {name: 1.0 for name in overlay.WATCHED_FILES}
        self.assertTrue(overlay.should_restart(old, {**old, "rules.py": None}, True))
        self.assertIn("draft.py", old)
        self.assertIn("icons.py", old)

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


class TopCellsTest(unittest.TestCase):
    """Верхний ряд панели: два главных числа рядом."""

    def frame(self, **parts):
        return {**overlay.hidden_frame(), "visible": True, **parts}

    def test_match_shows_creeps_against_pro_pace_and_win_chance(self):
        f = self.frame(cs={"lh": 191, "pace": 184, "diff": 7, "color": overlay.GOOD, "gold": None},
                       chance={"pct": 58, "basis": "счёт 26:24", "event": None, "fight": None})
        creeps, chance = overlay.top_cells(f)
        self.assertEqual((creeps["label"], creeps["value"], creeps["tail"], creeps["sub"], creeps["color"]),
                         ("КРИПЫ / ПРОФИ", "191", " / 184", "запас 7", overlay.GOOD))
        self.assertEqual((chance["label"], chance["value"], chance["sub"]), ("ШАНС ПОБЕДЫ", "58 %", "счёт 26:24"))
        # имена живых текстов те же, что отдаёт live_texts: окно меняет их без перерисовки
        self.assertLessEqual(set(creeps["live"].values()), set(overlay.live_texts(f)))

    def test_creeps_without_pace_have_no_tail(self):
        cells = overlay.top_cells(self.frame(cs={"lh": 12, "pace": None, "diff": None, "color": overlay.TEXT}))
        self.assertEqual([(c["label"], c["value"], c.get("tail")) for c in cells], [("КРИПЫ", "12", None)])

    def test_draft_shows_chance_and_enemy_count(self):
        draft_part = {"known": True, "enemies": [{"name": "Sven", "icon": "heroes/sven"}] * 5}
        cells = overlay.top_cells(self.frame(draft=draft_part, chance={"pct": 67, "basis": "по драфту 5×5", "fight": None}))
        self.assertEqual([(c["label"], c["value"], c["sub"]) for c in cells],
                         [("ШАНС ПОБЕДЫ", "67 %", "по драфту 5×5"), ("ВРАГИ", "5 из 5", "все на виду")])
        # без шанса число врагов остаётся подписью над портретами, ячеек нет
        self.assertEqual(overlay.top_cells(self.frame(draft=draft_part)), [])

    def test_unknown_chance_is_a_dash(self):
        cells = overlay.top_cells(self.frame(chance={"pct": None, "basis": "Ожидаем счёт обеих команд", "fight": None}))
        self.assertEqual(cells[0]["value"], "—")


class NoIcons:
    """Набор иконок без файлов и сети: панель обязана читаться и без картинок."""
    version = 0
    pending = ()

    def path(self, key):
        return None


class WindowDrawTest(unittest.TestCase):
    """Настоящее окно Tk: всё нарисованное лежит внутри панели, живые тексты меняются без перерисовки."""

    SCALES = (10, 12, 16)

    def window(self, font):
        try:
            win = overlay.OverlayWindow(overlay.OverlayModel(config=CONFIG, bench=BENCH, const=CONST), x=0, y=0,
                                        font_size=font, icons=NoIcons())
        except Exception as exc:  # noqa: BLE001 — нет дисплея или Tk: проверять нечем
            self.skipTest("нет Tk: %s" % exc)
        self.addCleanup(win.root.destroy)
        return win

    def frames(self):
        stage = {"n": 2, "of": 3, "span": "18–30 мин", "mode": "пассивно", "mode_color": overlay.GOOD,
                 "goal": "Иллюзии Манты фармят линии, сам — безопасные леса; в драку после контроля врага",
                 "items": [{"key": "manta", "name": "Manta Style", "icon": "items/manta", "done": True},
                           {"key": "black_king_bar", "name": "Black King Bar", "icon": "items/black_king_bar",
                            "done": False}],
                 "next": {"key": "black_king_bar", "name": "Black King Bar", "icon": "items/black_king_bar",
                          "status": "у про к 36:36", "color": overlay.TEXT}}
        enemies = [{"name": n, "icon": "heroes/" + n.lower()} for n in ("Sven", "Lion", "Riki", "Axe", "Outworld Devourer")]
        tips = ["Skadi (лечение) против Oracle и Outworld Devourer, потом Butterfly", "Фарм до Radiance",
                "Haunt — когда враги прожали станы и ушли в драку без выкупа"]
        base = {**overlay.hidden_frame(), "visible": True}
        head = {"hero": "Spectre", "hero_icon": "heroes/spectre", "clock": "25:00"}
        cs = {"lh": 191, "pace": 184, "diff": 7, "color": overlay.GOOD, "gold": {"farm": 219, "kill": 119}}
        yield "матч", {**base, "header": head, "cs": cs, "stage": stage,
                       "item": {"name": "Radiance", "icon": "items/radiance", "state": "late", "time": "6:48",
                                "pro": "18:12", "color": overlay.WARN},
                       "deaths": {"count": 5, "limit": 4, "color": overlay.BAD},
                       "chance": {"pct": 58, "basis": "счёт 26:24", "event": ("драка 3:1", 8), "fight": None},
                       "toast": "Нет выкупа: не хватает 42 золота"}
        yield "матч без темпа", {**base, "header": head, "cs": {"lh": 3, "pace": None, "diff": None,
                                                                 "color": overlay.TEXT, "gold": None},
                                 "chance": {"pct": None, "basis": "Ожидаем счёт обеих команд", "fight": None},
                                 "stage": dict(stage, goal=None, items=[], next=None)}
        yield "выбор героев", {**base, "header": dict(head, clock="выбор героев"),
                               "draft": {"known": True, "source": "экран", "status": "ВРАГИ 3/5", "enemies": enemies[:3],
                                         "pick": "Бери Legion Commander или Juggernaut",
                                         "threat": "Главная угроза — Outworld Devourer (у тебя 1 из 4)", "tips": tips}}
        yield "стратегия", {**base, "header": dict(head, clock="стратегия"),
                            "chance": {"pct": 67, "basis": "по драфту 5×5", "fight": None},
                            "draft": {"known": True, "source": "экран", "status": "ВРАГИ 5/5", "enemies": enemies,
                                      "pick": None, "threat": None, "tips": tips}}
        yield "до горна", {**base, "header": dict(head, clock="до горна"),
                           "note": {"kind": "goal", "label": "Цель на игру",
                                    "text": "До 30‑й минуты держи ритм: после каждой волны сразу переходи к следующему лагерю."},
                           "draft": {"known": False, "source": None, "status": overlay.no_draft_text(), "enemies": [],
                                     "pick": None, "threat": None, "tips": []}}
        yield "конец", {**base, "header": dict(head, clock="45:17"),
                        "end": {"results": [{"minute": 10, "last_hits": 53, "target": 48, "color": overlay.GOOD},
                                            {"minute": 20, "last_hits": 129, "target": 128, "color": overlay.GOOD},
                                            {"minute": 30, "last_hits": None, "target": 240, "color": overlay.MUTED}]}}

    def test_everything_stays_inside_the_panel(self):
        for font in self.SCALES:
            win = self.window(font)
            for name, f in self.frames():
                with self.subTest(font=font, frame=name):
                    win.draw(f)
                    c = win.canvas
                    width, height = int(c.cget("width")), int(c.cget("height"))
                    self.assertEqual(width, win.width)
                    edge = round(8 * win.scale)
                    for item in c.find_all():
                        if "panel" in c.gettags(item):
                            continue
                        x0, y0, x1, y1 = c.bbox(item)
                        what = c.type(item) + " " + (c.itemcget(item, "text") if c.type(item) == "text" else "")
                        self.assertGreaterEqual(x0, edge, what)
                        self.assertLessEqual(x1, width - edge, what)
                        self.assertGreaterEqual(y0, edge, what)
                        self.assertLessEqual(y1, height - edge, what)
                    self.assertGreaterEqual(set(win._live), set(overlay.live_texts(f)), "живые тексты без объекта на холсте")

    def test_texts_do_not_run_into_each_other(self):
        """Тексты одной панели не накладываются: перенос длинной строки сдвигает всё, что ниже."""
        for font in self.SCALES:
            win = self.window(font)
            for name, f in self.frames():
                with self.subTest(font=font, frame=name):
                    win.draw(f)
                    c = win.canvas
                    boxes = [(c.bbox(i), c.itemcget(i, "text")) for i in c.find_all() if c.type(i) == "text"]
                    for n, (a, ta) in enumerate(boxes):
                        for b, tb in boxes[n + 1:]:
                            overlap = min(a[2], b[2]) - max(a[0], b[0]) > 3 and min(a[3], b[3]) - max(a[1], b[1]) > 2
                            self.assertFalse(overlap, "«%s» и «%s»" % (ta, tb))

    def test_live_numbers_change_without_redraw(self):
        win = self.window(12)
        first = dict(self.frames())["матч"]
        win.update(first)
        later = {**first, "header": dict(first["header"], clock="25:01"),
                 "cs": dict(first["cs"], lh=1024, diff=-3, color=overlay.BAD),
                 "stage": dict(first["stage"], next=dict(first["stage"]["next"], status="опоздал на 0:10",
                                                         color=overlay.WARN))}
        win.update(later)
        self.assertEqual((win.stats["full"], win.stats["patch"]), (1, 1))
        c = win.canvas
        self.assertEqual(c.itemcget(win._live["cs_now"], "text"), "1024")
        self.assertEqual(c.itemcget(win._live["cs_sub"], "text"), "не хватает 3")
        self.assertEqual(c.itemcget(win._live["cs_sub"], "fill"), overlay.COLORS[overlay.BAD])
        # « / темп» переехал за число, а не наложился на него
        self.assertGreaterEqual(c.bbox(win._live["cs_pace"])[0], c.bbox(win._live["cs_now"])[2] - 2)
        self.assertEqual(c.itemcget(win._live["stage_next"], "text"), "опоздал на 0:10")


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


class AlertTest(unittest.TestCase):
    CARRY = {"lane_role": 1}

    def test_buyback_missing_after_25(self):
        self.assertEqual(overlay.alert_text(30, {"buyback_cost": 2000}, {"gold": 1500}, self.CARRY),
                         "Нет выкупа: не хватает 500 золота")
        self.assertIsNone(overlay.alert_text(30, {"buyback_cost": 2000}, {"gold": 2500}, {}))
        self.assertIsNone(overlay.alert_text(20, {"buyback_cost": 2000}, {"gold": 100}, {}))

    def test_stack_reminder_only_for_carry_in_window(self):
        self.assertEqual(overlay.alert_text(5 + 48 / 60, {}, {}, self.CARRY), "Стак лагеря через 5 с")
        self.assertEqual(overlay.alert_text(5 + 54 / 60, {}, {}, self.CARRY), "Стакай лагерь сейчас")
        self.assertIsNone(overlay.alert_text(5 + 20 / 60, {}, {}, self.CARRY))
        self.assertIsNone(overlay.alert_text(5 + 48 / 60, {}, {}, {"lane_role": 3}))
        self.assertIsNone(overlay.alert_text(25 + 48 / 60, {}, {}, self.CARRY))
        self.assertIsNone(overlay.alert_text(5 + 48 / 60, {"alive": False}, {}, self.CARRY))

    def test_buyback_beats_stack_and_shows_in_frame(self):
        clock = Clock()
        m = overlay.OverlayModel(config={"heroes": {"67": {"core": "radiance", "lane_role": 1}}, "goals": {}},
                                 bench=BENCH, levels={}, item_ru={}, last_goals={}, clock=clock)
        st = state(26, 200)
        st["hero"]["buyback_cost"] = 2400
        st["player"]["gold"] = 400
        m.handle(st)
        self.assertEqual(m.frame()["toast"], "Нет выкупа: не хватает 2000 золота")

class DraftExtrasTest(unittest.TestCase):
    """«Бери …» на выборе героев и «Главная угроза» после выбора — по draft.advise, без сети."""

    def _model(self, enemies):
        m = overlay.OverlayModel(sample_path=None)

        class SD:
            def picks(self):
                return {"radiant": [], "dire": list(enemies)}

            def start(self, **kw):
                pass

            def stop(self):
                pass

            def reset(self, *a):
                pass

        m.screen_draft = SD()
        return m

    def test_pick_while_selecting_and_threat_after(self):
        m = self._model(["phantom_assassin", "crystal_maiden", "viper"])
        base = {"map": {"matchid": "1", "clock_time": -30}, "player": {"team_name": "radiant"}}
        m.handle(dict(base, map=dict(base["map"], game_state=overlay.HERO_SELECTION), hero={"name": ""}))
        d = m.frame()["draft"]
        if not d["known"] or d["pick"] is None:
            self.skipTest("нет docs/data/draft.json")
        self.assertTrue(d["pick"].startswith("Бери "))
        m.handle(dict(base, map=dict(base["map"], game_state=overlay.STRATEGY_TIME),
                      hero={"name": "npc_dota_hero_spectre"}))
        d = m.frame()["draft"]
        self.assertIsNone(d["pick"])
        self.assertTrue(d["threat"] is None or d["threat"].startswith("Главная угроза — "))


class SelfTestConsoleTest(unittest.TestCase):
    def test_test_mode_survives_a_cp1251_console(self):
        """Самопроверка сборки печатает строки с «−»; консоль Windows cp1251 такой символ не кодирует."""
        import subprocess
        import sys
        script = Path(overlay.__file__)
        env = dict(os.environ, PYTHONIOENCODING="cp1251")
        r = subprocess.run([sys.executable, str(script), "--test"], env=env, capture_output=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-300:])
        self.assertIn("−", r.stdout.decode("utf-8"))


class StartGsiTest(unittest.TestCase):
    def test_retries_once_and_does_not_crash_on_oserror(self):
        attempts = []
        sleeps = []
        errors = []

        class Failing:
            def __init__(self, addr, model, token=None):
                attempts.append(addr)
                raise OSError(13, "denied")

        class FakeUsage:
            def error(self, where, exc):
                errors.append((where, type(exc).__name__))

        srv = overlay.start_gsi(3011, object(), server_cls=Failing, sleep=sleeps.append, usage=FakeUsage())
        self.assertIsNone(srv)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(sleeps, [0.5])
        self.assertEqual(errors, [("gsi", "PermissionError")])

        ok = object()
        calls = []

        def flaky(addr, model, token=None):
            calls.append(addr)
            if len(calls) == 1:
                raise OSError(13, "temp")
            return ok

        self.assertIs(overlay.start_gsi(3011, object(), server_cls=flaky, sleep=lambda _: None), ok)
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
