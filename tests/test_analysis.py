import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.response import addinfourl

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
    @patch.object(ai, "call", side_effect=OSError("temporary"))
    def test_provider_errors_have_bounded_retries(self, call, sleep):
        visible = pending = {}
        for _ in range(4):
            visible, pending, attempted = ai.analyze_match(MATCH, EXP, {}, {"v1": ""}, visible, pending)
        self.assertFalse(attempted)
        self.assertEqual(call.call_count, 2 * ai.MAX_INVALID_ATTEMPTS)

    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_retry_replaces_mismatched_published_arm(self, call, sleep):
        tag = {"exp": EXP["id"], "rv": MATCH["rv"], "parsed": True}
        version = ai.digest([tag, EXP["arms"], None, {}, {}])
        fallback = {**answer("fallback"), "spec": "gemini:fallback"}
        old = {"A": {**fallback, "input": version}, "B": {**answer(), "input": version}, "_pair": OLD_PAIR}
        call.return_value = fallback
        visible, _, attempted = ai.analyze_match(MATCH, EXP, {}, {}, old, {})
        self.assertTrue(attempted)
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0]["model"], "gemini:fallback")
        self.assertEqual(visible["B"]["model"], visible["A"]["model"])
        self.assertNotEqual(visible["_pair"], OLD_PAIR)

    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_aggregates_only_pairs_with_same_model_and_keeps_separate_cohorts(self, call, sleep):
        call.side_effect = [answer(), answer(), answer(), answer("fallback"), answer(), answer()]
        pairs = {}
        for i, parsed in enumerate((True, True, False), 1):
            pairs[str(i)], _, _ = ai.analyze_match({**MATCH, "id": i, "parsed": parsed}, EXP, {}, {}, {}, {})
        out = ai.finish({"matches": pairs}, EXP)
        self.assertNotIn("_pair", pairs["2"])
        self.assertEqual([c["matches"] for c in out["cohorts"]], [["1"], ["3"]])
        self.assertEqual(out["totals"]["A"]["n"], 1)


class ValidationTest(unittest.TestCase):
    def test_validate_checks_actual_match_and_first_flag(self):
        facts = {"hero": "Spectre", "result": "поражение", "deaths": 10, "lh20": 20, "gpm": 400,
                 "allowed_rule_ids": ["R-DEATHS", "R-GPM"],
                 "flags": [{"id": "R-DEATHS", "sev": "warn", "text": "10 смертей"},
                           {"id": "R-GPM", "sev": "bad", "text": "GPM 400"}]}
        goal = {"ruleId": "R-DEATHS", "actionRu": "Вступай в драку после контроля врага.", "whyRu": "Было 10 смертей."}
        reply = {"summaryRu": "Поражение.", "goals": [goal], "abstain": False}
        checks, _ = ai.validate(json.dumps(reply), facts)
        self.assertTrue(all(checks[k] for k in ai.CRITICAL))
        for check, wrong in (
            ("numbers", {"goals": [{**goal, "whyRu": "Было 99 смертей."}]}),
            ("numbers", {"goals": [{**goal, "whyRu": "Было 20 смертей."}]}),
            ("numbers", {"summaryRu": "Смертей: 20."}),
            ("numbers", {"summaryRu": "Добито 400 крипов."}),
            ("rule_ids", {"goals": [{**goal, "ruleId": "R-OTHER"}]}),
            ("priority", {"goals": [{**goal, "ruleId": "R-GPM"}]}),
            ("result", {"summaryRu": "Победа."}),
            ("length", {"goals": [{**goal, "whyRu": "я" * 201}]}),
        ):
            with self.subTest(check=check, wrong=wrong):
                checks, _ = ai.validate(json.dumps({**reply, **wrong}), facts)
                self.assertIn(check, ai.CRITICAL)
                self.assertFalse(checks[check])

    def test_facts_keep_gpm_norm_used_by_flag(self):
        match = {"id": 12, "t": 10, "hero": 67, "k": 2, "d": 10, "a": 3, "gpm": 400, "lh": 200}
        match["flags"] = ai.rules.flags(match, {}, None, 645, str, str)
        prior = [{"t": i, "gpm": 637, "d": 5} for i in range(5)]
        facts = ai.facts_for(match, {"core": "radiance", "lane_role": 1}, None, prior, {}, {})
        flag = next(f for f in facts["flags"] if f["id"] == "R-GPM")
        self.assertEqual(flag["ev"]["baseline"], 645)
        self.assertNotIn("gpm_last10", facts["baseline"])

    def test_authorized_requests_stop_at_redirect(self):
        def redirect(handler, req, data):
            if req.host == "other.invalid":
                self.fail("Запрос ушёл на другой хост")
            response = addinfourl(io.BytesIO(), {"location": "https://other.invalid/"}, req.full_url, 302)
            response.msg = "Found"
            return response

        with patch("urllib.request.OpenerDirector._open", redirect), \
                patch.dict("os.environ", {"GROQ_API_KEY": "test"}), patch.object(votes, "TOKEN", "test"):
            with self.assertRaisesRegex(RuntimeError, "302"):
                ai.call("groq:test", "", "")
            with self.assertRaises(HTTPError) as error:
                votes.api("repos/test/test/issues")
            error.exception.close()


class VoteTest(unittest.TestCase):
    def test_close_only_after_newest_vote_is_saved_for_that_pair(self):
        issues = [("12", "B", PAIR, 19), ("12", "A", PAIR, 18), ("12", "A", OLD_PAIR, 17)]
        with TemporaryDirectory() as tmp, patch.object(votes, "api") as api:
            path = Path(tmp) / "votes.json"
            data = {"votes": {"12": "B"}}
            votes.close_published(data, issues)
            api.assert_not_called()
            pair = {"_pair": PAIR, "A": answer(), "B": answer()}
            votes.collect_votes(path, data, {"12": pair}, issues)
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
