"""Чек-лист «Dota настроена», старые cfg разработки и «Сообщить о проблеме» — на временной папке Steam."""
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tracker import gsi_setup, i18n, installed, overlay_trace, problem_report

# Как в настоящем localconfig.vdf (Steam 2026): регистр ключей разный, LaunchOptions внутри apps/570.
LOCALCONFIG = '''"UserLocalConfigStore"
{
\t"Software"
\t{
\t\t"Valve"
\t\t{
\t\t\t"Steam"
\t\t\t{
\t\t\t\t"apps"
\t\t\t\t{
\t\t\t\t\t"570"
\t\t\t\t\t{
\t\t\t\t\t\t"LastPlayed"\t\t"1796681513"
\t\t\t\t\t\t"LaunchOptions"\t\t"%s"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
'''
VIDEO = '''"config"
{
\t"setting.defaultres"\t\t"1920"
\t"setting.fullscreen"\t\t"%s"
\t"setting.coop_fullscreen"\t\t"0"
\t"setting.nowindowborder"\t\t"%s"
}
'''


class SteamFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.steam = tmp.name
        self.roots = [self.steam]

    def user(self, account, options=None, video=None, age=0):
        base = os.path.join(self.steam, "userdata", str(account))
        if options is not None:
            os.makedirs(os.path.join(base, "config"), exist_ok=True)
            path = os.path.join(base, "config", "localconfig.vdf")
            with open(path, "w", encoding="utf-8") as f:
                f.write(LOCALCONFIG % options)
            os.utime(path, (time.time() - age, time.time() - age))
        if video is not None:
            folder = os.path.join(base, "570", "local", "cfg")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "video.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(VIDEO % video)
            os.utime(path, (time.time() - age, time.time() - age))


class LaunchOptionsTest(SteamFolder):
    def test_flag_of_the_account(self):
        self.user(42, "-novid -gamestateintegration -console")
        self.user(7, "", age=-100)   # другой пользователь свежее, но спрашиваем про 42
        self.assertTrue(gsi_setup.has_gsi_flag(gsi_setup.launch_options(42, self.roots)))
        self.assertFalse(gsi_setup.has_gsi_flag(gsi_setup.launch_options(7, self.roots)))

    def test_without_account_newest_user(self):
        self.user(42, "-gamestateintegration", age=1000)
        self.user(7, "-novid")
        self.assertEqual(gsi_setup.launch_options(None, self.roots), "-novid")
        self.assertEqual(gsi_setup.launch_options(999, self.roots), "-novid")  # аккаунт сайта не на этом ПК

    def test_flag_must_be_whole_word(self):
        for options, want in (("-gamestateintegration", True), ("-GameStateIntegration", True),
                              ("-gamestateintegration2", False), ("+gamestateintegration", False), ("", False)):
            self.assertEqual(gsi_setup.has_gsi_flag(options), want, options)

    def test_no_files(self):
        self.assertIsNone(gsi_setup.launch_options(42, self.roots))
        self.assertIsNone(gsi_setup.video_mode(42, self.roots))

    def test_broken_localconfig(self):
        os.makedirs(os.path.join(self.steam, "userdata", "42", "config"))
        with open(os.path.join(self.steam, "userdata", "42", "config", "localconfig.vdf"), "w") as f:
            f.write('"UserLocalConfigStore" { "Software" {')
        self.assertIsNone(gsi_setup.launch_options(42, self.roots))

    def test_dota_never_configured(self):
        self.user(42, "x")
        path = os.path.join(self.steam, "userdata", "42", "config", "localconfig.vdf")
        with open(path, "w", encoding="utf-8") as f:
            f.write(LOCALCONFIG.replace('"570"', '"620"') % "-gamestateintegration")
        self.assertIsNone(gsi_setup.launch_options(42, self.roots))


class VideoModeTest(SteamFolder):
    def test_modes(self):
        for (full, border), want in ((("0", "1"), "borderless"), (("1", "1"), "fullscreen"),
                                     (("1", "0"), "fullscreen"), (("0", "0"), "windowed")):
            self.user(42, video=(full, border))
            self.assertEqual(gsi_setup.video_mode(42, self.roots), want)


class LegacyTest(SteamFolder):
    def dota(self, text):
        d = os.path.join(self.steam, "game", "dota")
        os.makedirs(os.path.join(d, gsi_setup.CFG_SUBDIR))
        path = os.path.join(d, gsi_setup.CFG_SUBDIR, gsi_setup.LEGACY_NAME)
        if text is not None:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        return d, path

    def test_old_dev_file_found_and_renamed_on_request(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "gsi", gsi_setup.LEGACY_NAME),
                  encoding="utf-8") as f:
            d, path = self.dota(f.read())
        self.assertEqual(gsi_setup.legacy_cfgs([d]), [path])
        new = gsi_setup.disable_legacy(path)
        self.assertEqual(new, path + ".disabled")
        self.assertFalse(os.path.exists(path))
        self.assertEqual(gsi_setup.legacy_cfgs([d]), [])

    def test_foreign_file_with_same_name_is_left(self):
        d, _ = self.dota('"other"\n{\n  "uri" "http://127.0.0.1:30100/"\n}\n')
        self.assertEqual(gsi_setup.legacy_cfgs([d]), [])

    def test_only_legacy_name_can_be_disabled(self):
        d, _ = self.dota(None)
        with self.assertRaises(ValueError):
            gsi_setup.disable_legacy(gsi_setup.cfg_path(d))


class ChecklistViewTest(unittest.TestCase):
    def setUp(self):
        i18n.set_lang("ru")

    def view(self, **changed):
        st = {"profile": None, "busy": False, "dota_ok": True, "gsi": installed.WAITING, "notes": {},
              "form": {"capture": False, "winprob": True, "font": 13, "alpha": 0.87}, "restart": False,
              "idle": True, "checking": False, "pending": None, "version": "0.1.13",
              "files": {"flag": True, "mode": "borderless", "legacy": []}}
        return installed.panel_view({**st, **changed})

    def checks(self, **changed):
        return {c["key"]: c for c in self.view(**changed)["steps"][1]["checks"]}

    def test_all_green_after_first_packet_is_short(self):
        self.assertEqual(self.checks(gsi="Dota подключена · драфт"), {})
        checks = {c["key"]: c for c in installed.dota_checks(True, True, {"flag": True, "mode": "borderless"})}
        self.assertEqual({k: c["state"] for k, c in checks.items()},
                         {"cfg": "ok", "flag": "ok", "gsi": "ok", "window": "ok"})
        self.assertTrue(all(c["button"] is None for c in checks.values()))

    def test_red_lines_lead_to_action(self):
        checks = self.checks(dota_ok=False, files={"flag": False, "mode": "fullscreen", "legacy": ["x"]})
        self.assertEqual([k for k, c in checks.items() if c["state"] == "bad"], ["cfg", "flag", "window", "legacy"])
        self.assertEqual(checks["flag"]["button"]["key"], "steamprops")
        self.assertEqual(checks["legacy"]["button"]["key"], "legacy")
        self.assertIn("-gamestateintegration", checks["flag"]["text"])
        self.assertEqual(checks["gsi"]["state"], "wait")

    def test_red_line_keeps_dota_step_open_and_gets_the_gold(self):
        linked = {"account_id": 42, "name": "x"}
        view = self.view(profile=linked, files={"flag": False, "mode": "borderless", "legacy": []})
        self.assertFalse(view["steps"][1]["done"])
        self.assertEqual(view["summary"], i18n.t("win.todo", list="Dota 2"))
        flag = next(c for c in view["steps"][1]["checks"] if c["key"] == "flag")
        self.assertTrue(flag["button"]["primary"])
        self.assertFalse(view["steps"][1]["buttons"][0]["primary"])
        legacy_only = self.view(profile=linked, files={"flag": True, "mode": "borderless", "legacy": ["x"]})
        self.assertTrue(legacy_only["steps"][1]["done"])  # старый cfg — предложение, не помеха
        playing = self.view(profile=linked, gsi="Dota подключена · в матче",
                            files={"flag": False, "mode": "fullscreen", "legacy": []})
        self.assertTrue(playing["steps"][1]["done"])      # данные идут — значит флаг на деле стоит

    def test_beta_notice_in_steam_step(self):
        linked = {"account_id": 42, "name": "x"}
        me = {"account_id": 42, "heroes": [], "consent_needed": True, "seat": True, "queue": None}
        view = self.view(profile=linked, gsi="Dota подключена", me=me)
        row = view["steps"][0]["checks"][0]
        self.assertEqual((row["state"], row["button"]["key"]), ("bad", "consent"))
        self.assertTrue(row["button"]["primary"])  # подключение готово — условия следующий шаг
        queue = self.view(profile=linked, me={**me, "consent_needed": False, "seat": False, "queue": 3})
        self.assertEqual(queue["steps"][0]["checks"][0]["text"], "Бета по приглашениям: ты в очереди №3")
        self.assertEqual(self.view(profile=linked, me={"account_id": 42, "heroes": []})["steps"][0]["checks"], [])
        self.assertEqual(self.view(profile=None, me=me)["steps"][0]["checks"], [])  # отвязан — не показываем

    def test_unknown_is_not_red(self):
        checks = self.checks(files={"flag": None, "mode": None, "legacy": []})
        self.assertEqual((checks["flag"]["state"], checks["window"]["state"]), ("wait", "wait"))

    def test_no_dota_or_not_read_yet_no_checklist(self):
        self.assertEqual(self.view(dota_ok=None)["steps"][1]["checks"], [])
        self.assertEqual(self.view(files=None)["steps"][1]["checks"], [])

    def test_english(self):
        i18n.set_lang("en")
        self.addCleanup(i18n.set_lang, "ru")
        checks = self.checks(files={"flag": False, "mode": "windowed", "legacy": []})
        self.assertTrue(checks["flag"]["text"].startswith("Add -gamestateintegration"))


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.trace = os.path.join(tmp.name, "logs", overlay_trace.NAME)
        os.makedirs(os.path.dirname(self.trace))
        now = time.time()
        stamp = lambda ago: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - ago)) + ".000"  # noqa: E731
        with open(self.trace, "w", encoding="utf-8") as f:
            for ago, kind in ((3600, "old"), (600, "gsi"), (60, "error")):
                f.write(json.dumps({"t": stamp(ago), "kind": kind,
                                    "where": r"C:\Users\Lesha\AppData\Local\DotaImprove"}) + "\n")
        self.now = now

    def test_last_15_minutes_and_redacted(self):
        with mock.patch.object(problem_report.os.path, "expanduser", return_value=r"C:\Users\Lesha"), \
                mock.patch.dict(os.environ, {"USERNAME": "Lesha"}):
            path, text, n = problem_report.write_report(os.path.join(self.tmp, "reports"), "0.1.13", self.trace,
                                                        now=self.now)
        self.assertEqual(n, 2)
        self.assertTrue(text.startswith("DotaImprove 0.1.13\n"))
        self.assertNotIn("Lesha", text)
        self.assertNotIn('"old"', text)
        self.assertIn(r"~\\AppData", text)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), text)

    def test_redact_every_spelling(self):
        """Рецензия w2, находка 2: регистр, имена 8.3, удвоенные и четверные слэши, прямые слэши."""
        home, short = r"C:\Users\Lesha", r"C:\Users\LESHA~1"
        err = json.dumps(str(OSError(2, "нет файла", r"C:\Users\Lesha\AppData\x.json")))  # repr + JSON
        cases = {
            "регистр имени": r"C:\Users\LESHA\AppData и lesha в тексте",
            "8.3": r"C:\Users\LESHA~1\AppData\Local\Temp\a.tmp",
            "8.3 в JSON": json.dumps(r"C:\Users\LESHA~1\AppData"),
            "двойные слэши": json.dumps(r"C:\Users\Lesha\AppData"),
            "четверные слэши": json.dumps({"error": err}),
            "прямые слэши": "C:/Users/Lesha/AppData/Local",
            "смешанные": r"c:\\users/lesha\\appdata",
        }
        self.assertIn("\\\\\\\\", cases["четверные слэши"])
        for name, text in cases.items():
            with self.subTest(name):
                out = problem_report.redact(text, home=home, user="Lesha", short_home=short)
                self.assertNotIn("lesha", out.lower(), out)
                self.assertNotIn("~1", out, out)

    def test_redact_short_and_unicode_names(self):
        out = problem_report.redact(r"C:\Users\Al\AppData Alt+Tab", home=r"C:\Users\Al", user="Al", short_home="")
        self.assertEqual(out, r"~\AppData Alt+Tab")   # короткое имя — только в пути, слово «Alt» цело
        out = problem_report.redact(r"C:\Users\9F7E~1\Temp ЛЁША", home=r"C:\Users\Лёша", user="Лёша",
                                    short_home=r"C:\Users\9F7E~1")
        self.assertNotIn("ЛЁША", out)
        self.assertNotIn("9F7E", out)
        out = problem_report.redact(json.dumps(r"D:\Profiles\lesha\x"), home=r"D:\Profiles\lesha", user="lesha",
                                    short_home="")
        self.assertNotIn("lesha", out)
        other = problem_report.redact(r"C:\Users\Public\Documents", home=r"C:\Users\Lesha", user="Lesha",
                                      short_home="")
        self.assertNotIn("Public", other)  # любой сегмент после Users может быть именем

    def test_issue_url(self):
        url = urllib.parse.urlsplit(problem_report.issue_url("0.1.13"))
        self.assertEqual((url.scheme, url.netloc), ("https", "github.com"))
        query = urllib.parse.parse_qs(url.query)
        self.assertEqual((query["template"], query["title"]), (["client-problem.md"], ["[0.1.13] "]))
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(__file__), "..", "..", ".github",
                                                    "ISSUE_TEMPLATE", "client-problem.md")))

    def panel(self, attach):
        window = SimpleNamespace(clip=[], clipboard_clear=lambda: None)
        window.clipboard_append = window.clip.append
        client = SimpleNamespace(profile=Path(self.tmp))
        return SimpleNamespace(client=client, notes={}, report_log=attach, window=window)

    def test_button_without_tick_opens_form_only(self):
        panel = self.panel(False)
        with mock.patch.object(installed.webbrowser, "open") as browser, \
                mock.patch.object(problem_report, "show_file") as shown:
            installed.Panel.report_problem(panel)
        browser.assert_called_once()
        shown.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "reports")))
        self.assertEqual(panel.window.clip, [])

    def test_button_with_tick_saves_log_and_copies(self):
        panel = self.panel(True)
        with mock.patch.object(installed.webbrowser, "open") as browser, \
                mock.patch.object(problem_report, "show_file") as shown:
            installed.Panel.report_problem(panel)
        browser.assert_called_once()
        (path,), _ = shown.call_args
        self.assertTrue(path.startswith(os.path.join(self.tmp, "reports")))
        self.assertEqual(len(panel.window.clip), 1)
        self.assertIn(os.path.basename(path), panel.notes["report"])


if __name__ == "__main__":
    unittest.main()
