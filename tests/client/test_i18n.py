"""Язык клиента: словари ru/en совпадают, а в коде окна и оверлея нет русского текста интерфейса мимо словаря."""
import ast
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tracker"))

import i18n  # noqa: E402

CYR = re.compile("[А-Яа-яЁё]")
PLACEHOLDER = re.compile(r"\{(\w+)\}")
GUARDED = ("overlay.py", "installed.py", "winprob.py", "draft_core.py", "matchend.py", "coach.py")
# ключи, которые код собирает из кусков ("wp.%s.%s", "dc.why." + cat ...): проверяем каждый вариант отдельно
DYNAMIC = ["wp.%s.%s" % (k, w) for k in ("tower", "barracks") for w in ("enemy", "own")] + \
          ["dc.why." + c for c in ("evasion", "invis", "control", "heal", "phys", "lock")] + \
          ["dc.fight." + h for h in ("67", "104", "44", "8")] + \
          ["ov.draft." + n for n in ("build", "plan", "fights")] +           ["coach.min.%d" % m for m in (5, 10, 15, 20, 25, 30)] + ["coach.pass.0", "coach.pass.1"] +           ["coach.item." + k for k in ("radiance", "bfury", "blink", "manta", "black_king_bar")]


def russian_literals(path):
    """(строка, текст) всех русских строковых литералов вне докстрингов и вне строк с пометкой `i18n-ok`."""
    with open(path, encoding="utf-8") as f:
        source = f.read()
    lines = source.split("\n")
    tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstrings.add(id(first.value))
    statements = [n for n in ast.walk(tree) if isinstance(n, ast.stmt)]
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or id(node) in docstrings:
            continue
        if not CYR.search(node.value):
            continue
        # пометка может стоять на любой строке оператора, в котором лежит литерал (вызов часто переносится)
        around = [s for s in statements if s.lineno <= node.lineno and node.end_lineno <= s.end_lineno
                  and not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.If, ast.For, ast.While,
                                         ast.Try, ast.With))]
        first = min((s.lineno for s in around), default=node.lineno)
        last = max((s.end_lineno for s in around), default=node.end_lineno)
        if any("i18n-ok" in line for line in lines[first - 1:last]):
            continue
        found.append((node.lineno, node.value))
    return found


class DictionaryTest(unittest.TestCase):
    def test_same_keys(self):
        self.assertEqual(sorted(set(i18n.RU) - set(i18n.EN)), [], "нет английского текста")
        self.assertEqual(sorted(set(i18n.EN) - set(i18n.RU)), [], "нет русского текста")

    def test_same_placeholders(self):
        for key in i18n.RU:
            self.assertEqual(sorted(PLACEHOLDER.findall(i18n.RU[key])), sorted(PLACEHOLDER.findall(i18n.EN[key])), key)

    def test_english_has_no_cyrillic(self):
        self.assertEqual([k for k, v in i18n.EN.items() if CYR.search(v)], [])

    def test_every_used_key_exists(self):
        used = set(DYNAMIC)
        for name in os.listdir(os.path.join(ROOT, "tracker")):
            if name.endswith(".py") and name != "i18n.py":
                with open(os.path.join(ROOT, "tracker", name), encoding="utf-8") as f:
                    used |= set(re.findall(r"""\bt\(\s*["']([a-z]+(?:\.[a-z_0-9]+)+)["']""", f.read()))
        self.assertEqual(sorted(k for k in used if k not in i18n.RU), [])

    def test_missing_key_falls_back(self):
        i18n.set_lang("en")
        try:
            self.assertEqual(i18n.t("no.such.key"), "no.such.key")
        finally:
            i18n.set_lang("ru")


class LanguageChoiceTest(unittest.TestCase):
    def test_windows_ids(self):
        for ident, lang in ((0x0419, "ru"), (0x0422, "ru"), (0x0423, "ru"), (0x043F, "ru"), (0x0409, "en"), (0x0407, "en")):
            self.assertEqual(i18n.system_lang(ident), lang)

    def test_resolve_order(self):
        self.assertEqual(i18n.resolve("en", "ru", "ru"), "en")      # явный выбор сильнее аккаунта
        self.assertEqual(i18n.resolve("auto", "en", "ru"), "en")    # потом язык аккаунта
        self.assertEqual(i18n.resolve("auto", None, "ru"), "ru")    # потом язык Windows
        self.assertEqual(i18n.resolve("auto", "xx", "en"), "en")

    def test_settings_lang(self):
        import settings
        self.assertEqual(settings.clean({})["lang"], "auto")
        self.assertEqual(settings.clean({"lang": "en"})["lang"], "en")
        self.assertEqual(settings.clean({"lang": "de"})["lang"], "auto")


class NoRussianInCodeTest(unittest.TestCase):
    def test_guarded_files(self):
        for name in GUARDED:
            found = russian_literals(os.path.join(ROOT, "tracker", name))
            self.assertEqual(found, [], "%s: русский текст мимо словаря tracker/i18n.py (или пометь `# i18n-ok`)" % name)


class EnglishPanelTest(unittest.TestCase):
    """Английский кадр оверлея и вид окна — без кириллицы."""

    def setUp(self):
        import overlay
        import installed
        self.overlay, self.installed = overlay, installed
        i18n.set_lang("en")

    def tearDown(self):
        i18n.set_lang("ru")

    def test_window_view(self):
        view = self.installed.panel_view({
            "profile": {"account_id": "1", "name": "Player"}, "busy": False, "dota_ok": True, "gsi": i18n.t("gsi.match"),
            "notes": {}, "form": {"capture": False, "winprob": True, "font": 13, "alpha": 0.87}, "restart": True,
            "idle": False, "checking": False, "pending": None, "version": "1.0", "matchend": None})
        flat = repr(view)
        self.assertFalse(CYR.search(flat), flat)
        self.assertEqual([r["kind"] for r in view["rows"]][-1], "lang")

    def test_stage_texts_use_english_fields(self):
        stages = [{"from": 0, "until": 30, "mode": "пассивно", "mode_en": "passive", "goal": "цель", "goal_en": "goal",
                   "items": ["radiance"]}]
        frame = self.overlay.stage_frame(stages, 10, set(), {}, {})
        self.assertEqual((frame["mode"], frame["goal"]), ("passive", "goal"))
        i18n_ru = self.overlay.i18n
        i18n_ru.set_lang("ru")
        frame = self.overlay.stage_frame(stages, 10, set(), {}, {})
        self.assertEqual((frame["mode"], frame["goal"]), ("пассивно", "цель"))
        i18n_ru.set_lang("en")


class ExplainErrorsTest(unittest.TestCase):
    """Исключения, которые видит игрок в окне, объясняются через словарь, а не показываются сырым русским текстом."""

    def setUp(self):
        import gsi_setup
        import installed
        self.gsi_setup, self.installed = gsi_setup, installed

    def tearDown(self):
        i18n.set_lang("ru")

    def test_foreign_cfg_names_the_path_in_both_languages(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            target = self.gsi_setup.cfg_path(tmp)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                f.write("чужой файл")
            with self.assertRaises(FileExistsError) as caught:
                self.gsi_setup.install([tmp], 3010, "token")
        exc = caught.exception
        for lang, word in (("ru", "уже есть"), ("en", "already exists")):
            i18n.set_lang(lang)
            text = self.installed.explain(exc)
            self.assertIn(target, text)
            self.assertIn(word, text)
            self.assertEqual(bool(CYR.search(text.replace(target, ""))), lang == "ru")

    def test_other_setup_errors(self):
        i18n.set_lang("en")
        for exc in (ValueError("KeyValues: файл оборван"), ValueError("токен: только буквы"),
                    OSError("нет свободного порта 3010-3020"), OSError("[WinError 5] Access denied")):
            self.assertFalse(CYR.search(self.installed.explain(exc)), exc)
        self.assertEqual(self.installed.explain(OSError("нет свободного порта 3010-3020")),
                         i18n.EN["err.port"])

    def test_screen_trouble_is_translated(self):
        import screen_draft
        i18n.set_lang("en")
        self.assertEqual(i18n.t("ov.trouble.window", name="OBS"), "the window “OBS” is in the way")
        self.assertTrue(hasattr(screen_draft, "i18n"))


class EnglishCoachTest(unittest.TestCase):
    """Голосовой тренер: фразы на языке клиента, голос — под язык."""

    def setUp(self):
        i18n.set_lang("en")
        import coach
        from client.test_coach import fixed_bench
        self.coach = coach
        self.phrases = []
        self.c = coach.Coach(say=self.phrases.append, log_path=None, bench=fixed_bench(), levels={67: {"10": 1}})

    def tearDown(self):
        i18n.set_lang("ru")

    def state(self, minute, last_hits):
        return {"map": {"clock_time": minute * 60, "game_state": "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS", "matchid": "1"},
                "hero": {"name": "npc_dota_hero_spectre"}, "player": {"last_hits": last_hits, "gold": 1000}, "items": {}}

    def test_phrases_are_english(self):
        self.c.handle(self.state(10, 45))
        self.c.handle(self.state(20, 200))
        self.c.handle(self.state(25, 200))
        self.assertEqual(self.phrases[0], "Ten minutes. 45 last hits, target 57, pro top quarter.")
        self.assertTrue(all(not CYR.search(p) for p in self.phrases), self.phrases)
        self.assertTrue(any("Radiance is late" in p for p in self.phrases), self.phrases)

    def test_passed_checkpoint_phrase(self):
        self.c.handle(self.state(10, 80))
        self.assertEqual(self.phrases, ["Ten minutes. 80 last hits, at the pro top-quarter level — keep it up."])

    def test_voice_follows_language(self):
        seen = []
        with mock.patch.object(self.coach.subprocess, "run", side_effect=lambda *a, **k: seen.append(k["env"])):
            self.coach.speak("hello")
            i18n.set_lang("ru")
            self.coach.speak("привет")
        self.assertEqual([e["DOTA_COACH_LANG"] for e in seen], ["en", "ru"])
        script = self.coach.POWERSHELL_SCRIPT
        self.assertIn("en-US", script)
        self.assertIn("Microsoft Irina", script)  # русский голос остался прежним


class EnglishDraftTest(unittest.TestCase):
    def setUp(self):
        i18n.set_lang("en")

    def tearDown(self):
        i18n.set_lang("ru")

    def test_tips_are_english_short_and_three(self):
        import draft_core
        for enemies, hero in (([], None), (["sven", "lion", "riki", "dark_seer", "huskar"], 67),
                              (["riki", "lion", "axe", "sven", "pudge", "oracle", "zeus"], 8),
                              (["phantom_assassin", "sven"], 104), (["axe"], 44)):
            tips = draft_core.draft_tips(enemies, hero)
            self.assertEqual(len(tips), 3, tips)
            self.assertFalse(any(CYR.search(t) for t in tips), tips)
            self.assertTrue(all(5 < len(t) <= 70 for t in tips), tips)

    def test_more_heroes_suffix(self):
        import draft_core
        names = {str(n): ["Hero%d" % n, "hero%d" % n] for n in range(5)}
        self.assertEqual(draft_core._names(["hero0", "hero1", "hero2", "hero3", "hero4"],
                                           {"hero%d" % n: "Hero%d" % n for n in range(5)}),
                         "Hero0, Hero1, Hero2 and 2 more")

    def test_playbook_en_has_same_shape(self):
        import rules
        self.assertEqual(set(rules.PLAYBOOK), set(rules.PLAYBOOK_EN))
        for rule, heroes in rules.PLAYBOOK.items():
            self.assertEqual(set(heroes), set(rules.PLAYBOOK_EN[rule]), rule)
            for hero, tips in heroes.items():
                self.assertEqual(len(tips), len(rules.PLAYBOOK_EN[rule][hero]), (rule, hero))
                self.assertFalse(any(CYR.search(t) for t in rules.PLAYBOOK_EN[rule][hero]), (rule, hero))

    def test_advise_picks_playbook_en(self):
        import draft_core
        data = {"playbook": {"R-X": {"*": ["ру"]}}, "playbook_en": {"R-X": {"*": ["en"]}}}
        self.assertEqual(draft_core.playbook_of(data), {"R-X": {"*": ["en"]}})
        i18n.set_lang("ru")
        self.assertEqual(draft_core.playbook_of(data), {"R-X": {"*": ["ру"]}})
        i18n.set_lang("en")
        self.assertEqual(draft_core.playbook_of({"playbook": {"R-X": {"*": ["ру"]}}}), {"R-X": {"*": ["ру"]}})


if __name__ == "__main__":
    unittest.main()
