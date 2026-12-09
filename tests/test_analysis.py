import io
import json
import unittest
from contextlib import redirect_stdout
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
        visible, pending, _, _ = ai.analyze_match(MATCH, EXP, facts, {}, {}, {})
        self.assertIn("A", visible)
        self.assertNotIn("_pair", visible)
        visible, pending, _, _ = ai.analyze_match(MATCH, EXP, facts, {}, visible, pending)
        self.assertEqual(call.call_count, 3)
        self.assertEqual(set(visible), {"A", "B", "_pair"})
        self.assertEqual(pending, {})

    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_pair_remains_published_until_replacement_is_ready(self, call, sleep):
        call.side_effect = [answer(), answer(), answer(), OSError("temporary"), answer()]
        old, _, _, _ = ai.analyze_match(MATCH, EXP, {"gpm": 400}, {}, {}, {})
        current, pending, _, _ = ai.analyze_match(MATCH, EXP, {"gpm": 500}, {}, old, {})
        self.assertEqual(current, old)
        current, _, _, _ = ai.analyze_match(MATCH, EXP, {"gpm": 500}, {}, current, pending)
        self.assertNotEqual(current["_pair"], old["_pair"])

    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_invalid_answers_have_bounded_retries(self, call, sleep):
        call.side_effect = [answer(ok=False), answer(), answer(ok=False), answer(ok=False)]
        visible = pending = {}
        for _ in range(4):
            visible, pending, attempted, _ = ai.analyze_match(MATCH, EXP, {}, {}, visible, pending)
        self.assertFalse(attempted)
        self.assertEqual(visible["A"]["invalid_attempts"], ai.MAX_INVALID_ATTEMPTS)
        self.assertTrue(visible["B"]["ok"])

    def run_ai(self, responses, saved, limit, extra=(), lang=None):
        cfg = {"players": [{"account_id": 1}], "heroes": {"67": {"core": "radiance", "lane_role": 1}}}
        if lang:
            cfg["lang"] = lang
        matches = [{**MATCH, "id": mid, "hero": 67, "t": mid, "win": False,
                    "k": 2, "d": 10, "a": 3, "gpm": 400, "lh": 200,
                    "flags": [{"id": "R-DEATHS", "sev": "bad", "text": "10 смертей"}]} for mid in range(1, 5)]
        with TemporaryDirectory() as tmp, patch.object(ai, "ROOT", tmp), patch.object(ai, "DATA", tmp), \
                patch.object(ai, "call", side_effect=responses) as call, patch.object(ai.time, "sleep"), \
                patch("sys.argv", ["ai.py", "--limit", str(limit), *extra]), \
                patch.dict("os.environ", {"GROQ_API_KEY": "test"}), redirect_stdout(io.StringIO()) as stdout:
            path = Path(tmp)
            (path / "prompts").mkdir()
            (path / "prompts" / "v1.md").write_text("RU PROMPT", encoding="utf-8")
            (path / "prompts" / "v1.en.md").write_text("EN PROMPT", encoding="utf-8")
            ai.save(path / "config.json", cfg)
            ai.save(path / "prompts" / "experiment.json", EXP)
            ai.save(path / "p1.json", {"matches": matches, "heroes": {"67": {"series": []}}})
            ai.save(path / "ai.json", saved)
            self.exit = None
            try:
                ai.main()
            except SystemExit as stop:
                self.exit = stop.code
            self.inputs = ai.load(path / "ai_inputs.json", {}).get("matches", {})
            self.systems = [c.args[1] for c in call.call_args_list]
            self.users = [c.args[2] for c in call.call_args_list]
            return ai.load(path / "ai.json", {}), call.call_count, stdout.getvalue()

    EN_REPLY = (json.dumps({"summaryRu": "Loss.", "abstain": False, "goals": [
        {"ruleId": "R-DEATHS", "actionRu": "Join the fight after their control.", "whyRu": "10 deaths."}]}), "test")

    def test_english_player_gets_english_prompt_facts_and_checks(self):
        result, calls, _ = self.run_ai([self.EN_REPLY] * 2, {"matches": {}}, limit=1, lang="en")
        self.assertEqual(set(self.systems), {"EN PROMPT"})
        self.assertIn('"result":"loss"', self.users[0])
        self.assertTrue(ai.pair_id(result["matches"]["1"]), result["matches"]["1"])
        self.assertTrue(result["matches"]["1"]["A"]["checks"]["tone"])

    def test_russian_player_is_unchanged(self):
        result, _, _ = self.run_ai([self.REPLY] * 2, {"matches": {}}, limit=1)
        self.assertEqual(set(self.systems), {"RU PROMPT"})
        self.assertIn('"result":"поражение"', self.users[0])
        self.assertTrue(ai.pair_id(result["matches"]["1"]))
        # русский ответ не годится для английского игрока: тон проверяет долю кириллицы
        failed, _, _ = self.run_ai([self.REPLY] * 6, {"matches": {}}, limit=1, lang="en")
        self.assertFalse(failed["matches"]["1"]["A"]["checks"]["tone"])

    def test_three_provider_errors_stop_run_and_keep_saved_attempts(self):
        old = {"A": {"ok": False, "invalid_attempts": 2}}
        saved = {"matches": {"1": old}, "pending": {"1": old}}
        result, calls, log = self.run_ai([OSError("временно")] * 4, saved, limit=4)
        self.assertEqual(calls, 3)
        self.assertIn("3 ошибки провайдера", log)
        self.assertEqual(result["matches"], saved["matches"])
        self.assertEqual(result["pending"], saved["pending"])

    def test_provider_error_leaves_limit_for_next_match(self):
        out = {"summaryRu": "Поражение.", "abstain": False,
               "goals": [{"ruleId": "R-DEATHS", "actionRu": "Заходи после контроля.", "whyRu": "10 смертей."}]}
        reply = (json.dumps(out), "test")
        result, _, _ = self.run_ai([OSError("временно"), reply, reply], {"matches": {}}, limit=1)
        self.assertEqual(set(result["matches"]), {"2"})
        self.assertTrue(ai.pair_id(result["matches"]["2"]))

    REPLY = (json.dumps({"summaryRu": "Поражение.", "abstain": False, "goals": [
        {"ruleId": "R-DEATHS", "actionRu": "Заходи после контроля.", "whyRu": "10 смертей."}]}), "test")

    def test_provider_error_fails_the_run_only_when_the_queue_asks(self):
        # Сервер ставит разбор в очередь с повтором: сбой провайдера должен дойти до неё кодом выхода.
        responses = [self.REPLY, OSError("временно"), self.REPLY, self.REPLY]
        result, _, _ = self.run_ai(list(responses), {"matches": {}}, limit=1, extra=["--fail-on-provider-error"])
        self.assertTrue(self.exit)
        self.assertTrue(result["matches"]["1"]["A"]["ok"])  # сделанное до сбоя сохранено
        self.assertTrue(ai.pair_id(result["matches"]["2"]))
        # Публикация личного трекера (GitHub Actions) из-за одного сбоя провайдера падать не должна.
        self.run_ai(list(responses), {"matches": {}}, limit=1)
        self.assertIsNone(self.exit)
        self.run_ai([self.REPLY, self.REPLY], {"matches": {}}, limit=1, extra=["--fail-on-provider-error"])
        self.assertIsNone(self.exit)

    def test_half_ready_pair_keeps_facts_for_the_browser(self):
        # Готов только вариант A: игрок должен иметь возможность доделать разбор своим ключом.
        result, _, _ = self.run_ai([self.REPLY] + [OSError("временно")] * 3, {"matches": {}}, limit=4)
        self.assertTrue(result["matches"]["1"]["A"]["ok"])
        self.assertIsNone(ai.pair_id(result["matches"]["1"]))
        self.assertIn("1", self.inputs)
        self.run_ai([self.REPLY, self.REPLY] + [OSError("временно")] * 3, {"matches": {}}, limit=4)
        self.assertNotIn("1", self.inputs)  # готовой паре факты для браузера не нужны
        self.assertIn("2", self.inputs)

    @patch.object(ai.time, "sleep")
    @patch.object(ai, "run_arm")
    def test_retry_replaces_mismatched_published_arm(self, call, sleep):
        tag = {"exp": EXP["id"], "rv": MATCH["rv"], "parsed": True}
        version = ai.digest([tag, EXP["arms"], None, {}, {}])
        fallback = {**answer("fallback"), "spec": "gemini:fallback"}
        old = {"A": {**fallback, "input": version}, "B": {**answer(), "input": version}, "_pair": OLD_PAIR}
        call.return_value = fallback
        visible, _, attempted, _ = ai.analyze_match(MATCH, EXP, {}, {}, old, {})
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
            pairs[str(i)], _, _, _ = ai.analyze_match({**MATCH, "id": i, "parsed": parsed}, EXP, {}, {}, {}, {})
        out = ai.finish({"matches": pairs}, EXP)
        self.assertNotIn("_pair", pairs["2"])
        self.assertEqual([c["matches"] for c in out["cohorts"]], [["1"], ["3"]])
        self.assertEqual(out["totals"]["A"]["n"], 1)


class ValidationTest(unittest.TestCase):
    def test_validate_rejects_invalid_numbers_ids_priority_result_and_length(self):
        facts = {"hero": "Spectre", "result": "поражение", "deaths": 10, "lh20": 20, "gpm": 400,
                 "allowed_rule_ids": ["R-DEATHS", "R-GPM"],
                 "flags": [{"id": "R-DEATHS", "sev": "bad", "text": "10 смертей"},
                           {"id": "R-GPM", "sev": "warn", "text": "GPM 400"}]}
        goal = {"ruleId": "R-DEATHS", "actionRu": "Вступай в драку после контроля врага.", "whyRu": "Было 10 смертей."}
        reply = {"summaryRu": "Поражение.", "goals": [goal], "abstain": False}
        checks, _ = ai.validate(json.dumps(reply), facts)
        self.assertTrue(all(checks[k] for k in ai.CRITICAL))
        for check, wrong in (
            ("numbers", {"goals": [{**goal, "whyRu": "Было 99 смертей."}]}),
            ("numbers", {"goals": [{**goal, "whyRu": "Было 20 смертей."}]}),
            ("numbers", {"summaryRu": "Смертей: 20."}),
            ("numbers", {"summaryRu": "Добито 400 крипов."}),
            ("numbers", {"goals": [{**goal, "actionRu": "Купи предмет к 99-й минуте."}]}),
            ("rule_ids", {"goals": [{**goal, "ruleId": "R-OTHER"}]}),
            ("priority", {"goals": [{**goal, "ruleId": "R-GPM"}]}),
            ("result", {"summaryRu": "Победа."}),
            ("length", {"goals": [{**goal, "whyRu": "я" * 201}]}),
        ):
            with self.subTest(check=check, wrong=wrong):
                checks, _ = ai.validate(json.dumps({**reply, **wrong}), facts)
                self.assertIn(check, ai.CRITICAL)
                self.assertFalse(checks[check])

    def test_validate_accepts_control_minutes_playbook_and_rounded_numbers(self):
        facts = {"hero": "Spectre", "result": "победа", "allowed_rule_ids": ["R-CORE"],
                 "flags": [{"id": "R-CORE", "sev": "warn", "text": "Поздний предмет"}],
                 "playbook": {"R-CORE": "Купи Gem к 35-й минуте."}, "pro": {"core_minute": 18.25}}
        goal = {"ruleId": "R-CORE", "actionRu": "Купи Gem к 35-й минуте, проверяй карту каждые 5 минут.",
                "whyRu": "У профи предмет на 18-й, точнее 18,2 минуты."}
        raw = json.dumps({"summaryRu": "Победа.", "goals": [goal], "abstain": False})
        self.assertTrue(ai.validate(raw, facts)[0]["numbers"])

    def test_validate_accepts_bad_flag_after_warn(self):
        flags = [{"id": "R-GPM", "sev": "warn", "text": "Мало золота"},
                 {"id": "R-DEATHS", "sev": "bad", "text": "10 смертей"}]
        facts = {"hero": "Spectre", "result": "поражение", "deaths": 10,
                 "allowed_rule_ids": [f["id"] for f in flags], "flags": flags}
        goal = {"ruleId": "R-DEATHS", "actionRu": "Заходи после контроля.", "whyRu": "10 смертей."}
        raw = json.dumps({"summaryRu": "Поражение.", "goals": [goal], "abstain": False})
        self.assertTrue(ai.validate(raw, facts)[0]["priority"])
        flags[1]["sev"] = "warn"
        self.assertTrue(ai.validate(raw, facts)[0]["priority"])

    def test_english_facts_and_validation(self):
        match = {"id": 12, "t": 10, "hero": 67, "k": 2, "d": 10, "a": 3, "gpm": 400, "lh": 200, "win": False,
                 "flags": [{"id": "R-DEATHS", "sev": "bad", "text": "10 смертей", "text_en": "10 deaths"}]}
        facts = ai.facts_for(match, {"core": "radiance", "lane_role": 1}, None, [], {}, {}, with_playbook=True, lang="en")
        self.assertEqual((facts["result"], facts["flags"][0]["text"]), ("loss", "10 deaths"))
        self.assertFalse(any(ai.re.search("[а-яё]", t.lower()) for t in facts["playbook"]["R-DEATHS"]))
        old = ai.facts_for({**match, "flags": [{"id": "R-DEATHS", "sev": "bad", "text": "10 смертей"}]},
                           {"core": "radiance", "lane_role": 1}, None, [], {}, {}, lang="en")
        self.assertEqual(old["flags"][0]["text"], "10 смертей")  # старые данные без text_en остаются как есть
        good = {"summaryRu": "Loss: 10 deaths.", "abstain": False, "goals": [
            {"ruleId": "R-DEATHS", "actionRu": "Join fights after their control.", "whyRu": "10 deaths."}]}
        checks, _ = ai.validate(json.dumps(good), {**facts, "deaths": 10}, "en")
        self.assertTrue(all(checks[k] for k in ai.CRITICAL), checks)
        bad_tone = {**good, "summaryRu": "Terrible loss."}
        self.assertFalse(ai.validate(json.dumps(bad_tone), facts, "en")[0]["tone"])
        wrong = {**good, "summaryRu": "Win: 10 deaths."}
        self.assertFalse(ai.validate(json.dumps(wrong), facts, "en")[0]["result"])
        vague = {**good, "goals": [{**good["goals"][0], "actionRu": "Try harder and be careful."}]}
        self.assertFalse(ai.validate(json.dumps(vague), facts, "en")[0]["no_vague"])
        invented = {**good, "goals": [{**good["goals"][0], "whyRu": "12 deaths."}]}
        self.assertFalse(ai.validate(json.dumps(invented), {**facts, "deaths": 10}, "en")[0]["numbers"])
        self.assertFalse(ai.validate(json.dumps(good), {**facts, "deaths": 10})[0]["tone"])  # русская проверка тона

    def test_validate_accepts_correct_outcome_before_opposite_pro_benchmark(self):
        facts = {"hero": "Spectre", "result": "победа", "pro": {"deaths_loss": 6.9},
                 "allowed_rule_ids": [], "flags": []}
        reply = {"summaryRu": "Победа, хотя у профи в поражениях 6,9 смерти.", "goals": [], "abstain": True}
        self.assertTrue(ai.validate(json.dumps(reply), facts)[0]["result"])
        reply["summaryRu"] = "Поражение, хотя могли победить."
        self.assertFalse(ai.validate(json.dumps(reply), facts)[0]["result"])

    def test_facts_keep_gpm_norm_used_by_flag(self):
        match = {"id": 12, "t": 10, "hero": 67, "k": 2, "d": 10, "a": 3, "gpm": 400, "lh": 200}
        match["flags"] = ai.rules.flags(match, {}, None, 645, str, str)
        prior = [{"t": i, "gpm": 637, "d": 5} for i in range(5)]
        facts = ai.facts_for(match, {"core": "radiance", "lane_role": 1}, None, prior, {}, {})
        flag = next(f for f in facts["flags"] if f["id"] == "R-GPM")
        self.assertEqual(flag["ev"]["baseline"], 645)
        self.assertNotIn("gpm_last10", facts["baseline"])

    def test_calm_match_asks_for_one_goal_on_info_flags_only(self):
        """Катка без bad/warn: разбор по просьбе игрока опирается на справочные отметки, кроме «данных нет»."""
        def facts(*flags):
            match = {"id": 12, "t": 10, "hero": 67, "win": True, "k": 9, "d": 1, "a": 7, "gpm": 700, "lh": 300,
                     "flags": [{"id": i, "sev": sev, "text": i} for i, sev in flags]}
            return ai.facts_for(match, {"core": "radiance", "lane_role": 1}, None, [], {}, {})
        calm = facts(("R-NODATA", "info"), ("R-CARRY", "info"))
        self.assertEqual(calm["allowed_rule_ids"], ["R-CARRY"])
        self.assertEqual(calm["request"], ai.CALM_REQUEST)
        self.assertIn("Исключение из правил 4 и 6", calm["request"])
        only_nodata = facts(("R-NODATA", "info"))
        self.assertEqual((only_nodata["allowed_rule_ids"], "request" in only_nodata), ([], False))
        warned = facts(("R-DEATHS", "warn"), ("R-CARRY", "info"))
        self.assertEqual((warned["allowed_rule_ids"], "request" in warned), (["R-DEATHS"], False))
        # ответ по спокойной катке проходит те же проверки: одна цель по разрешённому правилу
        reply = {"summaryRu": "Победа: 300 крипов и 1 смерть.", "abstain": False,
                 "goals": [{"ruleId": "R-CARRY", "actionRu": "После Radiance сразу забирай лесные лагеря между волнами.",
                            "whyRu": "За игру 300 крипов при 1 смерти."}]}
        checks, _ = ai.validate(json.dumps(reply, ensure_ascii=False), calm)
        self.assertTrue(all(checks[k] for k in ai.CRITICAL), checks)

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
            mixed = {"_pair": PAIR, "A": answer(), "B": answer("other")}
            votes.collect_votes(path, data, {"12": mixed}, issues)
            self.assertEqual(data["votes"], {"12": "B"})  # пара из разных моделей голосов не собирает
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


class EnglishPromptFallbackTest(unittest.TestCase):
    def test_missing_english_file_falls_back_to_russian_with_instruction(self):
        with TemporaryDirectory() as root:
            (Path(root) / "prompts").mkdir()
            (Path(root) / "prompts" / "v1.en.md").write_text("EN PROMPT", encoding="utf-8")
            with patch.object(ai, "ROOT", root):
                self.assertEqual(ai.english_prompt("v1", "РУ"), "EN PROMPT")
                fallback = ai.english_prompt("v9", "РУССКИЙ ПРОМПТ")
        self.assertTrue(fallback.startswith("Answer in English"))
        self.assertTrue(fallback.endswith("РУССКИЙ ПРОМПТ"))

