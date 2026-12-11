"""Сборка игрока на герое: ядро матча, варианты каталога, авто/вручную/по умолчанию, цель и флаг R-CORE
(design/builds-contract.md, раздел 2)."""
import json
import os
import unittest

from tracker import catalog_pack, collect, rules

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
I = {"power_treads": {"cost": 1400, "components": ["boots"], "dname": "Power Treads"},
     "boots": {"cost": 500},
     "echo_sabre": {"cost": 2500, "components": ["x"], "dname": "Echo Sabre"},
     "harpoon": {"cost": 4600, "components": ["echo_sabre", "x"], "dname": "Harpoon"},
     "desolator": {"cost": 3500, "components": ["x"], "dname": "Desolator"},
     "radiance": {"cost": 4700, "components": ["x"], "dname": "Radiance"},
     "yasha": {"cost": 2050, "components": ["x"], "dname": "Yasha"},
     "manta": {"cost": 4600, "components": ["yasha", "x"], "dname": "Manta Style"},
     "blink": {"cost": 2250, "dname": "Blink Dagger"},
     "skadi": {"cost": 5300, "components": ["x"], "dname": "Eye of Skadi"},
     "cheap": {"cost": 900, "components": ["x"]}}


def bench_v2(builds, n=600, **extra):
    """Роль каталога v2: share/timing роли — как в пакете, builds — варианты."""
    return {"lane_role": 1, "n": n, "lh": {"10": [50, 58, 65], "20": [130, 150, 170], "30": [240, 280, 310]},
            "gpm": [500, 600], "deaths": {"win": 3.0, "loss": 6.0},
            "timing": {"echo_sabre": 13.0, "desolator": 18.0, "radiance": 16.6, "yasha": 12.0, "manta": 21.0,
                       "power_treads": 6.0},
            "share": {"echo_sabre": 0.4, "desolator": 0.54, "radiance": 0.13, "yasha": 0.1, "manta": 0.1,
                      "power_treads": 0.9},
            "builds": builds, **extra}


BUILDS = [{"core": "echo_sabre", "default": True, "n": 240, "share": 0.4, "timing": {"echo_sabre": 13.0}},
          {"core": "radiance", "n": 78, "share": 0.13, "timing": {"radiance": 16.6}}]
HC = {"name": "MK", "lane_role": 1, "core": "echo_sabre", "boots": "power_treads", "key_items": []}


def match(i, buys, **kw):
    return {"id": i, "t": i, "hero": 114, "win": True, "dur": 2400, "k": 5, "d": 3, "a": 7, "lh": 300, "gpm": 600,
            "lh5": [10, 40, 60, 90, 120, 150], "ranked": True, "buys": buys, "items": [], "en": [], "parsed": True, **kw}


class CoreRulesCase(unittest.TestCase):
    def test_pool_needs_share_and_games_and_keeps_components(self):
        share = {"echo_sabre": 0.4, "desolator": 0.54, "radiance": 0.13, "yasha": 0.1, "manta": 0.1,
                 "skadi": 0.07, "blink": 0.5, "cheap": 0.9, "power_treads": 0.9, "harpoon": 0.09}
        pool = catalog_pack.candidate_pool(600, share, I)
        # skadi < 8 %, cheap и сапоги не кандидаты; компоненты остаются (Yasha при Manta, Echo при Harpoon): первым купленный
        # готовый предмет — ядро, даже если из него потом собрали другой; blink без рецепта кандидат: стоимость от 2000
        self.assertEqual(pool, ["blink", "desolator", "echo_sabre", "harpoon", "manta", "radiance", "yasha"])
        self.assertEqual(catalog_pack.candidate_pool(300, {"radiance": 0.09}, I), [])  # 27 игр < 30
        self.assertEqual(catalog_pack.candidate_pool(0, None, I), [])

    def test_match_core_is_first_pool_item_bought(self):
        pool = ["desolator", "radiance"]
        self.assertEqual(catalog_pack.match_core({"radiance": 15.0, "desolator": 18.0, "echo_sabre": 10.0}, pool, I),
                         "radiance")  # echo не в пуле и не мешает
        self.assertEqual(catalog_pack.match_core({"desolator": 18.0, "radiance": 18.0}, pool, I), "desolator")  # ничья — по ключу
        self.assertEqual(catalog_pack.match_core({"blink": 8.0}, pool, I), "blink")  # вне пула, но кандидат
        self.assertIsNone(catalog_pack.match_core({"cheap": 8.0, "power_treads": 5.0}, pool, I))

    def test_core_outside_pool_is_the_first_other_candidate(self):
        pool = ["radiance"]
        buys = {"yasha": 11.0, "manta": 20.0, "skadi": 25.0, "power_treads": 5.0, "cheap": 4.0}
        self.assertEqual(catalog_pack.match_core(buys, pool, I), "yasha")  # первым куплен — ядро, хоть из него собрана manta
        self.assertIsNone(catalog_pack.match_core({"power_treads": 5.0}, pool, I))

    def test_variant_of_v2_and_v1(self):
        role = bench_v2(BUILDS)
        self.assertEqual(catalog_pack.variant_of(role, "radiance", I)["timing"], {"radiance": 16.6})
        self.assertIsNone(catalog_pack.variant_of(role, "skadi", I))
        v1 = {k: v for k, v in role.items() if k != "builds"}  # каталог v1: вариант строится из роли
        self.assertEqual(catalog_pack.variant_of(v1, "radiance", I), {"core": "radiance", "timing": {"radiance": 16.6}})
        self.assertIsNone(catalog_pack.variant_of(v1, "skadi", I))
        self.assertIsNone(catalog_pack.variant_of(None, "radiance", I))
        # ядро не вариант, но профи его покупают (≥ 8 % и ≥ 30 игр): вариант из роли, как у Diffusal при Disperser
        self.assertEqual(catalog_pack.variant_of(role, "desolator", I), {"core": "desolator", "timing": {"desolator": 18.0}})
        self.assertEqual(catalog_pack.variant_of(role, "yasha", I)["timing"], {"yasha": 12.0})  # компонент Manta: тоже из роли
        self.assertIsNone(catalog_pack.variant_of({**role, "n": 200}, "yasha", I))  # 0,10 · 200 = 20 игр < 30
        self.assertIsNone(catalog_pack.variant_of(role, "power_treads", I))  # сапоги — не ядро



class PlayerBuildCase(unittest.TestCase):
    def build(self, ms, hc=HC, bench=None, **kw):
        return collect.player_build({**hc, **kw}, bench if bench is not None else bench_v2(BUILDS), ms, I)

    def test_monkey_king_with_radiance_gets_the_radiance_variant_not_echo_sabre(self):
        ms = [match(i, {"radiance": 15.0 + i % 3, "echo_sabre": 20.0, "desolator": 26.0}) for i in range(1, 7)]
        b = self.build(ms)
        self.assertEqual(b, {"core": "radiance", "source": "auto", "n": 6, "catalog": True, "timing": 16.6})
        # Echo Sabre куплен позже ядра — это не ядро; а игроку с Echo первым досталась бы цель по Echo
        ms = [match(i, {"echo_sabre": 12.0, "radiance": 22.0}) for i in range(1, 5)]
        self.assertEqual(self.build(ms)["core"], "echo_sabre")

    def test_default_when_less_than_three_matches_share_a_core(self):
        ms = [match(1, {"radiance": 15.0}), match(2, {"radiance": 16.0}), match(3, {"desolator": 17.0})]
        b = self.build(ms)
        self.assertEqual(b, {"core": "echo_sabre", "source": "default", "n": 0, "catalog": True, "timing": 13.0})
        self.assertEqual(self.build([], bench=None)["source"], "default")

    def test_only_last_twenty_matches_count_and_tie_goes_to_the_later_core(self):
        old = [match(i, {"radiance": 15.0}) for i in range(1, 6)]
        new = [match(i, {"desolator": 17.0}) for i in range(6, 26)]
        self.assertEqual(self.build(old + new)["core"], "desolator")
        tie = [match(i, {"radiance": 15.0}) for i in (1, 2, 3)] + [match(i, {"desolator": 17.0}) for i in (4, 5, 6)]
        self.assertEqual(self.build(tie)["core"], "desolator")

    def test_manual_choice_beats_auto(self):
        ms = [match(i, {"desolator": 17.0}) for i in range(1, 8)] + [match(8, {"radiance": 15.0})]
        b = self.build(ms, build_manual="radiance")
        self.assertEqual(b, {"core": "radiance", "source": "manual", "n": 1, "catalog": True, "timing": 16.6})
        # неизвестный предмет в ручном выборе игнорируется
        self.assertEqual(self.build(ms, build_manual="no_such")["source"], "auto")

    def test_core_outside_catalog_uses_own_median_and_is_not_catalog(self):
        ms = [match(i, {"skadi": t}) for i, t in enumerate((20.0, 24.0, 22.0, 30.0), 1)]
        b = self.build(ms)
        self.assertEqual(b, {"core": "skadi", "source": "auto", "n": 4, "catalog": False, "timing": 23.0})
        none_bought = self.build([match(1, {"power_treads": 5.0})], build_manual="skadi")
        self.assertEqual((none_bought["catalog"], none_bought["timing"]), (False, None))

    def test_no_core_anywhere_means_no_build(self):
        self.assertIsNone(self.build([], hc={**HC, "core": None}, bench=None))

    def test_v1_bench_without_builds_keeps_the_old_core_and_timing(self):
        v1 = {k: v for k, v in bench_v2(BUILDS).items() if k != "builds"}
        ms = [match(i, {"echo_sabre": 12.0 + i}) for i in range(1, 5)]
        self.assertEqual(self.build(ms, bench=v1), {"core": "echo_sabre", "source": "auto", "n": 4, "catalog": True,
                                                    "timing": 13.0})


class GoalAndFlagCase(unittest.TestCase):
    def block(self, ms, build, bench=None):
        return collect.hero_block("114", HC, ms, bench or bench_v2(BUILDS), I, build=build)

    def core_goal(self, block):
        return next((g for g in block["goals"] if g["key"] == "core"), None)

    def test_goal_follows_the_build_and_marks_its_note(self):
        ms = [match(i, {"radiance": 15.0 + i}) for i in range(1, 7)]
        build = self.build_of(ms)
        block = self.block(ms, build)
        goal = self.core_goal(block)
        self.assertEqual((goal["label"], goal["label_en"], goal["target"]), ("Radiance, минута", "Radiance, minute", 16.6))
        self.assertEqual((goal["target_note"], goal["target_note_en"]), ("медиана профи", "pro median"))
        self.assertEqual(goal["value"], 19.0)  # последние пять: 17..21
        self.assertEqual(block["build"], build)
        self.assertEqual([s["core"] for s in block["series"]][-1], 21.0)

    def build_of(self, ms, **kw):
        return collect.player_build({**HC, **kw}, bench_v2(BUILDS), ms, I)

    def test_goal_outside_catalog_compares_with_own_games(self):
        ms = [match(i, {"skadi": 20.0 + i}) for i in range(1, 7)]
        goal = self.core_goal(self.block(ms, self.build_of(ms)))
        self.assertEqual(goal["target"], 23.5)
        self.assertEqual((goal["target_note"], goal["target_note_en"]),
                         ("мало игр профи — сравниваем с твоими играми", "few pro games — comparing with your own games"))

    def test_no_goal_when_build_has_no_timing_and_no_build_means_old_behaviour(self):
        ms = [match(1, {"power_treads": 5.0})]
        build = self.build_of(ms, build_manual="skadi")
        self.assertIsNone(self.core_goal(self.block(ms, build)))
        old = self.block([match(1, {"echo_sabre": 12.0})], None)  # без build — core героя и медиана профи
        self.assertEqual((self.core_goal(old)["label"], self.core_goal(old)["target"]), ("Echo Sabre, минута", 13.0))
        self.assertNotIn("build", old)

    def test_goal_without_own_purchases_takes_role_timing_of_pros_not_null(self):
        pb = lambda ms, bench, **kw: collect.player_build({**HC, **kw}, bench, ms, I)
        bench = {**bench_v2(BUILDS), "n": 200}  # yasha: 0,10 · 200 = 20 игр — варианта нет, но медиана роли есть
        ms = [match(1, {"power_treads": 5.0})]
        build = pb(ms, bench, build_manual="yasha")
        self.assertEqual((build["catalog"], build["timing"], build["timing_from"]), (False, 12.0, "role"))
        goal = self.core_goal(self.block(ms, build, bench=bench))
        self.assertEqual(goal["target"], 12.0)
        self.assertEqual(goal["target_note"], "мало игр профи по этой сборке — медиана роли")
        own = pb([match(i, {"yasha": 14.0}) for i in range(1, 4)], bench, build_manual="yasha")
        self.assertEqual((own["timing"], "timing_from" in own), (14.0, False))  # свои покупки главнее медианы роли
        flag = next(f for f in rules.flags(match(9, {"yasha": 20.0}), HC, bench, 500, lambda k: k, lambda k: I[k]["dname"],
                                           build=build) if f["id"] == "R-CORE")
        self.assertIn("у профи 12", flag["text"])  # медиана профи, а не «обычно у тебя»

    def test_flag_compares_with_build_core_and_own_median_without_pros(self):
        hn = lambda k: k
        iname = lambda k: I[k]["dname"]
        m = match(9, {"radiance": 20.0})
        build = {"core": "radiance", "source": "auto", "n": 5, "catalog": True, "timing": 16.6}
        flags = [f for f in rules.flags(m, HC, bench_v2(BUILDS), 500, hn, iname, build=build) if f["id"] == "R-CORE"]
        self.assertEqual(len(flags), 1)
        self.assertEqual((flags[0]["sev"], flags[0]["ev"]), ("warn", {"item": "radiance", "minute": 20.0, "pro_median": 16.6}))
        self.assertIn("у профи 16,6", flags[0]["text"])
        own = {**build, "core": "radiance", "catalog": False, "timing": 17.0}
        flag = next(f for f in rules.flags(m, HC, bench_v2(BUILDS), 500, hn, iname, build=own) if f["id"] == "R-CORE")
        self.assertIn("обычно у тебя 17", flag["text"])
        self.assertIn("you usually: 17", flag["text_en"])
        self.assertTrue(flag["ev"]["own"])
        # без сборки — как раньше: Echo Sabre из героя, его в матче нет, флага нет
        self.assertFalse([f for f in rules.flags(m, HC, bench_v2(BUILDS), 500, hn, iname) if f["id"] == "R-CORE"])


class SnapshotCase(unittest.TestCase):
    """Снимок Spectre через Radiance (синтетический, tests/fixtures: снимки игроков в открытом репозитории не лежат)
    получает сборку radiance с минутой профи из каталога."""

    def test_spectre_with_radiance_keeps_the_pro_median(self):
        with open(os.path.join(ROOT, "tests", "fixtures", "synthetic_spectre.json"), encoding="utf-8") as f:
            snap = json.load(f)
        with open(os.path.join(ROOT, "docs", "data", "bench.json"), encoding="utf-8") as f:
            bench = json.load(f)["heroes"]["67"]
        ms = [m for m in snap["matches"] if m["hero"] == 67 and not m.get("lite")]
        items = {k: {"cost": 4000, "components": ["x"]} for m in ms for k in m.get("buys") or {}}
        items["power_treads"] = {"cost": 1400}
        hc = {"core": "radiance", "boots": "power_treads", "lane_role": 1, "key_items": []}
        b = collect.player_build(hc, bench, ms, items)
        self.assertEqual((b["core"], b["catalog"], b["timing"]), ("radiance", True, bench["timing"]["radiance"]))
        self.assertIn(b["source"], ("auto", "default"))


class AiFactsCase(unittest.TestCase):
    def facts(self, build):
        from tracker import ai
        ms = [match(1, {"radiance": 15.0})]
        block = collect.hero_block("114", HC, ms, bench_v2(BUILDS), I, build=build)
        names = {k: [v["dname"]] for k, v in I.items() if v.get("dname")}
        return ai.facts_for({**ms[0], "flags": []}, HC, bench_v2(BUILDS), block["series"], {}, names, build=build)["pro"]

    def test_facts_name_the_players_core_and_its_minute(self):
        old = self.facts(None)
        self.assertEqual((old["core_item"], old["core_minute"]), ("Echo Sabre", 13.0))
        pro = self.facts({"core": "radiance", "source": "auto", "n": 5, "catalog": True, "timing": 16.6})
        self.assertEqual((pro["core_item"], pro["core_minute"], "core_minute_is_own" in pro), ("Radiance", 16.6, False))
        own = self.facts({"core": "radiance", "source": "auto", "n": 5, "catalog": False, "timing": 17.0})
        self.assertEqual((own["core_minute"], own["core_minute_is_own"]), (17.0, True))
