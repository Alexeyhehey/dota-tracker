import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tracker import collect

PLAYER = {"account_id": 1, "name": "Alex", "mmr_anchor": 2800, "anchor_time": 0,
          "mmr_target": 4000, "mmr_per_game": 25}
CFG = {"heroes": {"67": {"core": "radiance", "boots": "power_treads"}}, "detail_days": 400, "parse_request_days": 10}


def row(mid):
    return {"match_id": mid, "hero_id": 67, "player_slot": 0, "start_time": 10,
            "radiant_win": None, "lobby_type": 7, "duration": 1800, "deaths": None, "gold_per_min": None}


def detail(mid):
    return {"match_id": mid, "start_time": 10, "lobby_type": 7, "version": 22, "radiant_win": True, "duration": 1800,
            "players": [{**row(mid), "account_id": 1, "lh_t": [0, 1], "gold_reasons": {"12": 50}}]}


class CollectTest(unittest.TestCase):
    def collect(self, rows, details, *, old=None, refetch=None):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "p1.json"
            if old is not None:
                collect.save(path, {"matches": old})

            def get(url):
                if "/matches?" in url:
                    return rows
                if url.startswith("matches/"):
                    return details[int(url.split("/")[1])]
                return {"rank_tier": None}

            with patch.object(collect, "DATA", tmp), patch.object(collect.od, "get", side_effect=get) as requests:
                out, refetched = collect.collect_player(PLAYER, CFG, {}, {}, {}, {}, refetch)
            return out, refetched, [call.args[0] for call in requests.call_args_list]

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
