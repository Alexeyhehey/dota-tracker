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
        self.assertEqual(set(built["playbook"]), {"R-EVASION", "R-INVIS", "R-CONTROL", "R-HEAL"})


if __name__ == "__main__":
    unittest.main()
