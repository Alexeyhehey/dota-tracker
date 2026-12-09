"""Позиции 1–5: позиция матча, позиция героя у игрока, цели и флаги поддержки (контракт design/roles-contract.md)."""
import io
import json
import os
import time
import unittest
from contextlib import redirect_stdout
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tracker import collect, rules

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "tests", "fixtures", "positions_149662075.json"), encoding="utf-8") as f:
    REAL = json.load(f)["matches"]


def real(mid):
    d = REAL[str(mid)]
    players = d["players"]
    me = next(p for p in players if p["player_slot"] == d["me_slot"])
    return players, me


def team(gpms, lane_roles=None, lh10=None, me=0):
    players = []
    for i, g in enumerate(gpms):
        p = {"player_slot": i, "gold_per_min": g, "net_worth": g * 30, "kills": 2, "assists": 3}
        if lane_roles:
            p["lane_role"] = lane_roles[i]
        if lh10:
            p["lh_t"] = [0] * 10 + [lh10[i]]
        players.append(p)
    players += [{"player_slot": 128 + i, "gold_per_min": 500} for i in range(5)]
    return players, players[me]


class MatchPositionTest(unittest.TestCase):
    def test_real_unparsed_rubick_is_support_by_team_gold(self):
        self.assertEqual(collect.position(*real(9050667571)), 4)  # 4-й из пяти по GPM, реплей не разобран

    def test_real_unparsed_third_by_gold_is_unknown(self):
        self.assertIsNone(collect.position(*real(9019942054)))  # третий по золоту без линии — не угадываем

    def test_real_parsed_spectre_is_carry_and_team_gets_all_positions(self):
        players, me = real(9129679117)
        self.assertEqual(collect.position(players, me), 1)
        side = [p for p in players if (p["player_slot"] < 128) == (me["player_slot"] < 128)]
        self.assertEqual(sorted(collect.position(players, p) for p in side), [1, 2, 3, 4, 5])

    def test_real_lane_core_is_decided_by_last_hits_at_ten(self):
        # Spectre и Slark оба на лёгкой; у Slark больше золота за игру, но к 10-й Spectre добил больше
        self.assertEqual(collect.position(*real(9120673664)), 1)

    def test_lane_rules(self):
        lanes = [1, 1, 2, 3, 3]
        self.assertEqual(collect.position(*team([700, 300, 600, 500, 350], lanes, me=1)), 5)  # бедный на лёгкой
        self.assertEqual(collect.position(*team([700, 300, 600, 500, 350], lanes, me=4)), 4)  # бедный на сложной
        self.assertEqual(collect.position(*team([700, 300, 600, 500, 350], lanes, me=3)), 3)
        self.assertEqual(collect.position(*team([700, 300, 600, 500, 350], lanes, me=2)), 2)

    def test_unknown_when_data_missing_or_tied(self):
        self.assertIsNone(collect.position(*team([700, 600, 500, 300, 300], me=3)))  # двое последних равны
        players, me = team([700, 600, 500, 400, 300], me=4)
        self.assertEqual(collect.position(players, me), 5)
        players[1]["gold_per_min"] = None
        self.assertIsNone(collect.position(players, me))
        self.assertIsNone(collect.position(players[:4] + players[5:], players[3]))  # в команде не пятеро

    def test_support_facts_from_real_matches(self):
        f = collect.support_facts(*real(9050667571))
        self.assertEqual((f["tk"], f["kp"], f["obs"], f["sen"], f["stk"]), (61, 62, None, None, None))
        f = collect.support_facts(*real(9129679117))
        self.assertEqual((f["obs"], f["sen"], f["stk"]), (6, 3, 4))

    def test_compact_keeps_position_fields(self):
        d = REAL["9050667571"]
        detail = {"match_id": 9050667571, "radiant_win": d["radiant_win"], "players": d["players"]}
        row = {"match_id": 9050667571, "hero_id": 86, "player_slot": d["me_slot"], "start_time": 1,
               "duration": d["duration"], "lobby_type": 7}
        rec = collect.compact(detail, row, {}, {})
        self.assertEqual((rec["pos"], rec["kp"], rec["dv"]), (4, 62, collect.DETAIL_VERSION))


def match(mid, pos=None, kp=50, parsed=False, obs=None, sen=None, stk=None, d=3, t=None, lh5=None):
    return {"id": mid, "t": t if t is not None else mid, "hero": 86, "win": True, "dur": 2400, "k": 3, "d": d, "a": 10,
            "lh": 60, "gpm": 400, "ranked": True, "pos": pos, "kp": kp, "parsed": parsed, "obs": obs, "sen": sen,
            "stk": stk, "lh5": lh5 or [], "buys": {}, "items": []}


class HeroPositionTest(unittest.TestCase):
    HC = {"core": "phylactery", "boots": "arcane_boots", "lane_role": 2, "key_items": []}

    def test_manual_beats_auto_beats_catalog(self):
        ms = [match(i, pos=4) for i in range(3)] + [match(9, pos=2)]
        self.assertEqual(collect.hero_pos(dict(self.HC, pos_manual=5), ms)[:2], (5, "manual"))
        self.assertEqual(collect.hero_pos(self.HC, ms), (4, "auto", {"4": 3, "2": 1}))
        self.assertEqual(collect.hero_pos(self.HC, [match(1)])[:2], (2, "catalog"))
        self.assertEqual(collect.hero_pos({"lane_role": None}, [])[:2], (None, None))
        self.assertEqual(collect.hero_pos({"lane_role": 1, "pos": 5}, [])[:2], (5, "manual"))  # config.json вручную

    def test_tie_takes_smaller_position(self):
        self.assertEqual(collect.hero_pos(self.HC, [match(1, pos=5), match(2, pos=4)])[0], 4)


class SupportGoalsTest(unittest.TestCase):
    BENCH = {"lane_role": 2, "lh": {"10": [58, 74, 90], "20": [119, 143, 170], "30": [160, 190, 220]},
             "timing": {"phylactery": 11.1}, "deaths": {"win": 2.0, "loss": 4.0}}
    HC = {"core": "phylactery", "boots": "arcane_boots", "lane_role": 2, "key_items": []}

    def test_support_hero_has_no_core_goals(self):
        ms = [match(i, pos=4, kp=40 + i, parsed=True, obs=3, sen=2, stk=i % 2) for i in range(8)]
        ms.append(match(20, pos=2, kp=99, lh5=[20, 60, 90]))  # матч на миде в цели поддержки не входит
        hb = collect.hero_block("86", self.HC, ms, self.BENCH, {}, 4, 4, "auto", {"4": 8, "2": 1})
        goals = {g["key"]: g for g in hb["goals"]}
        self.assertEqual(list(goals), ["d", "kp", "wards", "stacks"])
        self.assertEqual((hb["pos"], hb["pos_source"], hb["support"]), (4, "auto", True))
        self.assertEqual(goals["kp"]["target"], 43.5)  # среднее 40..47 — личная норма
        self.assertEqual(goals["kp"]["value"], 45.0)   # последние 5: 43..47
        self.assertEqual(goals["kp"]["target_note"], "личная норма, 8 игр")
        self.assertEqual(goals["kp"]["target_note_en"], "personal norm, 8 games")
        self.assertEqual((goals["wards"]["target"], goals["wards"]["ok"]), (5.0, True))
        self.assertTrue(all(g.get("label_en") for g in hb["goals"]))

    def test_few_games_give_no_personal_norm(self):
        hb = collect.hero_block("86", self.HC, [match(i, pos=5) for i in range(4)], None, {}, 4, 5, "manual")
        self.assertEqual([g["key"] for g in hb["goals"]], ["d"])

    def test_core_hero_keeps_core_goals_without_support_games(self):
        ms = [match(i, pos=2, lh5=[20, 60, 90, 130, 160, 200]) for i in range(5)]
        ms.append(match(10, pos=5, lh5=[1, 2, 3, 4, 5, 6]))
        hb = collect.hero_block("86", self.HC, ms, self.BENCH, {}, 4, 2, "auto")
        goals = {g["key"]: g for g in hb["goals"]}
        self.assertEqual(list(goals), ["lh10", "lh20", "lh30", "core", "d"])
        self.assertEqual(goals["lh10"]["value"], 60)  # матч на 5-й не тянет крипы вниз
        self.assertFalse(hb["support"])


class SupportFlagsTest(unittest.TestCase):
    BENCH = SupportGoalsTest.BENCH
    HC = SupportGoalsTest.HC

    def flags(self, m, support, norms=None, baseline_gpm=300):
        m = dict(m, en_names=["phantom_assassin"], ec={"hero": 1, "key": "antimage", "lh": 300, "nw": 30000},
                 nw=9000, gsrc={"kill": 100, "farm": 900, "other": 0}, buys={"phylactery": 20.0})
        return rules.flags(m, self.HC, self.BENCH, baseline_gpm, str, str, support=support, norms=norms)

    def test_core_flags_are_not_given_on_supports(self):
        m = match(1, pos=4, parsed=True, lh5=[5, 10, 15, 20, 25, 30], obs=0, sen=0, stk=0, d=8)
        core = {f["id"] for f in self.flags(m, False)}
        self.assertTrue({"R-CS10", "R-CORE", "R-CARRY", "R-GOLDSRC", "R-EVASION"} <= core)
        sup = self.flags(m, True)
        ids = {f["id"] for f in sup}
        self.assertFalse(ids & rules.CORE_ONLY)
        self.assertTrue({"R-WARDS", "R-STACKS", "R-DEATHS"} <= ids)
        deaths = next(f for f in sup if f["id"] == "R-DEATHS")
        self.assertNotIn("pro_win", deaths["ev"])  # «у профи» от кор-роли поддержке не показываем
        self.assertTrue(all(f["text"] and f["text_en"] for f in sup))

    def test_kill_participation_against_personal_norm(self):
        low = self.flags(match(1, kp=30), True, {"kp": 50.0})
        kp = next(f for f in low if f["id"] == "R-KP")
        self.assertEqual((kp["sev"], kp["ev"]), ("warn", {"kp": 30, "baseline": 50.0}))
        high = next(f for f in self.flags(match(1, kp=62), True, {"kp": 50.0}) if f["id"] == "R-KP")
        self.assertEqual(high["sev"], "good")
        self.assertFalse([f for f in self.flags(match(1, kp=45), True, {"kp": 50.0}) if f["id"] == "R-KP"])
        nonorm = next(f for f in self.flags(match(1, kp=30), True, {}) if f["id"] == "R-KP")
        self.assertEqual(nonorm["ev"], {"kp": 30})

    def test_wards_and_stacks_need_parsed_replay(self):
        ids = {f["id"] for f in self.flags(match(1, obs=0, sen=0, stk=0, parsed=False), True)}
        self.assertFalse(ids & {"R-WARDS", "R-STACKS"})
        good = self.flags(match(1, obs=9, sen=4, stk=4, parsed=True), True, {"wards": 8.0, "stacks": 2.0})
        sev = {f["id"]: f["sev"] for f in good}
        self.assertEqual((sev["R-WARDS"], sev["R-STACKS"]), ("good", "good"))

    def test_playbook_has_support_variants_in_both_languages(self):
        for rid in ("R-KP", "R-WARDS", "R-STACKS"):
            self.assertTrue(rules.playbook(rid, 86) and rules.playbook(rid, 86, "en"))
        self.assertNotEqual(rules.playbook("R-DEATHS", 86, pos=5), rules.playbook("R-DEATHS", 86))
        self.assertEqual(len(rules.playbook("R-DEATHS", 86, "en", 5)), len(rules.playbook("R-DEATHS", 86, "ru", 5)))


class ManualPoolTest(unittest.TestCase):
    def test_pool_reads_pos_and_old_role(self):
        pack = {"name": "H", "main_role": 2, "roles": {"1": {"lane_role": 1, "core": "a"}, "2": {"lane_role": 2, "core": "b"}}}
        index = {"heroes": {"86": {}, "67": {}, "5": {}}}
        with patch.object(collect.catalog_pack, "load_hero", return_value=pack):
            heroes, _ = collect.manual_pool([{"hero_id": 86, "pos": 5}, {"hero_id": 67, "role": 1},
                                             {"hero_id": 5, "pos": 9}], "dir", index)
        self.assertEqual((heroes["86"]["pos_manual"], heroes["86"]["lane_role"]), (5, 2))  # пакет — главной роли
        self.assertEqual((heroes["67"]["pos_manual"], heroes["67"]["lane_role"]), (1, 1))  # старый role = позиция
        self.assertNotIn("pos_manual", heroes["5"])  # мусорная позиция — как не выбранная


class CollectPositionsTest(unittest.TestCase):
    def test_snapshot_and_const_carry_positions(self):
        players, me = real(9050667571)
        now = int(time.time()) - 86400
        detail = {"match_id": 9050667571, "start_time": now, "lobby_type": 7, "radiant_win": True, "duration": 2400,
                  "players": [dict(p, account_id=1) if p is me else p for p in players]}
        row = {"match_id": 9050667571, "hero_id": 86, "player_slot": me["player_slot"], "start_time": now,
               "duration": 2400, "radiant_win": True, "lobby_type": 7}
        cfg = {"players": [{"account_id": 1, "name": "A", "anchor_time": 0}], "detail_days": 400,
               "parse_request_days": 0, "heroes": {"86": {"core": "phylactery", "boots": "arcane_boots",
                                                          "lane_role": 2, "key_items": []}}}

        def get(url, ttl=0):
            if "/matches?" in url:
                return [row]
            if url.startswith("matches/"):
                return detail
            if url.startswith("constants/heroes"):
                return {"86": {"id": 86, "localized_name": "Rubick", "name": "npc_dota_hero_rubick", "img": ""}}
            if url.startswith("constants/items"):
                return {}
            return {"rank_tier": None}

        with TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "config.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f)
            with patch.dict(os.environ, {"DOTA_CONFIG": cfg_path}), patch.object(collect, "DATA", tmp), \
                    patch.object(collect.od, "get", side_effect=get), \
                    patch.object(collect, "update_bench", return_value={"heroes": {}}), \
                    patch.object(collect.sys, "argv", ["collect.py"]), redirect_stdout(io.StringIO()):
                collect.main()
            with open(os.path.join(tmp, "p1.json"), encoding="utf-8") as f:
                snap = json.load(f)
            with open(os.path.join(tmp, "const.json"), encoding="utf-8") as f:
                const = json.load(f)
        m = snap["matches"][0]
        self.assertEqual((m["pos"], m["kp"]), (4, 62))
        self.assertFalse({f["id"] for f in m["flags"]} & rules.CORE_ONLY)
        hero = snap["heroes"]["86"]
        self.assertEqual((hero["pos"], hero["pos_source"], hero["support"]), (4, "auto", True))
        self.assertEqual(const["cfg_heroes"]["86"]["pos"], 4)
        self.assertEqual(const["cfg_heroes"]["86"]["pos_source"], "auto")


if __name__ == "__main__":
    unittest.main()
