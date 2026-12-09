"""Тесты каталога героев: сборка (tools/catalog.py), пакет -> настройки (catalog_pack), пул игрока в collect."""
import calendar
import importlib.util
import io
import json
import os
import re
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from tracker import ai, catalog_pack, collect, od, rules
from server import pipeline

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("catalog_tool", os.path.join(ROOT, "tools", "catalog.py"))
cat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cat)
od = cat.od  # тот же модуль od, что видят collect и catalog

HEROES = {str(i): {"id": i, "localized_name": "Hero%d" % i, "name": "npc_dota_hero_h%d" % i} for i in (1, 2, 3, 4, 67)}
ITEMS = {"power_treads": {"id": 1, "cost": 1400}, "phase_boots": {"id": 2, "cost": 1500},
         "radiance": {"id": 3, "cost": 4700, "components": ["x"]}, "manta": {"id": 4, "cost": 4600, "components": ["x"]},
         "skadi": {"id": 5, "cost": 5300, "components": ["x"]}, "black_king_bar": {"id": 6, "cost": 4050, "components": ["x"]},
         "abyssal_blade": {"id": 7, "cost": 6250, "components": ["x"]}, "blink": {"id": 8, "cost": 2250},
         "cheap": {"id": 9, "cost": 500, "components": ["x"]}, "bfury": {"id": 10, "cost": 4100, "components": ["x"]}}


PATCHES = [{"name": "7.41", "date": "2020-03-24T00:50:59.580Z", "id": 60},
           {"name": "7.42", "date": "2020-11-18T21:28:07.019Z", "id": 61},
           {"name": "7.43", "date": "2999-01-01T00:00:00.000Z", "id": 62}]  # ещё не вышел: текущим не считается
CUR, WIDE = ("7.42",), ("7.42", "7.41")


def lh_cols(l10=(50, 58, 65)):
    out = {}
    for mm, k in ((10, 1), (20, 2.6), (30, 4.8)):
        for q, v in zip((50, 75, 90), l10):
            out["l%d_%d" % (mm, q)] = round(v * k)
    return out


def brow(hid, role, n, l10=(50, 58, 65)):
    return {"hero_id": hid, "lane_role": role, "n": n, **lh_cols(l10), "g50": 500, "g75": 600, "dw": 3.25, "dl": 6.0}


def trow(hid, role, item, n, minutes):
    return {"hero_id": hid, "lane_role": role, "it": item, "n": n, "med": minutes * 60}


def brow2(hid, role, core, item, n, minutes, ncur=None):
    return {"hero_id": hid, "lane_role": role, "core": core, "it": item, "n": n, "med": minutes * 60,
            "ncur": n if ncur is None else ncur}


class FakeOD:
    """Подмена od.get и od.explorer: строки отдаются по героям из IN (...) в SQL. bench, timing, builds — список
    (одинаков для обоих окон патчей) или {кортеж патчей: список}."""

    def __init__(self, bench, timing, fail=None, builds=()):
        self.bench, self.timing, self.builds, self.fail, self.sqls = bench, timing, builds, fail, []
        self.explorer_calls = 0

    def get(self, path, ttl=0):
        return {"constants/heroes": HEROES, "constants/items": ITEMS, "constants/patch": PATCHES}[path]

    def explorer(self, sql):
        self.explorer_calls += 1
        self.sqls.append(sql)
        if self.fail:
            raise RuntimeError(self.fail)
        ids = {int(x) for x in re.search(r"hero_id IN \(([\d,]+)\)", sql).group(1).split(",")}
        src = self.builds if "WITH pool" in sql else self.timing if "unnest(pm.purchase_log)" in sql else self.bench
        if isinstance(src, dict):
            window = tuple(re.search(r"mp\.patch IN \(([^)]*)\)", sql).group(1).replace("'", "").split(","))
            src = src.get(window, [])
        return [r for r in src if r["hero_id"] in ids]

    def __enter__(self):
        self.patches = [patch.object(od, "get", self.get), patch.object(od, "explorer", self.explorer),
                        patch.object(cat, "sleep", lambda s: None)]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self.patches:
            p.stop()


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class BuildBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "_catalog")
        self.authored = os.path.join(tmp.name, "authored")
        os.makedirs(self.authored)

    def author(self, hid, **extra):
        data = {"hero_id": hid, "name": "Hero%d" % hid, "lane_role": 1, "core": "radiance", "boots": "power_treads",
                "key_items": ["power_treads", "radiance"], "stages": [{"until": None, "mode": "x", "goal": "g",
                                                                      "items": ["radiance"]}], **extra}
        with open(os.path.join(self.authored, "%d.json" % hid), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def build(self, fake, **kw):
        with fake:
            return cat.build(self.root, authored_dir=self.authored, **kw)

    def current(self):
        return read(os.path.join(self.root, "current.json"))["version"]


class BuildCase(BuildBase):
    def test_thresholds_roles_and_key_items(self):
        bench = [brow(1, 1, 300), brow(1, 2, 199), brow(1, 3, 250, l10=(20, 25, 30)), brow(1, 4, 900),
                 brow(2, 3, 150)]
        timing = [trow(1, 1, "radiance", 150, 18.0), trow(1, 1, "manta", 90, 25.0), trow(1, 1, "blink", 60, 12.0),
                  trow(1, 1, "cheap", 300, 3.0), trow(1, 1, "power_treads", 270, 7.0),
                  trow(1, 1, "phase_boots", 60, 6.0), trow(1, 1, "skadi", 30, 30.0)]
        self.build(FakeOD(bench, timing))
        self.assertEqual(self.current(), "v1")
        index = read(os.path.join(self.root, "v1", "index.json"))
        self.assertEqual(list(index["heroes"]), ["1"])  # герой 2 ниже порога, 3 и 4 без ролей
        self.assertEqual(index["heroes"]["1"], {"name": "Hero1", "level": "auto", "roles": [1], "main_role": 1,
                                                "patches": ["7.42"]})
        pack = read(os.path.join(self.root, "v1", "heroes", "1.json"))
        self.assertEqual(list(pack["roles"]), ["1"])  # роль 2 (199 игр), 3 (крипы к 10-й 20) и 4 отсечены
        role = pack["roles"]["1"]
        self.assertEqual((role["n"], role["timing"]["radiance"], role["share"]["radiance"]), (300, 18.0, 0.5))
        # skadi 0.10 и blink 0.20 ниже 25%, cheap дешёвый; сапоги: power_treads 0.9 впереди phase_boots 0.2
        self.assertEqual((role["core"], role["boots"]), ("radiance", "power_treads"))
        self.assertEqual(role["key_items"], ["power_treads", "radiance", "manta"])
        self.assertEqual(pack["authored"], None)
        self.assertEqual(pack["sources"]["catalog"], "v1")

    def test_component_of_other_key_item_is_dropped(self):
        items = dict(ITEMS, yasha={"id": 11, "cost": 2050, "components": ["x"]},
                     manta={"id": 4, "cost": 4600, "components": ["yasha", "x"]})
        timing = [trow(1, 1, "yasha", 200, 14.0), trow(1, 1, "manta", 180, 19.0),
                  trow(1, 1, "radiance", 150, 18.0)]
        fake = FakeOD([brow(1, 1, 300)], timing)
        fake.get = lambda path, ttl=0: {"constants/heroes": HEROES, "constants/items": items,
                                        "constants/patch": PATCHES}[path]
        self.build(fake)
        role = read(os.path.join(self.root, "v1", "heroes", "1.json"))["roles"]["1"]
        self.assertEqual((role["core"], role["key_items"]), ("radiance", ["radiance", "manta"]))

    def test_authored_hero_below_threshold_keeps_own_role(self):
        self.author(2, lane_role=3)
        bench = [brow(2, 3, 50, l10=(20, 25, 30)), brow(2, 1, 400)]
        self.build(FakeOD(bench, []))
        pack = read(os.path.join(self.root, "v1", "heroes", "2.json"))
        self.assertEqual((pack["level"], pack["main_role"]), ("authored", 1))
        self.assertEqual(sorted(pack["roles"]), ["1", "3"])
        self.assertEqual(pack["authored"]["lane_role"], 3)

    def test_authored_falls_back_to_biggest_row(self):
        self.author(2, lane_role=2)
        self.build(FakeOD([brow(2, 1, 40, l10=(10, 12, 15)), brow(2, 3, 90, l10=(10, 12, 15))], []))
        pack = read(os.path.join(self.root, "v1", "heroes", "2.json"))
        self.assertEqual(list(pack["roles"]), ["3"])

    def test_failed_query_keeps_current(self):
        self.build(FakeOD([brow(1, 1, 300)], []))
        fake = FakeOD([], [], fail="Query read timeout")
        with self.assertRaises(RuntimeError):
            self.build(fake)
        self.assertEqual(fake.explorer_calls, 6)
        self.assertEqual(self.current(), "v1")
        self.assertEqual(sorted(os.listdir(self.root)), ["current.json", "v1"])

    def test_retry_recovers_and_other_errors_do_not_retry(self):
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError("remaining connection slots are reserved")
            return "ok"
        with patch.object(cat, "sleep", lambda s: None):
            self.assertEqual(cat.retry(flaky), "ok")
            with self.assertRaises(ValueError):
                cat.retry(lambda: (_ for _ in ()).throw(ValueError("bad sql")))
        self.assertEqual(len(calls), 3)

    def test_unknown_item_blocks_switch(self):
        self.build(FakeOD([brow(1, 1, 300)], []))
        self.author(1, key_items=["power_treads", "no_such_item"])
        with self.assertRaises(ValueError):
            self.build(FakeOD([brow(1, 1, 300)], []))
        self.assertEqual(self.current(), "v1")
        self.assertFalse(os.path.exists(os.path.join(self.root, "v2.tmp")))

    def test_check_rejects_broken_lh_and_missing_authored(self):
        self.build(FakeOD([brow(1, 1, 300)], []))
        folder = os.path.join(self.root, "v1")
        cat.check(folder, ITEMS, {})
        with self.assertRaises(ValueError):
            cat.check(folder, ITEMS, {5: {}})  # авторского героя в индексе нет
        path = os.path.join(folder, "heroes", "1.json")
        pack = read(path)
        pack["roles"]["1"]["lh"]["20"] = [1, 2]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(pack, f)
        with self.assertRaises(ValueError):
            cat.check(folder, ITEMS, {})

    def test_keeps_four_versions(self):
        for _ in range(6):
            self.build(FakeOD([brow(1, 1, 300)], []))
        self.assertEqual(self.current(), "v6")
        self.assertEqual(sorted(n for n in os.listdir(self.root) if n.startswith("v")), ["v3", "v4", "v5", "v6"])

    def test_chunks_of_twenty_heroes(self):
        many = {str(i): {"id": i, "localized_name": "H%d" % i, "name": "npc_dota_hero_h%d" % i} for i in range(1, 46)}
        fake = FakeOD([brow(7, 1, 300)], [])
        with patch.dict(HEROES, many, clear=True):
            self.build(fake)
        bench_calls = [s for s in fake.sqls if "unnest" not in s]  # по два окна патчей на пачку героев
        self.assertEqual([len(re.search(r"IN \(([\d,]+)\)", s).group(1).split(",")) for s in bench_calls],
                         [20, 20, 20, 20, 5, 5])

    def test_bench_sql_is_shared_with_update_bench(self):
        self.assertIn("pm.hero_id IN (1,2) AND m.start_time > 5 AND pm.lh_t IS NOT NULL", collect.bench_sql("1,2", 5))
        with tempfile.TemporaryDirectory() as tmp, patch.object(collect, "DATA", tmp), \
                patch.object(collect.od, "explorer", return_value=[]) as ex:
            collect.update_bench({"heroes": {"67": {"key_items": ["radiance"], "lane_role": 1}}}, force=True)
        self.assertTrue(ex.call_args_list[0].args[0].startswith("SELECT pm.hero_id, pm.lane_role, count(*) n"))


class PatchesAndBuildsCase(BuildBase):
    """Окна патчей (текущий, потом «+ предыдущий») и варианты сборки (design/builds-contract.md)."""

    def pack(self, hid=1):
        return read(os.path.join(self.root, self.current(), "heroes", "%d.json" % hid))

    def test_current_patch_is_last_released_and_enough_games_stay_in_it(self):
        fake = FakeOD([brow(1, 1, 300)], [])
        self.build(fake)
        pack = self.pack()
        self.assertEqual((pack["patches"], pack["roles"]["1"]["patches"]), (["7.42"], ["7.42"]))  # 7.43 не вышел
        self.assertEqual(pack["sources"]["bench"], "opendota explorer, турнирные матчи патча 7.42")
        self.assertTrue(all("mp.patch IN ('7.42')" in s or "mp.patch IN ('7.42','7.41')" in s for s in fake.sqls))
        # окно 365 дней заменено датой выхода предыдущего патча (7.41, 2020-03-24 00:50:59) минус трое суток
        since = calendar.timegm((2020, 3, 24, 0, 50, 59)) - 3 * 86400
        self.assertTrue(all("m.start_time > %d " % since in s for s in fake.sqls))

    def test_thin_current_patch_adds_the_previous_one(self):
        bench = {CUR: [brow(1, 1, 150), brow(1, 3, 260)], WIDE: [brow(1, 1, 410), brow(1, 3, 500)]}
        self.build(FakeOD(bench, [trow(1, 1, "radiance", 200, 18.0)]))
        pack = self.pack()
        self.assertEqual(pack["patches"], ["7.42", "7.41"])  # роль 1 взяла оба патча, роль 3 хватило одного
        self.assertEqual((pack["roles"]["1"]["n"], pack["roles"]["1"]["patches"]), (410, ["7.42", "7.41"]))
        self.assertEqual((pack["roles"]["3"]["n"], pack["roles"]["3"]["patches"]), (260, ["7.42"]))
        self.assertIn("(+7.41: мало игр)", pack["sources"]["bench"])
        self.assertEqual(read(os.path.join(self.root, "v1", "index.json"))["heroes"]["1"]["patches"], ["7.42", "7.41"])

    def test_role_without_enough_games_in_two_patches_is_dropped_unless_authored(self):
        bench = {CUR: [brow(1, 1, 50), brow(2, 1, 50)], WIDE: [brow(1, 1, 199), brow(2, 1, 199)]}
        self.author(2)
        self.build(FakeOD(bench, []))
        self.assertEqual(list(read(os.path.join(self.root, "v1", "index.json"))["heroes"]), ["2"])
        pack = self.pack(2)
        self.assertEqual((pack["roles"]["1"]["n"], pack["patches"]), (199, ["7.42", "7.41"]))  # авторский — несмотря на порог

    def test_variants_threshold_default_and_key_items(self):
        timing = [trow(1, 1, "radiance", 150, 18.0), trow(1, 1, "manta", 90, 25.0), trow(1, 1, "bfury", 60, 12.0),
                  trow(1, 1, "abyssal_blade", 28, 14.0), trow(1, 1, "power_treads", 270, 7.0),
                  trow(1, 1, "skadi", 20, 30.0)]
        builds = [brow2(1, 1, "radiance", "radiance", 150, 18.0, ncur=40), brow2(1, 1, "radiance", "manta", 70, 25.0),
                  brow2(1, 1, "radiance", "power_treads", 140, 7.0), brow2(1, 1, "radiance", "bfury", 30, 12.0),
                  brow2(1, 1, "bfury", "bfury", 60, 11.0), brow2(1, 1, "bfury", "skadi", 20, 20.0),
                  brow2(1, 1, "abyssal_blade", "abyssal_blade", 28, 14.0), brow2(1, 1, "manta", "manta", 40, 21.0)]
        fake = FakeOD([brow(1, 1, 300)], timing, builds=builds)
        self.build(fake)
        role = self.pack()["roles"]["1"]
        by_core = {v["core"]: v for v in role["builds"]}
        self.assertEqual(list(by_core), ["radiance", "bfury", "manta"])  # по убыванию n; abyssal 28 < 30 игр отброшен
        self.assertEqual((role["core"], by_core["radiance"].get("default")), ("radiance", True))
        self.assertTrue(all("default" not in by_core[c] for c in ("bfury", "manta")))
        r = by_core["radiance"]
        self.assertEqual((r["n"], r["share"], r["n_cur"]), (150, 0.5, 40))
        # доля предметов — от игр варианта: manta 70/150 ≥ 0,25, bfury 30/150 = 0,2 не ключевой, сапоги первыми
        self.assertEqual(r["key_items"], ["power_treads", "radiance", "manta"])
        self.assertEqual(r["timing"], {"power_treads": 7.0, "radiance": 18.0, "manta": 25.0})
        self.assertEqual(by_core["manta"]["share"], 0.13)  # 40 из 300 ≥ 8 %
        # SQL вариантов получил пул: radiance (0.50), manta (0.30), bfury (0.20); abyssal 28 игр не проходит
        sql = next(s for s in fake.sqls if "WITH pool" in s)
        self.assertIn("'1:1:bfury,manta,radiance'", sql)

    def test_variant_share_threshold_and_cap_of_four(self):
        timing = [trow(1, 1, k, 100, 15.0) for k in ("radiance", "manta", "skadi", "black_king_bar", "bfury", "abyssal_blade")]
        sizes = {"radiance": 100, "manta": 90, "skadi": 80, "black_king_bar": 70, "bfury": 60, "abyssal_blade": 23}
        builds = [brow2(1, 1, k, k, n, 15.0) for k, n in sizes.items()]
        self.build(FakeOD([brow(1, 1, 300)], timing, builds=builds))
        cores = [v["core"] for v in self.pack()["roles"]["1"]["builds"]]
        self.assertEqual(cores, ["radiance", "manta", "skadi", "black_king_bar"])  # не больше 4; abyssal 23/300 < 8 %
        self.build(FakeOD([brow(1, 1, 400)], timing, builds=[brow2(1, 1, "manta", "manta", 31, 20.0)]))
        self.assertEqual(self.pack()["roles"]["1"]["builds"], [])  # 31/400 < 8 %: вариантов нет, но поле есть

    def test_core_not_among_variants_gives_no_default(self):
        timing = [trow(1, 1, "radiance", 200, 18.0), trow(1, 1, "manta", 100, 25.0)]
        self.build(FakeOD([brow(1, 1, 300)], timing, builds=[brow2(1, 1, "manta", "manta", 100, 25.0)]))
        builds = self.pack()["roles"]["1"]["builds"]
        self.assertEqual([v["core"] for v in builds], ["manta"])
        self.assertFalse(any(v.get("default") for v in builds))

    def test_sql_without_patches_is_the_old_one_and_with_patches_filters_by_them(self):
        old = collect.bench_sql("1,2", 5)
        self.assertNotIn("match_patch", old)
        self.assertIn("FROM matches m JOIN player_matches pm ON m.match_id = pm.match_id WHERE pm.hero_id IN (1,2) "
                      "AND m.start_time > 5 AND pm.lh_t IS NOT NULL GROUP BY 1, 2", old)
        self.assertNotIn("match_patch", collect.timing_sql("1", ["radiance"], 5))
        for sql in (collect.bench_sql("1", 5, ["7.42", "7.41"]), collect.timing_sql("1", ["radiance"], 5, ["7.42", "7.41"])):
            self.assertIn("JOIN match_patch mp ON mp.match_id = m.match_id", sql)
            self.assertIn("mp.patch IN ('7.42','7.41')", sql)
        with self.assertRaises(ValueError):
            collect.bench_sql("1", 5, ["7.42'; drop"])
        pool = {(1, 1): ["manta", "radiance"], (1, 3): []}
        sql = collect.builds_sql("1", ["radiance", "manta"], 5, ["7.42"], pool)
        self.assertIn("ARRAY['1:1:manta,radiance']", sql)
        self.assertIn("DISTINCT ON (p.match_id, p.hero_id, p.lane_role)", sql)
        self.assertIn("ORDER BY p.match_id, p.hero_id, p.lane_role, p.t, p.it", sql)  # при равной секунде — по ключу

    def test_long_explorer_request_is_split_by_heroes(self):
        calls = []
        with patch.object(od, "explorer", lambda sql: calls.append(sql) or [{"hero_id": 0}]), \
                patch.object(cat, "URL_MAX", 60):
            rows = cat.explorer_split(lambda hs: "SELECT " + ",".join(str(h) for h in hs), [1, 2, 3, 4])
        self.assertEqual(len(rows), 1)
        calls.clear()
        with patch.object(od, "explorer", lambda sql: calls.append(sql) or [{"hero_id": 0}]), \
                patch.object(cat, "URL_MAX", 20):
            rows = cat.explorer_split(lambda hs: "SELECT " + ",".join(str(h) for h in hs) + " FROM x", [1, 2, 3, 4])
        self.assertEqual((len(calls), len(rows)), (4, 4))

    def test_check_rejects_unknown_core_in_builds(self):
        timing = [trow(1, 1, "radiance", 200, 18.0)]
        self.build(FakeOD([brow(1, 1, 300)], timing, builds=[brow2(1, 1, "radiance", "radiance", 200, 18.0)]))
        folder = os.path.join(self.root, "v1")
        cat.check(folder, ITEMS, {})
        path = os.path.join(folder, "heroes", "1.json")
        pack = read(path)
        pack["roles"]["1"]["builds"][0]["core"] = "no_such_item"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(pack, f)
        with self.assertRaises(ValueError):
            cat.check(folder, ITEMS, {})


def pack_for(role_n=300, authored=None, roles=None):
    base = {"lane_role": 1, "n": role_n, "lh": {"10": [50, 58, 65], "20": [130, 150, 170], "30": [240, 280, 310]},
            "gpm": [500, 600], "deaths": {"win": 3.2, "loss": 6.0}, "timing": {"radiance": 18.0}, "share": {"radiance": 0.5},
            "boots": "power_treads", "core": "radiance", "key_items": ["power_treads", "radiance"]}
    roles = roles or {"1": base, "3": {**base, "lane_role": 3, "n": 100, "core": "blink"}}
    return {"hero_id": 5, "name": "Five", "level": "authored" if authored else "auto", "roles": roles,
            "main_role": 1, "authored": authored}


class HeroConfigCase(unittest.TestCase):
    def test_auto_hero(self):
        hcfg, bench = catalog_pack.hero_config(pack_for(), 3)
        self.assertEqual((hcfg["lane_role"], hcfg["core"], hcfg["stages"], hcfg["name"]), (3, "blink", [], "Five"))
        self.assertEqual(sorted(bench), ["deaths", "gpm", "lane_role", "lh", "n", "share", "timing"])  # v1: без builds
        self.assertEqual(bench["n"], 100)

    def test_role_missing_in_pack_goes_to_main_role(self):
        hcfg, bench = catalog_pack.hero_config(pack_for(), 2)
        self.assertEqual((hcfg["lane_role"], bench["lane_role"], hcfg["core"]), (1, 1, "radiance"))
        self.assertEqual(catalog_pack.hero_config(pack_for(), None)[0]["lane_role"], 1)

    def test_authored_hero(self):
        auth = {"hero_id": 5, "name": "Five", "lane_role": 3, "core": "blink", "boots": "phase_boots",
                "key_items": ["phase_boots", "blink"], "stages": [{"until": None}]}
        hcfg, bench = catalog_pack.hero_config(pack_for(authored=auth), 1)  # роль игрока авторского не меняет
        self.assertEqual((hcfg["lane_role"], hcfg["core"], hcfg["boots"], hcfg["stages"]), (3, "blink", "phase_boots", [{"until": None}]))
        self.assertEqual(bench["lane_role"], 3)
        auth["lane_role"] = 2  # роли 2 в пакете нет: берётся main_role, rules честно напишет про эталон
        hcfg, bench = catalog_pack.hero_config(pack_for(authored=auth))
        self.assertEqual((hcfg["lane_role"], bench["lane_role"]), (2, 1))
        self.assertEqual(rules.bench_role_note(bench, hcfg), " (эталон: лёгкая линия)")

    def test_consumers_survive_empty_stages_and_no_core(self):
        hcfg = {"name": "X", "lane_role": 2, "core": None, "boots": None, "key_items": [], "stages": []}
        bench = {"lane_role": 2, "n": 300, "lh": {"10": [50, 58, 65], "20": [130, 150, 170], "30": [240, 280, 310]},
                 "gpm": [500, 600], "deaths": {"win": 3.0, "loss": 6.0}, "timing": {}, "share": {}}
        m = {"id": 1, "t": 5, "hero": 5, "win": True, "dur": 1800, "k": 1, "d": 2, "a": 3, "lh": 200, "gpm": 450,
             "lh5": [10, 40, 60, 90, 120, 150], "buys": {}, "items": [], "en": [], "parsed": True, "ranked": True}
        flags = rules.flags(m, hcfg, bench, None, str, str)
        self.assertIsInstance(flags, list)
        block = collect.hero_block("5", hcfg, [m], bench, {})
        self.assertTrue(block["goals"])
        facts = ai.facts_for({**m, "flags": flags}, hcfg, bench, block["series"], {}, {})
        self.assertEqual(facts["role"], "pos2")
        self.assertEqual(ai.facts_for({**m, "flags": []}, {**hcfg, "lane_role": 3}, None, [], {}, {})["role"], "pos3")


class PoolCase(unittest.TestCase):
    """collect в режиме каталога: пул из топ-5 героев с пакетами, explorer не вызывается."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.root = os.path.join(self.tmp, "_catalog")
        folder = os.path.join(self.root, "v3")
        heroes = {}
        for hid in (1, 2, 3, 4, 5, 6, 7):
            pack = pack_for()
            pack["hero_id"] = hid
            heroes[str(hid)] = {"name": "H%d" % hid, "level": "auto", "roles": [1, 3], "main_role": 1}
            if hid != 7:  # у героя 7 пакета нет, хотя игр на нём больше всех
                cat.write_json(os.path.join(folder, "heroes", "%d.json" % hid), pack)
        cat.write_json(os.path.join(folder, "index.json"), {"version": "v3", "heroes": heroes})
        cat.write_json(os.path.join(self.root, "current.json"), {"version": "v3", "built": 1})
        self.cfg_path = os.path.join(self.tmp, "config.json")
        self.cfg = {"players": [{"account_id": 1, "name": "A", "mmr_anchor": 2800, "anchor_time": 0, "mmr_target": 4000, "mmr_per_game": 25}], "heroes": {}, "catalog": self.root,
                    "detail_days": 400, "parse_request_days": 10}
        cat.write_json(self.cfg_path, self.cfg)

    def games(self, spec_):
        recent = int(time.time()) - 3600  # список матчей общий для пула героев и сбора: даты нужны для окна 60 суток
        return [{"hero_id": h, "lane_role": r, "start_time": recent} for h, rs in spec_.items() for r in rs]

    def run_main(self, matches):
        data = os.path.join(self.tmp, "data")

        self.requests = []

        def get(path, ttl=0):
            self.requests.append((path, ttl))
            if path.startswith("constants/heroes"):
                return HEROES
            if path.startswith("constants/items"):
                return ITEMS
            if path.startswith("players/1/matches"):  # один список: пул героев и сбор берут его же
                return matches
            return {"rank_tier": None}

        with patch.dict(os.environ, {"DOTA_CONFIG": self.cfg_path}), patch.object(collect, "DATA", data), \
                patch.object(collect.od, "get", side_effect=get), \
                patch.object(collect.od, "explorer", side_effect=AssertionError("explorer")), \
                patch.object(collect, "update_bench", side_effect=AssertionError("update_bench")), \
                patch.object(collect.sys, "argv", ["collect.py"]), redirect_stdout(io.StringIO()):
            collect.main()
        return data

    def test_pool_top5_with_packs_only(self):
        matches = self.games({7: [1] * 20, 1: [1] * 9, 2: [3, 3, 1, 3], 3: [None, 2, 2, 1], 4: [1] * 6, 5: [1] * 2,
                              6: [1] * 2})
        data = self.run_main(matches)
        cfg = read(self.cfg_path)
        self.assertEqual(list(cfg["heroes"]), ["1", "4", "2", "3", "5"])  # 6 вышел за пять, 7 без пакета
        self.assertEqual(cfg["catalog_version"], "v3")
        self.assertEqual(cfg["catalog"], self.root)
        self.assertEqual(cfg["heroes"]["2"]["lane_role"], 3)  # самая частая роль игрока на герое
        self.assertEqual(cfg["heroes"]["3"]["lane_role"], 1)  # роли 2 в пакете нет -> main_role
        bench = read(os.path.join(data, "bench.json"))
        self.assertEqual((bench["source"], bench["catalog_version"]), ("catalog v3", "v3"))
        self.assertEqual(list(bench["heroes"]), ["1", "4", "2", "3", "5"])
        self.assertEqual(bench["heroes"]["2"]["lane_role"], 3)
        snap = read(os.path.join(data, "p1.json"))
        self.assertEqual(snap["catalog_version"], "v3")
        self.assertEqual(list(snap["heroes"]), ["1", "4", "2", "3", "5"])

    def test_snapshot_is_written_once_with_catalog_version_after_profile(self):
        writes = []
        real = collect.od.atomic_write_json

        def spy(path, *args, **kwargs):
            writes.append(os.path.basename(path))
            return real(path, *args, **kwargs)

        with patch.object(collect.od, "atomic_write_json", side_effect=spy):
            data = self.run_main(self.games({1: [1] * 3}))
        self.assertEqual(1, writes.count("p1.json"))  # раньше collect_player и main писали снимок по очереди
        self.assertEqual(["account_id", "name", "updated", "rules_version", "overview", "heroes", "matches", "state",
                          "catalog_version"], list(read(os.path.join(data, "p1.json"))))

    def test_one_match_list_and_cached_profile_per_run(self):
        self.run_main(self.games({1: [1] * 3}))
        lists = [path for path, _ in self.requests if path.startswith("players/1/matches")]
        self.assertEqual(1, len(lists))  # раньше ещё date=60 для пула
        self.assertNotIn("date=60", lists[0])
        self.assertEqual([("players/1", collect.PROFILE_TTL)], [r for r in self.requests if r[0] == "players/1"])

    def test_pool_counts_only_the_last_60_days_of_the_shared_list(self):
        rows = self.games({1: [1] * 3, 2: [1] * 2})
        old = int(time.time()) - 61 * 86400
        rows += [{"hero_id": 2, "lane_role": 1, "start_time": old}] * 9 + [{"hero_id": 3, "lane_role": 1}] * 9  # вне окна / без даты
        self.run_main(rows)
        self.assertEqual(["1", "2"], list(read(self.cfg_path)["heroes"]))

    def test_manual_pool_from_cabinet(self):
        self.cfg["pool"] = [{"hero_id": 3, "role": 3}, {"hero_id": 7}, {"hero_id": 3}, {"hero_id": 1, "role": None}]
        cat.write_json(self.cfg_path, self.cfg)
        data = self.run_main(self.games({4: [1] * 9}))  # частые игры на 4 не важны: список свой
        cfg = read(self.cfg_path)
        self.assertEqual(list(cfg["heroes"]), ["3", "1"])  # 7 без пакета, повтор 3 пропущен
        self.assertEqual((cfg["heroes"]["3"]["lane_role"], cfg["heroes"]["1"]["lane_role"]), (3, 1))
        self.assertEqual(list(read(os.path.join(data, "bench.json"))["heroes"]), ["3", "1"])

    def test_manual_build_reaches_snapshot_config_and_const(self):
        self.cfg["pool"] = [{"hero_id": 3, "role": 1, "build": "skadi"}, {"hero_id": 1, "role": 1}]
        cat.write_json(self.cfg_path, self.cfg)
        data = self.run_main(self.games({3: [1] * 2}))
        cfg = read(self.cfg_path)
        self.assertEqual((cfg["heroes"]["3"]["build_manual"], "build_manual" in cfg["heroes"]["1"]), ("skadi", False))
        snap = read(os.path.join(data, "p1.json"))["heroes"]
        # skadi в пакете нет: вне каталога, у профи нет тайминга, своих покупок нет
        self.assertEqual(snap["3"]["build"], {"core": "skadi", "source": "manual", "n": 0, "catalog": False, "timing": None})
        self.assertEqual(snap["1"]["build"], {"core": "radiance", "source": "default", "n": 0, "catalog": True, "timing": 18.0})
        const = read(os.path.join(data, "const.json"))
        self.assertEqual([const["cfg_heroes"]["3"]["core"], const["cfg_heroes"]["1"]["core"]], ["skadi", "radiance"])
        self.assertIn("skadi", const["items"])
        self.assertEqual(const["costs"]["skadi"], 5300)

    def test_manual_pool_all_gone_from_catalog_falls_back_to_auto(self):
        self.cfg["pool"] = [{"hero_id": 7}, {"hero_id": 99}]
        cat.write_json(self.cfg_path, self.cfg)
        self.run_main(self.games({4: [1] * 9, 2: [3] * 2}))
        self.assertEqual(list(read(self.cfg_path)["heroes"]), ["4", "2"])

    def test_empty_pool(self):
        data = self.run_main(self.games({7: [1] * 5}))
        self.assertEqual(read(self.cfg_path)["heroes"], {})
        snap = read(os.path.join(data, "p1.json"))
        self.assertEqual((snap["heroes"], snap["catalog_version"]), ({}, "v3"))
        self.assertEqual(read(os.path.join(data, "bench.json"))["heroes"], {})

    def test_without_catalog_file_old_path_is_used(self):
        os.unlink(os.path.join(self.root, "current.json"))
        self.assertIsNone(collect.catalog_mode(read(self.cfg_path)))
        self.assertIsNone(collect.catalog_mode({"heroes": {}}))


class EqualFlagsCase(unittest.TestCase):
    """Каталог с авторской частью даёт для героя 67 тот же hcfg/эталон и те же флаги, что config.json + bench.json."""

    def test_same_as_config_and_bench(self):
        config = read(os.path.join(ROOT, "config.json"))
        bench_old = read(os.path.join(ROOT, "docs", "data", "bench.json"))["heroes"]["67"]
        auth = read(os.path.join(ROOT, "catalog", "authored", "67.json"))
        hc = config["heroes"]["67"]
        self.assertEqual({k: auth[k] for k in ("name", "lane_role", "core", "boots", "key_items", "stages")}, hc)

        r = {"hero_id": 67, "lane_role": bench_old["lane_role"], "n": bench_old["n"], "g50": bench_old["gpm"][0],
             "g75": bench_old["gpm"][1], "dw": bench_old["deaths"]["win"], "dl": bench_old["deaths"]["loss"]}
        for mm, q in ((10, 0), (20, 0), (30, 0)):
            for i, p in enumerate((50, 75, 90)):
                r["l%d_%d" % (mm, p)] = bench_old["lh"][str(mm)][i]
        trows = [{"hero_id": 67, "lane_role": r["lane_role"], "it": k, "med": v * 60,
                  "n": round(bench_old["share"][k] * r["n"])} for k, v in bench_old["timing"].items()]
        items = {k: {"id": i, "cost": 3000, "components": ["x"]} for i, k in enumerate(
            set(hc["key_items"]) | set(bench_old["timing"]), 1)}
        items.update(power_treads={"id": 900, "cost": 1400})
        heroes = {"67": {"id": 67, "localized_name": "Spectre", "name": "npc_dota_hero_spectre"}}
        with tempfile.TemporaryDirectory() as tmp:
            authored_dir = os.path.join(tmp, "a")
            os.makedirs(authored_dir)
            with open(os.path.join(authored_dir, "67.json"), "w", encoding="utf-8") as f:
                json.dump(auth, f)

            def get(path, ttl=0):
                return {"constants/heroes": heroes, "constants/items": items, "constants/patch": PATCHES}[path]
            root = os.path.join(tmp, "_catalog")
            with patch.object(od, "get", get), patch.object(
                    od, "explorer", lambda sql: [] if "WITH pool" in sql else trows if "unnest" in sql else [r]):
                cat.build(root, authored_dir=authored_dir)
            folder, _ = catalog_pack.load_current(root)
            hcfg, bench_h = catalog_pack.hero_config(catalog_pack.load_hero(folder, 67), 1)
        self.assertEqual({k: v for k, v in bench_h.items() if k not in ("patches", "builds", "n_cur")}, bench_old)
        self.assertEqual(bench_h["patches"], ["7.42"])
        for k in ("name", "lane_role", "core", "boots", "key_items", "stages"):
            self.assertEqual(hcfg[k], hc[k], k)

        snapshot = read(os.path.join(ROOT, "docs", "data", "p149662075.json"))
        matches = [m for m in snapshot["matches"] if m["hero"] == 67 and not m.get("lite")]
        self.assertTrue(matches)
        hn = lambda k: k
        for m in matches:
            old = rules.flags(m, hc, bench_old, 500, hn, hn)
            new = rules.flags(m, hcfg, bench_h, 500, hn, hn)
            self.assertEqual(old, new)


class PipelineCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = type("C", (), {"data": os.path.join(tmp.name, "data")})()
        self.user = {"account_id": 7, "name": "Z", "created": 5, "config_json": "{}"}

    def test_write_config_without_catalog_copies_heroes(self):
        conf = read(pipeline.write_config(self.cfg, self.user))
        self.assertEqual(sorted(conf["heroes"]), ["104", "44", "67", "8"])
        self.assertNotIn("catalog", conf)

    def test_write_config_with_catalog(self):
        root = os.path.join(self.cfg.data, "_catalog")
        cat.write_json(os.path.join(root, "current.json"), {"version": "v1", "built": 1})
        conf = read(pipeline.write_config(self.cfg, self.user))
        self.assertEqual((conf["heroes"], conf["catalog"]), ({}, root))
        self.assertEqual(conf["players"][0]["account_id"], 7)
        self.assertIn("goals", conf)

    def test_schedule_and_handler(self):
        import sqlite3
        from server import db as dbm
        db = dbm.connect(os.path.join(self.cfg.data + "x.db"))
        dbm.migrate(db)
        self.addCleanup(db.close)
        now = 10 ** 9
        pipeline.schedule(db, now, self.cfg)
        self.assertEqual([r["key"] for r in db.execute("SELECT key FROM jobs WHERE kind='catalog_refresh'")], ["weekly"])
        db.execute("DELETE FROM jobs")
        root = os.path.join(self.cfg.data, "_catalog")
        cat.write_json(os.path.join(root, "current.json"), {"version": "v1", "built": now - 3 * 86400})
        pipeline.schedule(db, now, self.cfg)
        self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
        cat.write_json(os.path.join(root, "current.json"), {"version": "v1", "built": now - 8 * 86400})
        pipeline.schedule(db, now, self.cfg)
        self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE kind='catalog_refresh'").fetchone()[0], 1)
        ran = []
        handlers = pipeline.handlers(self.cfg, run_catalog=lambda cfg: ran.append(cfg))
        handlers["catalog_refresh"]({"key": "weekly"})
        self.assertEqual(ran, [self.cfg])


if __name__ == "__main__":
    unittest.main()
