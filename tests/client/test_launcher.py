import json
import os
import sys
import unittest
from tempfile import TemporaryDirectory

from tracker import launcher

BASE = {"current": "1.0.0", "previous": "0.9.0", "pending": None, "bad": [], "max_seq": 0, "install_id": "x"}
CRASH, OK, RESTART = 1, 0, 75


def last(version, code, healthy=False):
    return {"version": version, "code": code, "healthy": healthy}


class NextStepTest(unittest.TestCase):
    def step(self, state=None, last=None, now=1000, **extra):
        return launcher.next_step(dict(BASE, **(state or {}), **extra), last, now)

    def test_start_runs_pending_unless_bad(self):
        self.assertEqual(self.step(pending="1.1.0")[:2], ("run", "1.1.0"))
        self.assertEqual(self.step(pending="1.1.0", bad=["1.1.0"])[:2], ("run", "1.0.0"))
        self.assertEqual(self.step()[:2], ("run", "1.0.0"))

    def test_pending_crash_before_healthy_goes_bad(self):
        action, version, s = self.step(last=last("1.1.0", CRASH), pending="1.1.0")
        self.assertEqual((action, version, s["pending"], s["bad"]), ("run", "1.0.0", None, ["1.1.0"]))

    def test_pending_restart_code_is_not_a_crash(self):
        action, version, s = self.step(last=last("1.1.0", RESTART), pending="1.1.0")
        self.assertEqual((action, version, s["bad"]), ("run", "1.1.0", []))

    def test_pending_healthy_is_promoted(self):
        action, version, s = self.step(last=last("1.1.0", RESTART, True), pending="1.1.0")
        self.assertEqual((action, version, s["current"], s["previous"], s["pending"]),
                         ("run", "1.1.0", "1.1.0", "1.0.0", None))
        self.assertEqual(self.step(last=last("1.1.0", OK, True), pending="1.1.0")[0], "exit")

    def test_restart_code_reruns_and_picks_new_pending(self):
        self.assertEqual(self.step(last=last("1.0.0", RESTART), pending="1.2.0")[:2], ("run", "1.2.0"))
        self.assertEqual(self.step(last=last("1.0.0", RESTART))[:2], ("run", "1.0.0"))

    def test_clean_exit_stops_launcher(self):
        self.assertEqual(self.step(last=last("1.0.0", OK))[0], "exit")

    def test_three_crashes_in_ten_minutes_roll_back(self):
        action, version, s = self.step(last=last("1.0.0", CRASH), crashes=[500, 900])
        self.assertEqual((action, version, s["current"], s["previous"], s["bad"]),
                         ("run", "0.9.0", "0.9.0", None, ["1.0.0"]))
        self.assertEqual(self.step(last=last("1.0.0", CRASH), crashes=[500])[:2], ("run", "1.0.0"))
        self.assertEqual(self.step(last=last("1.0.0", CRASH), crashes=[100, 900], now=1000 + 600)[:2], ("run", "1.0.0"))

    def test_crashes_without_previous_stop(self):
        for extra in ({"previous": None}, {"bad": ["0.9.0"]}):
            self.assertEqual(self.step(last=last("1.0.0", CRASH), crashes=[500, 900], **extra)[0], "stop")
        self.assertEqual(self.step(current=None, previous=None)[0], "stop")


def make_version(root, name, body):
    d = os.path.join(root, "versions", name, "tracker")
    os.makedirs(d)
    with open(os.path.join(d, "overlay.py"), "w") as f:
        f.write("import os, sys\nhere = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n" + body)


DIE = "sys.exit(1)\n"
HEALTHY_75 = "open(os.path.join(here, '.healthy'), 'w').close()\nsys.exit(75)\n"
CLOSE = "sys.exit(0)\n"


class RunTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.log = os.path.join(self.root, "logs", "launcher.log")

    def state(self, **kw):
        launcher.save_state(self.root, dict(BASE, current="1.0.0", previous=None, **kw))

    def run_launcher(self, steps=20):
        return launcher.run(self.root, log=self.log, python=sys.executable, max_steps=steps)

    def read(self):
        with open(os.path.join(self.root, "state.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_pending_crash_rolls_back_to_current(self):
        make_version(self.root, "1.0.0", CLOSE)
        make_version(self.root, "1.1.0", DIE)
        self.state(pending="1.1.0")
        self.assertEqual(self.run_launcher(), "exit")
        s = self.read()
        self.assertEqual((s["current"], s["pending"], s["bad"]), ("1.0.0", None, ["1.1.0"]))

    def test_healthy_pending_is_switched_and_old_versions_removed(self):
        for name in ("0.8.0", "0.9.0", "1.0.0"):
            make_version(self.root, name, CLOSE)
        make_version(self.root, "1.1.0", HEALTHY_75)
        os.makedirs(os.path.join(self.root, "versions", "1.2.0.tmp"))
        launcher.save_state(self.root, dict(BASE, current="1.0.0", previous="0.9.0", pending="1.1.0"))
        self.run_launcher(steps=3)  # 1.1.0 здорова и просит перезапуск без конца: шаги ограничены
        s = self.read()
        self.assertEqual((s["current"], s["previous"], s["pending"]), ("1.1.0", "1.0.0", None))
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "versions"))), ["1.0.0", "1.1.0", "1.2.0.tmp"])

    def test_three_current_crashes_switch_to_previous(self):
        make_version(self.root, "0.9.0", CLOSE)
        make_version(self.root, "1.0.0", DIE)
        launcher.save_state(self.root, dict(BASE, current="1.0.0", previous="0.9.0"))
        self.assertEqual(self.run_launcher(), "exit")
        s = self.read()
        self.assertEqual((s["current"], s["previous"], s["bad"]), ("0.9.0", None, ["1.0.0"]))

    def test_all_versions_crash_stops_with_log(self):
        make_version(self.root, "0.9.0", DIE)
        make_version(self.root, "1.0.0", DIE)
        launcher.save_state(self.root, dict(BASE, current="1.0.0", previous="0.9.0"))
        self.assertEqual(self.run_launcher(), ("stop", self.log))
        with open(self.log, encoding="utf-8") as f:
            self.assertIn("stop", f.read())

    def test_broken_state_is_recovered_from_versions(self):
        for name in ("0.9.0", "1.10.0", "1.2.0", "junk", "2.0.0.tmp"):
            make_version(self.root, name, CLOSE)
        with open(os.path.join(self.root, "state.json"), "w") as f:
            f.write("{oops")
        self.assertEqual(self.run_launcher(), "exit")
        s = self.read()
        self.assertEqual((s["current"], s["previous"], s["pending"], s["bad"]), ("1.10.0", None, None, []))
        self.assertEqual(len(s["install_id"]), 32)

    def test_missing_state_is_recovered_and_atomic_write_leaves_no_tmp(self):
        make_version(self.root, "1.0.0", CLOSE)
        self.assertEqual(launcher.load_state(self.root)["current"], "1.0.0")
        self.assertFalse(os.path.exists(os.path.join(self.root, "state.json.tmp")))

    def test_mark_healthy_creates_marker(self):
        make_version(self.root, "1.0.0", CLOSE)
        launcher.mark_healthy(self.root, "1.0.0")
        self.assertTrue(os.path.exists(os.path.join(self.root, "versions", "1.0.0", ".healthy")))

    def test_stale_marker_is_removed_before_start(self):
        make_version(self.root, "1.0.0", DIE)
        make_version(self.root, "1.1.0", DIE)
        launcher.mark_healthy(self.root, "1.1.0")
        self.state(pending="1.1.0")
        self.run_launcher(steps=1)
        self.assertEqual(self.read()["pending"], "1.1.0")  # одна попытка, старая отметка не засчитана
        self.run_launcher(steps=2)
        self.assertIn("1.1.0", self.read()["bad"])

    def test_command_and_second_instance(self):
        cmd = launcher.command("R", "1.0.0")
        self.assertEqual(cmd[1:], [os.path.join("R", "versions", "1.0.0", "tracker", "overlay.py"), "--installed"])
        self.assertTrue(cmd[0].endswith(os.path.join("runtime", "pythonw.exe")))
        alerts = []
        self.assertEqual(launcher.main(["--root", self.root], mutex=lambda: False, show=lambda: True,
                                       alert=lambda *a: alerts.append(a)), 0)
        self.assertEqual(alerts, [])  # окно уже запущенного клиента поднято — сообщение не нужно
        self.assertEqual(launcher.main(["--root", self.root], mutex=lambda: False, show=lambda: False,
                                       alert=lambda *a: alerts.append(a)), 0)
        self.assertEqual(len(alerts), 1)  # окна нет — игрок видит сообщение, а не тишину
        self.assertIn("DotaImprove", alerts[0][0])


class SecondLaunchTest(unittest.TestCase):
    """Второй клик по ярлыку при работающем клиенте поднимает его окно."""

    def test_picks_only_visible_client_window(self):
        windows = [(1, "Chrome_WidgetWin_1", "DotaImprove", True),   # сайт в браузере
                   (2, "CabinetWClass", "DotaImprove", True),        # папка установки в Проводнике
                   (3, "TkTopLevel", "DotaImprove", False),          # окно скрыто: клиент закрывается
                   (4, "TkTopLevel", "tk", True),
                   (5, "TkTopLevel", "DotaImprove", True)]
        self.assertEqual(launcher.pick_window(windows), 5)
        self.assertIsNone(launcher.pick_window(windows[:4]))

    def test_waits_for_window_of_a_client_that_is_starting(self):
        now, calls = [0.0], []

        def windows():
            calls.append(now[0])
            return [(7, "TkTopLevel", "DotaImprove", True)] if len(calls) >= 3 else []

        def sleep(seconds):
            now[0] += seconds

        self.assertTrue(launcher.show_running(windows, wait=5, clock=lambda: now[0], sleep=sleep, ask=lambda: False))
        self.assertEqual(len(calls), 3)
        now[0], calls[:] = 0.0, []
        self.assertFalse(launcher.show_running(lambda: calls.append(1) or [], wait=1, clock=lambda: now[0],
                                               sleep=sleep, ask=lambda: False))
        self.assertEqual(len(calls), 5)  # 1 с по 0,25 с — и сдаёмся с сообщением

    def test_hidden_window_is_asked_to_show_itself(self):
        """Окно закрыто крестиком во время проверки обновлений (withdraw): видимого нет, лаунчер просит клиента
        показать его, и как только клиент сделал deiconify — выводит вперёд. Раньше здесь был тупик."""
        now, asks = [0.0], []

        def ask():
            asks.append(now[0])
            return True

        hidden, visible = [(3, "TkTopLevel", "DotaImprove", False)], [(3, "TkTopLevel", "DotaImprove", True)]
        hidden_then_shown = iter([hidden, hidden, visible])
        self.assertTrue(launcher.show_running(lambda: next(hidden_then_shown), wait=5, clock=lambda: now[0],
                                               sleep=lambda s: now.__setitem__(0, now[0] + s), ask=ask))
        self.assertEqual(len(asks), 1)  # событие подано один раз, дальше только ждём окно
        # клиент ещё не завёл событие (запускается) — спрашиваем на каждом круге, пока не выйдет
        tries, now[0] = [], 0.0
        self.assertFalse(launcher.show_running(lambda: [], wait=0.5, clock=lambda: now[0],
                                               sleep=lambda s: now.__setitem__(0, now[0] + s),
                                               ask=lambda: tries.append(1) or False))
        self.assertEqual(len(tries), 3)

    @unittest.skipUnless(sys.platform == "win32", "именованные события Windows")
    def test_show_event_reaches_the_client(self):
        name = "Local\\DotaImproveShowWindowTest%d" % os.getpid()  # своё имя: не задеть настоящий клиент
        self.assertFalse(launcher.ask_to_show(name))  # клиента нет — лаунчер покажет сообщение
        signal = launcher.ShowSignal(name)
        self.addCleanup(signal.close)
        self.assertFalse(signal.poll())
        self.assertTrue(launcher.ask_to_show(name))
        self.assertTrue(signal.poll())
        self.assertFalse(signal.poll())  # автосброс: одна просьба — один показ
        signal.close()
        self.assertFalse(signal.poll())

    @unittest.skipUnless(sys.platform == "win32", "именованные события Windows")
    def test_foreign_event_with_same_name_does_not_steal_focus(self):
        from ctypes import wintypes
        name = "Local\\DotaImproveShowWindowForeign%d" % os.getpid()
        kernel = launcher._kernel()
        foreign = kernel.CreateEventW(None, True, True, name)  # чужое: ручной сброс, уже поднято
        self.addCleanup(kernel.CloseHandle, wintypes.HANDLE(foreign))
        self.assertTrue(foreign)
        signal = launcher.ShowSignal(name)
        self.addCleanup(signal.close)
        self.assertIsNone(signal.handle)
        self.assertFalse(signal.poll())
        self.assertFalse(signal.poll())

    def test_message_box_stays_on_top(self):
        calls = []
        launcher.message_box("текст", 0x40, box=lambda *a: calls.append(a))
        self.assertEqual(calls[0][:3], (0, "текст", "DotaImprove"))
        self.assertEqual(calls[0][3] & (launcher.MB_TOPMOST | launcher.MB_SETFOREGROUND),
                         launcher.MB_TOPMOST | launcher.MB_SETFOREGROUND)
        self.assertEqual(calls[0][3] & 0xF0, 0x40)

    def test_message_text_follows_language_setting(self):
        with TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "profile"))
            with open(os.path.join(root, "profile", "settings.json"), "w", encoding="utf-8") as f:
                json.dump({"lang": "en"}, f)
            self.assertIn("already running", launcher.text(root, "launch.running"))
            self.assertIn("Details: C:/x.log", launcher.text(root, "launch.failed", log="C:/x.log"))
            with open(os.path.join(root, "profile", "settings.json"), "w", encoding="utf-8") as f:
                json.dump({"lang": "ru"}, f)
            self.assertIn("уже запущен", launcher.text(root, "launch.running"))

    def test_message_text_survives_odd_current_in_state(self):
        # current числом или списком — не повод уронить сообщение об ошибке запуска
        for current in (5, ["1.0.0"], {"v": 1}):
            with TemporaryDirectory() as root:
                with open(os.path.join(root, "state.json"), "w", encoding="utf-8") as f:
                    json.dump({"current": current}, f)
                self.assertIn("DotaImprove", launcher.text(root, "launch.running"))

    def test_installed_launcher_reads_dictionary_of_current_version(self):
        """В установке launcher.pyw лежит в корне без i18n.py рядом: словарь — из versions/<current>/tracker."""
        here = os.path.dirname(os.path.abspath(launcher.__file__))
        with TemporaryDirectory() as root, TemporaryDirectory() as alone:
            tracker = os.path.join(root, "versions", "1.0.0", "tracker")
            os.makedirs(tracker)
            with open(os.path.join(here, "i18n.py"), encoding="utf-8") as f:
                source = f.read()
            with open(os.path.join(tracker, "i18n.py"), "w", encoding="utf-8") as f:
                f.write(source.replace("is already running", "IS RUNNING (from version)"))
            with open(os.path.join(root, "state.json"), "w", encoding="utf-8") as f:
                json.dump({"current": "1.0.0"}, f)
            os.makedirs(os.path.join(root, "profile"))
            with open(os.path.join(root, "profile", "settings.json"), "w", encoding="utf-8") as f:
                json.dump({"lang": "en"}, f)
            copy = os.path.join(alone, "launcher.pyw")
            with open(launcher.__file__, encoding="utf-8") as f, open(copy, "w", encoding="utf-8") as out:
                out.write(f.read())
            import importlib.machinery
            import importlib.util
            loader = importlib.machinery.SourceFileLoader("launcher_copy", copy)
            spec = importlib.util.spec_from_loader("launcher_copy", loader)
            module = importlib.util.module_from_spec(spec)
            loader.exec_module(module)
            self.assertIn("IS RUNNING (from version)", module.text(root, "launch.running"))
            os.remove(os.path.join(tracker, "i18n.py"))  # словаря нет — запасной текст, а не падение
            self.assertIn("DotaImprove", module.text(root, "launch.running"))


class ClosedByUserTest(unittest.TestCase):
    def test_pending_closed_before_healthy_is_not_bad(self):
        state = {"current": "1.0.0", "previous": None, "pending": "1.1.0", "bad": [], "install_id": "x"}
        action, version, new = launcher.next_step(state, {"version": "1.1.0", "code": 0, "healthy": False}, now=100)
        self.assertEqual((action, version, new["pending"], new["bad"]), ("exit", None, "1.1.0", []))
        action, version, new = launcher.next_step(state, {"version": "1.1.0", "code": 1, "healthy": False}, now=100)
        self.assertEqual((action, version, new["pending"], new["bad"]), ("run", "1.0.0", None, ["1.1.0"]))


class LoggedSpawnTest(unittest.TestCase):
    def test_child_output_keeps_earlier_launcher_lines(self):
        """Падение версии пишет трассировку в журнал после строк сторожа, а не поверх них."""
        with TemporaryDirectory() as root:
            log = os.path.join(root, "profile", "logs", "launcher.log")
            spawn = launcher.logged_spawn(root, log, dict(os.environ))
            self.assertEqual(spawn([sys.executable, "-c", "pass"]), 0)
            with open(log, "a", encoding="utf-8") as f:
                f.write("0.1.0: code 75, healthy=True\n")
            crash = "import sys; sys.stderr.write('boom ' * 20); sys.exit(3)"
            self.assertEqual(spawn([sys.executable, "-c", crash]), 3)
            with open(log, "a", encoding="utf-8") as f:
                f.write("0.1.1: code 3, healthy=False\n")
            with open(log, encoding="utf-8") as f:
                text = f.read()
            self.assertLess(text.index("0.1.0: code 75"), text.index("boom"))
            self.assertLess(text.index("boom"), text.index("0.1.1: code 3"))


if __name__ == "__main__":
    unittest.main()
