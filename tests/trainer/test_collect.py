import io
import os
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tracker import collect, rules

PLAYER = {"account_id": 1, "name": "Alex", "mmr_anchor": 2800, "anchor_time": 0,
          "mmr_target": 4000, "mmr_per_game": 25}
CFG = {"heroes": {"67": {"core": "radiance", "boots": "power_treads"}}, "detail_days": 400, "parse_request_days": 10}


HERO_CFG = {"core": "radiance", "boots": "power_treads", "lane_role": 1, "key_items": ["radiance"]}
MAIN_CFG = {**CFG, "players": [PLAYER], "heroes": {"67": HERO_CFG}}


def row(mid):
    return {"match_id": mid, "hero_id": 67, "player_slot": 0, "start_time": 10,
            "radiant_win": None, "lobby_type": 7, "duration": 1800, "deaths": None, "gold_per_min": None}


def detail(mid):
    return {"match_id": mid, "start_time": 10, "lobby_type": 7, "version": 22, "radiant_win": True, "duration": 1800,
            "players": [{**row(mid), "account_id": 1, "lh_t": [0, 1], "gold_reasons": {"12": 50}}]}


class CollectTest(unittest.TestCase):
    def collect(self, rows, details, *, old=None, refetch=None, cfg=CFG, prof=None):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "p1.json"
            if old is not None:
                collect.save(path, {"matches": old})

            def get(url, ttl=0):
                if "/matches?" in url:
                    return rows
                if url.startswith("matches/"):
                    return details[int(url.split("/")[1])]
                return prof if prof is not None else {"rank_tier": None}

            with patch.object(collect, "DATA", tmp), patch.object(collect.od, "get", side_effect=get) as requests:
                out, refetched = collect.collect_player(PLAYER, cfg, {}, {}, {}, {}, refetch)
            return out, refetched, [call.args[0] for call in requests.call_args_list]

    def test_collect_uses_configured_deaths_goal(self):
        match = detail(1)
        match["players"][0]["deaths"] = 5
        out, _, _ = self.collect([row(1)], {1: match}, refetch={1}, cfg={**CFG, "goals": {"deaths_max": 6}})
        goal = out["heroes"]["67"]["goals"][-1]
        self.assertEqual((goal["target"], goal["value"], goal["ok"]), (6, 5, True))

    def test_snapshot_has_profile_only_when_source_gave_strings(self):
        info = {"personaname": "Remi", "avatarmedium": "https://avatars.steamstatic.com/h_medium.jpg", "avatar": 5}
        out, _, _ = self.collect([], {}, prof={"rank_tier": None, "profile": info})
        self.assertEqual(out["profile"], {"name": "Remi", "avatar": "https://avatars.steamstatic.com/h_medium.jpg"})
        out, _, _ = self.collect([], {}, prof={"rank_tier": None, "profile": {"personaname": None}})
        self.assertNotIn("profile", out)
        self.assertNotIn("profile", self.collect([], {})[0])

    def test_missing_player_in_match_keeps_lite_with_unknown_outcome(self):
        out, _, _ = self.collect([row(1)], {1: {"players": []}}, refetch={1})
        self.assertTrue(out["matches"][0]["lite"])
        self.assertIsNone(out["matches"][0]["win"])
        self.assertEqual(out["overview"]["mmr"]["l"], 0)

    def test_explicit_refresh_precedes_backfill_and_can_use_match_endpoint(self):
        legacy = collect.lite(row(2), {})
        legacy.pop("lite")
        legacy["parsed"] = True
        with patch.object(collect, "MAX_FETCH", 1):
            out, refetched, requests = self.collect([row(2), row(3)], {1: detail(1)}, old=[legacy], refetch={1})
        self.assertEqual(refetched, {1})
        self.assertEqual([url for url in requests if url.startswith("matches/")], ["matches/1"])
        target = next(match for match in out["matches"] if match["id"] == 1)
        self.assertEqual(target["gsrc"]["kill"], 50)
        self.assertTrue(target["win"])

    def test_max_fetch_from_player_config_limits_backfill(self):
        recent = int(time.time()) - 3600  # старше detail_days подробно не качаются
        rows = [{**row(mid), "start_time": recent} for mid in (1, 2, 3, 4)]
        details = {mid: {**detail(mid), "start_time": recent} for mid in (1, 2, 3, 4)}
        _, _, requests = self.collect(rows, details, cfg={**CFG, "max_fetch": 2})
        self.assertEqual(len([u for u in requests if u.startswith("matches/")]), 2)  # свежие первыми: 4 и 3
        self.assertEqual([u for u in requests if u.startswith("matches/")], ["matches/4", "matches/3"])
        _, _, requests = self.collect(rows, details)  # без ключа — константа MAX_FETCH (150)
        self.assertEqual(len([u for u in requests if u.startswith("matches/")]), 4)
        with patch.object(collect, "MAX_FETCH", 1):
            _, _, requests = self.collect(rows, details, cfg={**CFG, "max_fetch": "много"})  # мусор — тоже константа
        self.assertEqual(len([u for u in requests if u.startswith("matches/")]), 1)

    def test_backfill_migrates_parsed_record_even_outside_detail_window(self):
        legacy = collect.lite(row(2), {})
        legacy.pop("lite")
        legacy["parsed"] = True
        out, _, _ = self.collect([row(2)], {2: detail(2)}, old=[legacy])
        self.assertEqual(out["matches"][0]["dv"], collect.DETAIL_VERSION)
        self.assertEqual(out["matches"][0]["gsrc"]["kill"], 50)

    def test_reached_mmr_target_is_zero_games(self):
        player = {**PLAYER, "mmr_anchor": 4010}
        self.assertEqual(collect.mmr_block(player, [], {})["games_needed"], 0)


    def test_refetch_writes_successful_matches_even_when_another_detail_fails(self):
        def get(path, ttl=0):
            if "/matches?" in path:
                return [row(1), row(2)]
            if path == "matches/1":
                raise OSError("детали недоступны")
            return detail(2) if path == "matches/2" else {}

        with TemporaryDirectory() as tmp, patch.object(collect, "ROOT", tmp), patch.object(collect, "DATA", tmp), \
                patch.object(collect, "update_bench", return_value={}), \
                patch.object(collect, "constants", return_value=({}, {}, {})), \
                patch.object(collect.od, "get", side_effect=get), \
                patch("sys.argv", ["collect.py", "--refetch", "1,2"]), redirect_stdout(io.StringIO()) as out:
            collect.save(Path(tmp) / "config.json", MAIN_CFG)
            collect.main()
            matches = collect.load(Path(tmp) / "p1.json", {})["matches"]
        self.assertEqual({m["id"]: m.get("parsed") for m in matches}, {1: None, 2: True})
        self.assertEqual(out.getvalue().splitlines()[-1], "refetched: [2]")

    def test_opendota_limit_stops_the_run_but_keeps_what_was_fetched(self):
        od = collect.od  # модуль, который видит collect (плоский импорт): его класс исключения
        seen = []

        now = int(__import__("time").time()) - 3600  # свежие матчи: детали качаются

        def get(path, ttl=0):
            if "/matches?" in path:
                return [{**row(n), "start_time": now} for n in range(1, 6)]
            seen.append(path)
            if path == "matches/5":
                return {**detail(5), "start_time": now}
            raise od.OpenDotaLimit("лимит")

        old = {"account_id": 1, "profile": {"name": "Alex", "avatar": "a.jpg"}, "overview": {"mmr": {"medal": "Legend I"}}}
        with TemporaryDirectory() as tmp, patch.object(collect, "DATA", tmp),                 patch.object(collect.od, "get", side_effect=get), patch.object(collect.od, "cached", return_value=None),                 redirect_stdout(io.StringIO()):
            collect.save(Path(tmp) / "p1.json", old)
            with self.assertRaises(od.OpenDotaLimit):
                collect.collect_player(PLAYER, CFG, {}, {}, {}, {}, None)
            snap = collect.load(Path(tmp) / "p1.json", {})
        # докачка встала на первом отказе (матч 4), профиль не запрашивался; скачанный матч 5 не потерян
        self.assertEqual(["matches/5", "matches/4"], seen)
        self.assertEqual({5: True}, {m["id"]: m.get("parsed") for m in snap["matches"] if not m.get("lite")})
        # медаль и имя — из прежнего снимка, а не пустые
        self.assertEqual(old["profile"], snap["profile"])
        self.assertEqual(old["overview"]["mmr"], snap["overview"]["mmr"])

    def test_limit_on_parse_request_stops_only_requests(self):
        od = collect.od  # модуль, который видит collect (плоский импорт): его класс исключения
        posts = []

        def post(path):
            posts.append(path)
            raise od.OpenDotaLimit("лимит заказов")

        now = int(__import__("time").time()) - 3600

        def get(path, ttl=0):
            if "/matches?" in path:
                return [{**row(1), "start_time": now}, {**row(2), "start_time": now}]
            if path.startswith("matches/"):
                d = {**detail(int(path.split("/")[1])), "start_time": now, "version": None}
                d["players"] = [{k: v for k, v in d["players"][0].items() if k not in ("lh_t", "gold_reasons")}]
                return d  # неразобранный — сборщик закажет разбор
            return {"profile": {"personaname": "Alex"}}

        cfg = CFG
        with TemporaryDirectory() as tmp, patch.object(collect, "DATA", tmp),                 patch.object(collect.od, "get", side_effect=get), patch.object(collect.od, "post", side_effect=post),                 redirect_stdout(io.StringIO()):
            collect.collect_player(PLAYER, cfg, {}, {}, {}, {}, None)
            snap = collect.load(Path(tmp) / "p1.json", {})
        self.assertEqual(1, len(posts))  # после отказа заказов больше нет, но сбор дошёл до конца
        self.assertEqual({1, 2}, {m["id"] for m in snap["matches"]})

    def test_main_exits_with_the_limit_message_and_no_traceback(self):
        import subprocess
        import sys
        from tracker import od
        with TemporaryDirectory() as tmp:
            Path(tmp, od.COOLDOWN_FILE).write_text('{"until": 9999999999, "strikes": 1}', encoding="utf-8")
            collect.save(Path(tmp) / "config.json", MAIN_CFG)
            env = {**os.environ, "DOTA_OD_CACHE": tmp, "DOTA_DATA": tmp, "DOTA_CONFIG": str(Path(tmp) / "config.json"),
                   "PYTHONIOENCODING": "utf-8"}
            run = subprocess.run([sys.executable, os.path.join(collect.ROOT, "tracker", "collect.py")], env=env,
                                 capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(1, run.returncode)
        self.assertIn("лимит запросов исчерпан", run.stderr)
        self.assertNotIn("Traceback", run.stderr)

    def test_const_includes_all_heroes_even_without_matches(self):
        heroes = {"2": {"id": 2, "localized_name": "Axe", "name": "npc_dota_hero_axe", "img": "/axe.png?2"},
                  "67": {"id": 67, "localized_name": "Spectre", "name": "npc_dota_hero_spectre"},
                  "8": {"id": 8, "localized_name": "Juggernaut", "name": "npc_dota_hero_juggernaut"}}

        def get(path, **_):
            if path == "constants/heroes":
                return heroes
            return [row(1)] if "/matches?" in path else {}

        with TemporaryDirectory() as tmp, patch.object(collect, "ROOT", tmp), patch.object(collect, "DATA", tmp), \
                patch.object(collect, "update_bench", return_value={}), \
                patch.object(collect.od, "get", side_effect=get), \
                patch("sys.argv", ["collect.py"]), redirect_stdout(io.StringIO()):
            collect.save(Path(tmp) / "config.json", MAIN_CFG)
            collect.main()
            const = collect.load(Path(tmp) / "const.json", {})
            self.assertEqual(const["heroes"], {"2": ["Axe", "/axe.png"], "67": ["Spectre", ""],
                                               "8": ["Juggernaut", ""]})

    def test_lobby_mmr_filters_missing_after_taking_ten_ranked(self):
        matches = [{"t": t, "ranked": True, "lobby_mmr": 4000 if t == 0 else None if t == 10 else 3000}
                   for t in range(11)]
        matches.append({"t": 11, "ranked": False, "lobby_mmr": 5000})
        mmr = collect.mmr_block(PLAYER, matches, {})
        self.assertEqual((mmr["lobby_mmr"], mmr["lobby_n"]), (3000, 9))

    def test_ranked_dire_loss_and_win_change_mmr_in_opposite_directions(self):
        for radiant_win, delta in ((True, -25), (False, 25)):
            with self.subTest(radiant_win=radiant_win):
                match = collect.lite({**row(1), "player_slot": 128, "radiant_win": radiant_win}, {})
                self.assertEqual(collect.mmr_block(PLAYER, [match], {})["est_raw"], PLAYER["mmr_anchor"] + delta)

    def test_goals_use_five_known_values_per_minute(self):
        matches = [{"id": t, "t": t, "win": True, "ranked": True, "gpm": 500, "d": 2,
                    "lh5": [None, 20 if t != 7 else None, None, 10 * t if t != 6 else None,
                            None, 100 * t if t in (1, 2, 4) else None]} for t in range(1, 8)]
        bench = {"lh": {str(t): [50, 70, 100] for t in (10, 20, 30)}, "timing": {}}
        goals = {g["key"]: g for g in collect.hero_block("67", HERO_CFG, matches, bench, {})["goals"]}
        self.assertEqual((goals["lh20"]["value"], goals["lh20"].get("n")), (42, 5))
        self.assertEqual((goals["lh30"]["value"], goals["lh30"].get("n")), (233.3, 3))


TURBO = 23


class GameModeTest(unittest.TestCase):
    """Turbo и другие особые режимы не попадают в цели, флаги, сборку и позицию героя (ключ gm в матче)."""
    collect = CollectTest.collect

    def recent(self, mid, **kw):
        return {**row(mid), "start_time": int(time.time()) - 3600 - mid, "lobby_type": 0, "game_mode": 22, **kw}

    def test_list_asks_for_game_mode_and_turbo_match_stays_lite_without_detail_request(self):
        self.assertIn("project=game_mode", collect.list_query(1))
        out, _, requests = self.collect([self.recent(1), self.recent(2, game_mode=TURBO)],
                                        {1: {**detail(1), "game_mode": 22, "start_time": self.recent(1)["start_time"]}})
        by_id = {m["id"]: m for m in out["matches"]}
        self.assertEqual(requests.count("matches/1"), 1)
        self.assertNotIn("matches/2", requests)                # подробности Turbo не качаем: бюджет OpenDota общий
        self.assertEqual((by_id[2]["gm"], by_id[2]["lite"]), (TURBO, True))
        self.assertNotIn("gm", by_id[1])                       # у обычной игры ключа нет — файл не растёт

    def test_old_detailed_record_gets_mode_from_the_list_without_refetch_and_leaves_goals(self):
        def old(mid, buys, d):
            m = collect.lite(self.recent(mid), {})
            m.pop("lite")
            m.update(parsed=True, dv=collect.DETAIL_VERSION, buys=buys, d=d, lh5=[10, 40, 60, 90, 120, 150], gpm=600,
                     win=True, fetched=1)
            return m
        saved = [old(1, {"radiance": 18.0}, 3), old(2, {"radiance": 19.0}, 2),
                 old(3, {"diffusal_blade": 4.7, "desolator": 8.0}, 12)]      # третий — Turbo, но в записи режима ещё нет
        hero = {"67": {**HERO_CFG, "lane_role": 1}}
        listing = [self.recent(1), self.recent(2), self.recent(3, game_mode=TURBO)]
        cfg = {**CFG, "heroes": hero}
        out, _, requests = self.collect(listing, {}, old=saved, cfg=cfg)
        self.assertEqual([u for u in requests if u.startswith("matches/")], [])        # перекачки ради поля нет
        by_id = {m["id"]: m for m in out["matches"]}
        self.assertEqual(by_id[3]["gm"], TURBO)
        self.assertEqual((by_id[3]["flags"], by_id[3]["rv"]), ([], rules.RULES_VERSION))
        block = out["heroes"]["67"]
        self.assertEqual(block["games"], 2)                                            # Turbo в цели не идёт
        self.assertEqual(sorted(s["id"] for s in block["series"]), [1, 2])
        self.assertNotEqual((block.get("build") or {}).get("core"), "diffusal_blade")

    def test_refetched_match_takes_mode_from_match_details(self):
        d = {**detail(1), "game_mode": TURBO}
        out, refetched, _ = self.collect([row(1)], {1: d}, refetch={1})
        self.assertEqual(refetched, {1})
        self.assertEqual(out["matches"][0]["gm"], TURBO)
        out, _, _ = self.collect([row(1)], {1: {**detail(1), "game_mode": 22}}, refetch={1})
        self.assertNotIn("gm", out["matches"][0])

    def test_catalog_pool_does_not_count_special_modes_and_old_records_without_mode_stay_ordinary(self):
        self.assertTrue(rules.ordinary({}))                      # старые записи без gm — как раньше
        self.assertTrue(rules.ordinary({"gm": 22}) and rules.ordinary({"gm": 1}) and rules.ordinary({"gm": 0}))
        for gm in (23, 18, 11, 21, 20, 19, 24, 15, 99):
            self.assertFalse(rules.ordinary({"gm": gm}), gm)
        now = time.time()
        rows = [{"hero_id": 67, "start_time": now - 100, "game_mode": TURBO, "lane_role": 1}] * 9 +                [{"hero_id": 8, "start_time": now - 100, "game_mode": 22, "lane_role": 1}]
        with patch.object(collect.catalog_pack, "load_current", return_value=("f", {"version": "v1", "heroes": {"67": {}, "8": {}}})),                 patch.object(collect.catalog_pack, "load_hero", side_effect=lambda f, h: {"hero_id": h, "roles": {}}),                 patch.object(collect.catalog_pack, "hero_config", return_value=({}, None)):
            _, heroes, _ = collect.catalog_pool({"players": [PLAYER]}, "root", listing={1: rows})
        self.assertEqual(list(heroes), ["8"])


class BenchTest(unittest.TestCase):
    def test_fallback_role_and_nulls_are_used_in_compiled_flags(self):
        row = {"hero_id": 67, "lane_role": 3, "n": 12, "g50": None, "g75": None, "dw": None, "dl": None}
        row.update({f"l{t}_{q}": q if t == 10 else None for t in (10, 20, 30) for q in (50, 75, 90)})
        with TemporaryDirectory() as tmp, patch.object(collect, "DATA", tmp), \
                patch.object(collect.od, "explorer", side_effect=[[row], []]):
            out = collect.update_bench(MAIN_CFG)
        bench = out["heroes"]["67"]
        self.assertEqual((bench["lane_role"], bench["gpm"], bench["lh"]["20"]), (3, [None, None], [None] * 3))
        match = {"parsed": True, "dur": 1800, "d": 7, "lh5": [0, 10, 0, 100, 0, 120]}
        flags = {f["id"]: f for f in rules.flags(match, HERO_CFG, bench, None, str, str)}
        self.assertIn("сложная линия", flags["R-CS10"]["text"])
        self.assertNotIn("R-CS20", flags)
        self.assertEqual(flags["R-DEATHS"]["ev"], {"deaths": 7})
        self.assertEqual(rules.pro_lh_at(bench["lh"], 20, 0), 100)

    def test_null_timing_is_skipped_without_losing_other_timings(self):
        row = {"hero_id": 67, "lane_role": 1, "n": 12, "g50": None, "g75": None, "dw": None, "dl": None}
        row.update({f"l{t}_{q}": q for t in (10, 20, 30) for q in (50, 75, 90)})
        timing = {"hero_id": 67, "lane_role": 1, "n": 6}
        rows = [{**timing, "it": "radiance", "med": None}, {**timing, "it": "power_treads", "med": 420}]
        with TemporaryDirectory() as tmp, patch.object(collect, "DATA", tmp), \
                patch.object(collect.od, "explorer", side_effect=[[row], rows]):
            bench = collect.update_bench(MAIN_CFG)["heroes"]["67"]
        self.assertEqual(bench["timing"], {"power_treads": 7})
        self.assertEqual(bench["share"], {"power_treads": 0.5})

    def test_sql_uses_median_and_upper_quartile_for_each_minute(self):
        with TemporaryDirectory() as tmp, patch.object(collect, "DATA", tmp), \
                patch.object(collect.od, "explorer", return_value=[]) as explorer:
            collect.update_bench(MAIN_CFG)
        sql = explorer.call_args_list[0].args[0]
        for minute in (10, 20, 30):
            for percentile, suffix in ((0.5, 50), (0.75, 75)):
                self.assertIn(f"percentile_cont({percentile}) within group (order by pm.lh_t[{minute + 1}]) "
                              f"l{minute}_{suffix}", sql)


class RulesTest(unittest.TestCase):
    def flags(self, match, bench=None, baseline=None):
        return {f["id"]: f for f in rules.flags(match, HERO_CFG, bench, baseline, str, str)}

    def test_deaths_bad_flag_starts_at_seven(self):
        self.assertNotIn("R-DEATHS", self.flags({"d": 6}))
        self.assertEqual(self.flags({"d": 7}).get("R-DEATHS", {}).get("sev"), rules.BAD)

    def test_gpm_warning_starts_at_minus_fifteen_percent(self):
        self.assertNotIn("R-GPM", self.flags({"gpm": 430}, baseline=500))
        self.assertEqual(self.flags({"gpm": 425}, baseline=500).get("R-GPM", {}).get("sev"), rules.WARN)

    def test_core_warning_requires_more_than_two_minutes_late(self):
        bench = {"timing": {"radiance": 18}}
        self.assertNotIn("R-CORE", self.flags({"buys": {"radiance": 20}}, bench))
        flags = self.flags({"buys": {"radiance": 20.1}}, bench)
        self.assertEqual(flags.get("R-CORE", {}).get("sev"), rules.WARN)

    def test_equal_timing_is_at_the_median(self):
        buys = {"radiance": 18.2, "power_treads": 7}
        flags = self.flags({"buys": buys}, {"timing": buys})
        for rule in ("R-CORE", "R-BOOTS"):
            self.assertEqual(flags[rule]["sev"], rules.GOOD)
            self.assertIn("на уровне медианы профи", flags[rule]["text"])

    def test_total_cs_after_thirty_labels_estimate_for_both_severities(self):
        bench = {"lh": {"10": [30, 40, 50], "20": [100, 120, 140], "30": [200, 240, 280]}}
        for lh, severity in ((200, rules.WARN), (400, rules.GOOD)):
            flag = self.flags({"dur": 40 * 60, "lh": lh}, bench)["R-CSTOTAL"]
            self.assertEqual(flag["sev"], severity)
            self.assertIn("оценка по темпу 20–30 минут", flag["text"])
