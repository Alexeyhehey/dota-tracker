import copy
import json
import os
import tempfile
import unittest
from unittest import mock

from tracker import draft


HEROES = {
    "3": ["Phantom Assassin", "phantom_assassin"],
    "4": ["Axe", "axe"],
    "5": ["Lion", "lion"],
    "8": ["Mars", "mars"],
    "10": ["Mine Ten", "mine_ten"],
    "20": ["Mine Twenty", "mine_twenty"],
    "30": ["Crystal Maiden", "crystal_maiden"],
}


def small_data():
    return {
        "heroes": copy.deepcopy(HEROES),
        "pro": {
            "10": {"3": [100, 60]},
            "20": {},
        },
        "me": {
            "10": {"3": [10, 8]},
            "20": {},
        },
        "cats": {
            "evasion": [3],
            "invis": [],
            "control": [4, 5, 8],
            "heal": [],
        },
        "counters": copy.deepcopy(draft.COUNTERS),
        "core": {
            "10": {"boots": "power_treads", "core": "radiance", "key_items": []},
            "20": {"boots": "phase_boots", "core": "blink", "key_items": []},
        },
        "playbook": {
            rule: {"*": ["Совет " + rule], "10": ["Личный совет " + rule]}
            for rule in ("R-EVASION", "R-INVIS", "R-CONTROL", "R-HEAL")
        },
    }


class AdviseTest(unittest.TestCase):
    def test_delta_and_ranking(self):
        advice = draft.advise([3], data=small_data())
        self.assertEqual(advice["hero"], "10")
        self.assertEqual(advice["enemies"][0]["delta"], 0.12)
        self.assertEqual([row["hero"] for row in advice["ranking"]], ["10", "20"])
        self.assertEqual([row["score"] for row in advice["ranking"]], [0.12, 0.0])

    def test_exhausted_pool_and_conflicting_selection(self):
        data = small_data()
        self.assertIsNone(draft.advise([10, 20], data=data)["hero"])
        with self.assertRaisesRegex(ValueError, "среди врагов"):
            draft.advise([10], hero_id=10, data=data)

    def test_hero_taken_by_enemy_is_not_ranked(self):
        advice = draft.advise([10, 3], data=small_data())
        self.assertEqual([row["hero"] for row in advice["ranking"]], ["20"])
        self.assertEqual(advice["hero"], "20")

    def test_bkb_requires_three_control_heroes(self):
        two = draft.advise([4, 5], data=small_data())
        three = draft.advise([4, 5, 8], data=small_data())
        self.assertNotIn("R-CONTROL", [item.get("rule") for item in two["items"]])
        control = next(item for item in three["items"] if item.get("rule") == "R-CONTROL")
        self.assertEqual(control["items"], ["black_king_bar"])
        self.assertEqual(control["why"], "много контроля: Axe, Lion, Mars")

    def test_mkb_against_one_phantom_assassin(self):
        advice = draft.advise([3], data=small_data())
        evasion = next(item for item in advice["items"] if item.get("rule") == "R-EVASION")
        self.assertEqual(evasion["items"], ["monkey_king_bar", "bloodthorn"])
        self.assertEqual(evasion["why"], "уклонение: Phantom Assassin")

    def test_name_prefix_is_case_insensitive(self):
        data = small_data()
        self.assertEqual(draft.resolve_hero("CrYsTaL", data), "30")
        self.assertEqual(draft.resolve_hero("PHANTOM_ASSASSIN", data), "3")

    def test_unknown_and_duplicate_enemies_are_skipped(self):
        advice = draft.advise([3, 999, "3", "unknown"], data=small_data())
        self.assertEqual([row["id"] for row in advice["enemies"]], ["3"])


class BuildTest(unittest.TestCase):
    def test_build_uses_mocked_api_and_non_lite_matches(self):
        constants = {
            str(hid): {
                "id": int(hid),
                "localized_name": value[0],
                "name": "npc_dota_hero_" + value[1],
            }
            for hid, value in HEROES.items()
        }

        def fake_get(path, ttl=0):
            if path == "constants/heroes":
                return constants
            if path == "constants/items":
                return {}
            if path == "heroes/10/matchups":
                return [{"hero_id": 3, "games_played": 7, "wins": 4}]
            raise AssertionError(path)

        with tempfile.TemporaryDirectory() as tmp:
            config = {
                "players": [{"account_id": 1}],
                "heroes": {"10": {"boots": "power_treads", "core": "radiance", "key_items": ["radiance"]}},
            }
            matches = {
                "matches": [
                    {"hero": 10, "win": True, "en": [3, 4]},
                    {"hero": 10, "win": False, "en": [3]},
                    {"hero": 10, "win": True, "lite": True, "en": [3]},
                ]
            }
            config_path = os.path.join(tmp, "config.json")
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(config, f)
            with open(os.path.join(tmp, "p1.json"), "w", encoding="utf-8") as f:
                json.dump(matches, f)
            output = os.path.join(tmp, "draft.json")
            with mock.patch.object(draft, "CONFIG", config_path), \
                    mock.patch.object(draft, "DATA", tmp), \
                    mock.patch.object(draft, "OUTPUT", output), \
                    mock.patch.object(draft.od, "get", side_effect=fake_get):
                built = draft.build()
            with open(output, encoding="utf-8") as f:
                saved = json.load(f)

        self.assertEqual(saved, built)
        self.assertEqual(built["me"]["10"], {"3": [2, 1], "4": [1, 1]})
        self.assertEqual(built["pro"]["10"], {"3": [7, 4]})
        self.assertEqual(built["cats"]["evasion"], [3])
        self.assertEqual(set(built["playbook"]), set(draft.COUNTER_RULES))


class DraftTipsTest(unittest.TestCase):
    """Три совета оверлея на реальном docs/data/draft.json (он лежит в репозитории)."""

    def tips(self, enemies, hero=67):
        return draft.draft_tips(enemies, hero)

    def test_always_three_short_strings(self):
        for enemies, hero in (([], None), (["sven"], 67), (["riki", "lion", "zzz_unknown"], 8), (["axe"], 12345)):
            tips = self.tips(enemies, hero)
            self.assertEqual(len(tips), 3)
            self.assertTrue(all(isinstance(t, str) and 5 < len(t) <= 60 for t in tips), tips)

    def test_spectre_vs_control_and_invis(self):
        build, plan, fight = self.tips(["sven", "lion", "riki", "dark_seer", "huskar"])
        self.assertIn("BKB", build)
        self.assertIn("Linken's", build)
        self.assertIn("Radiance", plan)
        self.assertIn("Dust", plan)
        self.assertIn("Riki", plan)
        self.assertIn("BKB", fight)
        self.assertIn("Haunt", fight)

    def test_other_hero_does_not_get_haunt(self):
        fight = self.tips(["sven", "lion", "dark_seer"], 8)[2]
        self.assertIn("BKB", fight)
        self.assertNotIn("Haunt", fight)

    def test_physical_damage_needs_two_heroes(self):
        self.assertIn("Butterfly", self.tips(["sven", "juggernaut", "crystal_maiden"])[0])
        self.assertNotIn("Butterfly", self.tips(["sven", "crystal_maiden"])[0])

    def test_invis_only_goes_to_build_and_plan_keeps_farm(self):
        build, plan, fight = self.tips(["riki"])
        self.assertIn("Dust", build)
        self.assertNotIn("Dust", plan)
        self.assertIn("Radiance", plan)
        self.assertIn("первым", fight)  # врагов с контролем нет

    def test_no_counters_falls_back_to_plan(self):
        build, plan, fight = self.tips(["crystal_maiden"], 8)
        self.assertEqual(build, "Без особых контр: Battle Fury по плану")
        self.assertEqual(plan, "Фарм до Battle Fury")

    def test_hero_specific_fight_line_with_few_disablers(self):
        self.assertIn("Phantom Strike", self.tips(["lion"], 44)[2])
        self.assertIn("Duel", self.tips(["lion"], 104)[2])

    def test_accepts_gsi_class_names_and_dedupes(self):
        self.assertEqual(self.tips(["npc_dota_hero_sven", "SVEN", "sven"]), self.tips(["sven"]))

    def test_new_sets_and_counters_exist(self):
        self.assertTrue({"sven", "phantom_assassin", "sniper"} <= draft.rules.PHYSICAL_HEROES)
        self.assertEqual(draft.COUNTERS["phys"]["min"], 2)
        self.assertEqual(draft.COUNTERS["phys"]["items"], ["butterfly", "assault", "shivas_guard"])
        data = draft.current_data(draft.load_draft())
        self.assertTrue(data["cats"]["phys"] and data["cats"]["lock"])

    def test_committed_draft_json_has_new_counter_rules(self):
        data = draft.load_draft()
        for cat in ("phys", "lock"):
            self.assertIn(cat, data["counters"])
            self.assertTrue(data["cats"][cat])
        self.assertIn("R-PHYS", data["playbook"])


if __name__ == "__main__":
    unittest.main()
