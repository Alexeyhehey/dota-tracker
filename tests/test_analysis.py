import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tracker import ai, votes

EXP = {"id": "test", "arms": {"A": {"model": "groq:test", "prompt": "v1"}, "B": {"model": "groq:test", "prompt": "v1"}}}
MATCH = {"id": 12, "rv": ai.rules.RULES_VERSION, "parsed": True}
PAIR = "1" * 20
OLD_PAIR = "0" * 20


def answer(model="test", *, ok=True):
    return {"ok": ok, "out": {"summaryRu": "Пример"}, "score": 0.9, "model": model, "spec": "groq:test"}


class AnalysisTest(unittest.TestCase):
    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_retry_keeps_successful_arm_and_only_calls_missing_arm(self, call, sleep):
        facts = {"gpm": 400}
        call.side_effect = [answer(), OSError("temporary"), answer()]
        visible, pending, _ = ai.analyze_match(MATCH, EXP, facts, {}, {}, {})
        self.assertIn("A", visible)
        self.assertNotIn("_pair", visible)
        visible, pending, _ = ai.analyze_match(MATCH, EXP, facts, {}, visible, pending)
        self.assertEqual(call.call_count, 3)
        self.assertEqual(set(visible), {"A", "B", "_pair"})
        self.assertEqual(pending, {})

    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_pair_remains_published_until_replacement_is_ready(self, call, sleep):
        call.side_effect = [answer(), answer(), answer(), OSError("temporary"), answer()]
        old, _, _ = ai.analyze_match(MATCH, EXP, {"gpm": 400}, {}, {}, {})
        current, pending, _ = ai.analyze_match(MATCH, EXP, {"gpm": 500}, {}, old, {})
        self.assertEqual(current["_pair"], old["_pair"])
        current, _, _ = ai.analyze_match(MATCH, EXP, {"gpm": 500}, {}, current, pending)
        self.assertNotEqual(current["_pair"], old["_pair"])

    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_invalid_answers_have_bounded_retries(self, call, sleep):
        call.side_effect = [answer(ok=False), answer(), answer(ok=False), answer(ok=False)]
        visible = pending = {}
        for _ in range(4):
            visible, pending, attempted = ai.analyze_match(MATCH, EXP, {}, {}, visible, pending)
        self.assertFalse(attempted)
        self.assertEqual(visible["A"]["invalid_attempts"], ai.MAX_INVALID_ATTEMPTS)
        self.assertTrue(visible["B"]["ok"])

    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_aggregates_only_pairs_with_same_model_and_keeps_separate_cohorts(self, call, sleep):
        call.side_effect = [answer(), answer(), answer(), answer("fallback"), answer(), answer()]
        pairs = {}
        for i, parsed in enumerate((True, True, False), 1):
            pairs[str(i)], _, _ = ai.analyze_match({**MATCH, "id": i, "parsed": parsed}, EXP, {}, {}, {}, {})
        out = ai.finish({"matches": pairs}, EXP)
        self.assertEqual([c["matches"] for c in out["cohorts"]], [["1"], ["3"]])
        self.assertEqual(out["totals"]["A"]["n"], 1)


class VoteTest(unittest.TestCase):
    def test_close_only_after_newest_vote_is_saved_for_that_pair(self):
        issues = [("12", "B", PAIR, 19), ("12", "A", PAIR, 18), ("12", "A", OLD_PAIR, 17)]
        with TemporaryDirectory() as tmp, patch.object(votes, "api") as api:
            path = Path(tmp) / "votes.json"
            data = {"votes": {"12": "B"}}
            votes.close_published(data, issues)
            api.assert_not_called()
            votes.collect_votes(path, data, {"12": {"_pair": PAIR}}, issues)
            api.assert_not_called()
            saved = votes.load(path, {})
            self.assertEqual(saved["votes"]["12"], {"value": "B", "pair": PAIR, "issue": 19})
            votes.close_published(saved, issues)
            self.assertEqual([args.args[0].rsplit("/", 1)[-1] for args in api.call_args_list], ["19", "18"])

    @patch.object(votes, "api")
    def test_pagination_and_owner_filter(self, api):
        unrelated = {"title": "discussion", "number": 1}
        valid = {"title": "vote 12 B " + PAIR, "number": 101, "user": {"login": votes.OWNER}}
        api.side_effect = [[unrelated] * 100, [valid, {**valid, "user": {"login": "someone"}}]]
        self.assertEqual(list(votes.open_votes()), [("12", "B", PAIR, 101)])
