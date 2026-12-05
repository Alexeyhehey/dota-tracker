"""Разбор катки 05.12 (матч 9120506981): разобранные предметы, золото от убийств, сравнение с вражеским керри."""
import unittest

from tracker import collect, overlay, rules

I = {
    "radiance": {"cost": 4700, "components": ["relic", "talisman_of_evasion"], "dname": "Radiance"},
    "butterfly": {"cost": 5450, "components": ["eagle", "talisman_of_evasion", "quarterstaff"], "dname": "Butterfly"},
    "manta": {"cost": 4650, "components": ["yasha", "diadem", "recipe_manta"], "dname": "Manta Style"},
    "yasha": {"cost": 2050, "components": ["blade_of_alacrity", "band_of_elvenskin", "recipe_yasha"], "dname": "Yasha"},
    "black_king_bar": {"cost": 4050, "components": ["ogre_axe", "mithril_hammer", "recipe_black_king_bar"],
                       "dname": "Black King Bar"},
    "relic": {"cost": 3400, "dname": "Sacred Relic"},
    "talisman_of_evasion": {"cost": 1300, "dname": "Talisman of Evasion"},
    "eagle": {"cost": 2800, "dname": "Eaglesong"},
    "quarterstaff": {"cost": 1100, "dname": "Quarterstaff"},
}


def buy(minute, key):
    return {"time": minute * 60, "key": key}


class DisassembleTest(unittest.TestCase):
    def test_radiance_into_butterfly(self):
        log = [buy(14, "radiance"), buy(25, "manta"), buy(34, "eagle"), buy(36, "butterfly")]
        out = collect.disassembled(log, {"manta", "butterfly"}, I)
        self.assertEqual(out, [{"from": "radiance", "bought": 14.0, "to": "butterfly", "min": 36.0}])

    def test_upgrade_is_not_disassembly(self):
        log = [buy(12, "yasha"), buy(18, "manta")]
        self.assertEqual(collect.disassembled(log, {"manta"}, I), [])

    def test_sold_item_without_rebuild(self):
        log = [buy(20, "black_king_bar")]
        self.assertEqual(collect.disassembled(log, set(), I),
                         [{"from": "black_king_bar", "bought": 20.0, "to": None, "min": None}])

    def test_kept_item_is_ignored(self):
        self.assertEqual(collect.disassembled([buy(14, "radiance")], {"radiance"}, I), [])


class GoldAndCarryTest(unittest.TestCase):
    def test_gold_sources_split(self):
        me = {"gold_reasons": {"0": 300, "1": -2000, "6": 4224, "11": 900, "12": 15000, "13": 14000, "14": 6000,
                               "17": 800}}  # 6 — продажа предметов: не заработок
        self.assertEqual(collect.gold_sources(me), {"kill": 15000, "farm": 20000, "other": 2000})
        self.assertIsNone(collect.gold_sources({}))

    def test_enemy_carry_is_richest_enemy(self):
        enemies = [{"hero_id": 35, "net_worth": 20931, "last_hits": 285},
                   {"hero_id": 99, "net_worth": 37109, "last_hits": 437, "gold_per_min": 781, "kills": 17,
                    "deaths": 4, "lh_t": list(range(50))}]
        ec = collect.enemy_carry(enemies)
        self.assertEqual((ec["hero"], ec["lh"], ec["nw"]), (99, 437, 37109))
        self.assertEqual(ec["lh5"][:2], [5, 10])


class InsightFlagsTest(unittest.TestCase):
    def flags(self, **m):
        base = {"dur": 2963, "d": 10, "gpm": 800, "lh": 331, "nw": 30881, "parsed": True}
        base.update(m)
        names = {"bristleback": "Bristleback", 99: "Bristleback"}
        return {f["id"]: f for f in rules.flags(base, {}, None, None, lambda k: names.get(k, str(k)),
                                                lambda k: I.get(k, {}).get("dname", k))}

    def test_kill_gold_share_warns(self):
        f = self.flags(gsrc={"kill": 15000, "farm": 20000, "other": 2000})["R-GOLDSRC"]
        self.assertEqual(f["sev"], rules.WARN)
        self.assertEqual(f["ev"]["kill_share"], 41)
        self.assertIn("от убийств героев", f["text"])

    def test_mostly_farm_is_info(self):
        f = self.flags(gsrc={"kill": 3000, "farm": 30000, "other": 1000})["R-GOLDSRC"]
        self.assertEqual(f["sev"], rules.INFO)

    def test_enemy_carry_comparison(self):
        f = self.flags(ec={"hero": 99, "key": "bristleback", "lh": 437, "nw": 37109,
                           "lh5": [30, 60]}, lh5=[20, 40])["R-CARRY"]
        self.assertEqual(f["sev"], rules.WARN)
        self.assertIn("Bristleback: 437 крипов, нетворс 37.1k — у тебя 331 крипов, 30.9k", f["text"])
        self.assertIn("К 10-й минуте: 40 против 60", f["text"])

    def test_disassembly_flag_text(self):
        f = self.flags(dis=[{"from": "radiance", "bought": 14.0, "to": "butterfly", "min": 36.0}])["R-DISASSEMBLE"]
        self.assertEqual(f["text"], "Radiance (куплен на 14-й) разобран в Butterfly — собран на 36-й минуте.")


class OverlayGoldTest(unittest.TestCase):
    def test_gold_split_from_gsi(self):
        g = overlay.gold_split({"gold_from_hero_kills": 3000, "gold_from_creep_kills": 6000}, 15)
        self.assertEqual(g, {"kill": 200, "farm": 400})
        self.assertEqual(overlay.gold_text(g), "GPM фарм 400 · убийства 200")
        self.assertIsNone(overlay.gold_split({"gold_from_hero_kills": 100}, 1))

    def test_gold_is_live_text(self):
        f = {"visible": True, "header": None, "cs": {"lh": 10, "pace": None, "gold": {"kill": 1, "farm": 2}},
             "item": None, "toast": None}
        self.assertEqual(overlay.live_texts(f)["cs_gold"], ("GPM фарм 2 · убийства 1", None))


if __name__ == "__main__":
    unittest.main()
