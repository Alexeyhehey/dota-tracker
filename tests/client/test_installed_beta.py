import json
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from tracker import installed, launcher


class InstalledUpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "client.json").write_text(json.dumps({
            "server": "https://example.com",
            "manifest": "https://example.com/manifest.json",
            "release_keys": {"test": "01" * 32},
        }), encoding="utf-8")
        self.version = installed.VERSION
        (self.root / "versions" / self.version).mkdir(parents=True)
        self.now = 0
        self.client = installed.Installed(self.root, clock=lambda: self.now)
        self.state = launcher.load_state(self.root)
        self.client.check_updates = lambda: None

    def panel(self, **attrs):
        """Окно без Tk: логика настроек и такта работает на простых полях."""
        form = {key: self.client.settings[key] for key in ("capture", "winprob", "font", "alpha")}
        return SimpleNamespace(client=self.client, form=form, notes={}, **attrs)

    def test_overlay_settings_are_saved_together_and_capture_is_opt_in(self):
        self.assertFalse(self.client.settings["capture"])
        panel = self.panel()
        panel.form.update(capture=True, winprob=False, font=19, alpha=0.755)
        self.assertTrue(installed.Panel.save_overlay(panel))
        new_client = installed.Installed(self.root)
        self.assertEqual(new_client.settings, {**self.client.settings, "capture": True, "winprob": False,
                                              "font": 19, "alpha": 0.755, "gsi_port": 3011})
        # недопустимое значение не пишется и не остаётся в форме
        panel.form.update(capture=False, font=5)
        self.assertFalse(installed.Panel.save_overlay(panel))
        self.assertTrue(installed.Installed(self.root).settings["capture"])
        self.assertEqual((panel.form["font"], panel.form["capture"]), (19, True))
        self.assertIn("от 8 до 40", panel.notes["overlay"])
        panel.form.update(capture=False)
        self.assertTrue(installed.Panel.save_overlay(panel))
        self.assertFalse(installed.Installed(self.root).settings["capture"])
        self.assertIsNone(panel.notes["overlay"])

    def test_steppers_stay_inside_the_allowed_range(self):
        self.assertEqual([installed.stepped("font", 8, -1), installed.stepped("font", 13, 1),
                          installed.stepped("font", 40, 1)], [8, 14, 40])
        self.assertEqual([installed.stepped("alpha", 0.87, 1), installed.stepped("alpha", 0.98, 1),
                          installed.stepped("alpha", 0.2, -1), installed.stepped("alpha", 0.87, -1)],
                         [0.92, 1.0, 0.2, 0.82])
        for key in installed.STEPS:
            value = self.client.settings[key]
            for direction in (1, -1):
                for _ in range(60):
                    value = installed.stepped(key, value, direction)
                    self.assertTrue(installed.settings.SPEC[key][1](value), (key, value))

    def test_restart_for_new_settings_only_outside_a_match(self):
        panel = self.panel(busy=False, idle=lambda: False, root=Mock())
        installed.Panel.restart(panel)
        self.assertEqual(self.client.exit_code, 0)
        panel.root.destroy.assert_not_called()
        panel.idle = lambda: True
        self.client.checking = True  # обновление качается: не рвём загрузку
        installed.Panel.restart(panel)
        self.assertEqual(self.client.exit_code, 0)
        self.client.checking = False
        installed.Panel.restart(panel)
        self.assertEqual(self.client.exit_code, launcher.RESTART)
        panel.root.destroy.assert_called_once()

    def test_downloaded_version_waits_until_idle(self):
        self.client.pending = "0.1.1"
        self.now = installed.HEALTHY_AFTER
        self.client.tick(idle=False)
        self.assertEqual(self.client.exit_code, 0)
        self.assertTrue((self.root / "versions" / self.version / ".healthy").exists())
        self.client.tick(idle=True)
        self.assertEqual(self.client.exit_code, launcher.RESTART)

    def test_panel_refreshes_dota_status_and_waits_for_steam_before_restart(self):
        self.client.pending = "0.1.1"
        self.now = installed.HEALTHY_AFTER
        panel = SimpleNamespace(client=self.client, poll=Mock(), close_requested=False,
                                idle=lambda: True, busy=True, gsi_status=lambda: "Dota подключена",
                                root=Mock(), refresh=Mock(), gsi_text=installed.WAITING, tick=Mock(),
                                matchend=None, profile=None)
        installed.Panel.tick(panel)
        self.assertEqual(panel.gsi_text, "Dota подключена")
        panel.refresh.assert_called_once_with()
        self.assertEqual(self.client.exit_code, 0)
        panel.root.destroy.assert_not_called()
        panel.busy = False
        installed.Panel.tick(panel)
        self.assertEqual(self.client.exit_code, launcher.RESTART)
        panel.root.destroy.assert_called_once()

    def test_tick_shows_the_window_when_the_launcher_asks(self):
        panel = SimpleNamespace(client=self.client, poll=Mock(), close_requested=False, idle=lambda: True, busy=False,
                                gsi_status=None, root=Mock(), refresh=Mock(), tick=Mock(), profile=None, matchend=None,
                                show=Mock(), show_signal=SimpleNamespace(poll=lambda: False))
        installed.Panel.tick(panel)
        panel.show.assert_not_called()
        panel.show_signal.poll = lambda: True
        installed.Panel.tick(panel)
        panel.show.assert_called_once_with()

    def test_tick_retries_unsent_match_end_only_when_linked(self):
        panel = SimpleNamespace(client=self.client, poll=Mock(), close_requested=False, idle=lambda: True, busy=False,
                                gsi_status=None, root=Mock(), refresh=Mock(), tick=Mock(), profile=None,
                                matchend=Mock())
        installed.Panel.tick(panel)
        panel.matchend.retry.assert_not_called()
        panel.profile = {"account_id": "1"}
        installed.Panel.tick(panel)
        panel.matchend.retry.assert_called_once_with()

    def test_linking_flushes_the_match_end_queue_once(self):
        panel = SimpleNamespace(client=self.client, profile=None, busy=True, notes={}, matchend=Mock())
        self.client.messages.put(("steam-result", ({"account_id": "1"}, "")))
        self.client.messages.put(("steam-result", ({"account_id": "1"}, "")))  # повторная проверка профиля
        installed.Panel.poll(panel)
        panel.matchend.flush.assert_called_once_with()

    def test_healthy_candidate_is_promoted_without_waiting_for_next_shutdown(self):
        previous = "0.0.9"
        (self.root / "versions" / previous).mkdir()
        launcher.save_state(self.root, dict(self.state, current=previous, pending=self.version))
        self.now = installed.HEALTHY_AFTER
        self.client.tick(idle=True)
        state = launcher.load_state(self.root)
        self.assertEqual(state["current"], self.version)
        self.assertEqual(state["previous"], previous)
        self.assertIsNone(state["pending"])


def view_state(**changed):
    base = {"profile": None, "busy": False, "dota_ok": False, "gsi": installed.WAITING, "notes": {},
            "form": {"capture": False, "winprob": True, "font": 13, "alpha": 0.87}, "restart": False, "idle": True,
            "checking": False, "pending": None, "version": "1.2.3"}
    return {**base, **changed}


LINKED = {"account_id": "42", "name": "Игрок"}
FILES_BAD = {"flag": False, "mode": "fullscreen",
             "legacy": [r"D:\SteamLibrary\steamapps\common\dota 2 beta\game\dota\cfg\gamestate_integration"
                        r"\gamestate_integration_tracker.cfg"]}


class PanelViewTest(unittest.TestCase):
    """Что показывает окно клиента — без Tk."""

    def buttons(self, view):
        return {b["key"]: b for step in view["steps"] for b in step["buttons"]}

    def test_fps_counter_over_the_hero_bar_gives_one_tip(self):
        self.assertEqual(installed.panel_view(view_state())["overlay_note"], "")
        tip = installed.panel_view(view_state(overlay_tip=True))["overlay_note"]
        self.assertTrue(tip.startswith("Счётчик FPS поверх полосы героев"), tip)
        # сообщение о сохранении настроек важнее совета
        self.assertEqual(installed.panel_view(view_state(overlay_tip=True, notes={"overlay": "x"}))["overlay_note"], "x")

    def test_steam_performance_monitor_gets_an_exact_tip(self):
        tip = installed.panel_view(view_state(overlay_tip={"steam": "F1"}))["overlay_note"]
        self.assertIn("Монитор производительности Steam", tip)
        self.assertIn("F1", tip)
        top_wide = lambda account: {"corner": 1, "level": 4, "hotkey": "F1"}  # noqa: E731 — как у владельца 09.12
        self.assertEqual(installed.steam_perf_tip("42", False, top_wide), {"steam": "F1"})  # сразу, ещё до драфта
        top_small = lambda account: {"corner": 2, "level": 1, "hotkey": ""}  # noqa: E731 — только число FPS в углу
        self.assertIsNone(installed.steam_perf_tip("42", False, top_small))
        self.assertEqual(installed.steam_perf_tip("42", True, top_small), {"steam": ""})
        self.assertIn("F1", installed.overlay_tip_text({"steam": ""}))
        bottom = lambda account: {"corner": 3, "level": 4, "hotkey": "F1"}  # noqa: E731
        self.assertIsNone(installed.steam_perf_tip("42", False, bottom))
        self.assertIs(installed.steam_perf_tip("42", True, bottom), True)  # закрыл кто-то другой — общий совет
        self.assertIs(installed.steam_perf_tip(None, True, lambda account: None), True)

    def test_match_end_line_shows_under_the_linked_steam_step(self):
        text = installed.panel_view(view_state(profile=LINKED, matchend="Матч 5 ждёт сети"))["steps"][0]["text"]
        self.assertEqual(text, "Привязан · Игрок\nМатч 5 ждёт сети")
        self.assertEqual(installed.panel_view(view_state(profile=LINKED))["steps"][0]["text"], "Привязан · Игрок")
        unlinked = installed.panel_view(view_state(matchend="Матч 5 ждёт сети"))["steps"][0]["text"]
        self.assertNotIn("Матч", unlinked)

    def test_first_run_points_at_steam_with_the_only_gold_button(self):
        view = installed.panel_view(view_state())
        self.assertEqual(view["summary"], "Осталось настроить: Steam, Dota 2")
        self.assertFalse(view["ready"])
        self.assertEqual([step["done"] for step in view["steps"]], [False, False, False])
        self.assertEqual([key for key, b in self.buttons(view).items() if b["primary"]], ["link"])
        self.assertEqual(view["version"], "Версия 1.2.3 · стабильный канал")

    def test_after_steam_the_gold_button_moves_to_dota(self):
        view = installed.panel_view(view_state(profile=LINKED))
        self.assertEqual(view["steps"][0]["text"], "Привязан · Игрок")
        self.assertEqual([key for key, b in self.buttons(view).items() if b["primary"]], ["setup"])
        self.assertEqual(sorted(self.buttons(view)), ["dashboard", "setup", "unlink"])

    def test_ready_state_has_no_gold_and_tells_to_enter_a_match(self):
        view = installed.panel_view(view_state(profile=LINKED, dota_ok=True))
        self.assertTrue(view["ready"])
        self.assertEqual(view["summary"], "Всё готово. Зайди в матч — панель появится сама.")
        self.assertEqual([b["primary"] for b in self.buttons(view).values()], [False, False, False])
        self.assertEqual([step["done"] for step in view["steps"]], [True, True, False])

    def test_live_connection_proves_dota_is_configured(self):
        view = installed.panel_view(view_state(profile=LINKED, dota_ok=None, gsi="Dota подключена · в матче"))
        self.assertEqual([step["done"] for step in view["steps"]], [True, True, True])
        self.assertEqual(view["summary"], "Dota на связи — панель работает.")

    def test_missing_dota_is_said_plainly(self):
        view = installed.panel_view(view_state(dota_ok=None, steam=True))
        self.assertIn("Steam есть, но Dota 2 нет в его библиотеках", view["steps"][1]["text"])
        self.assertIn("Хранилище", view["steps"][1]["text"])

    def test_missing_steam_is_said_before_any_press(self):
        """Чистая Windows без Steam: шаг Dota сразу (без нажатия «Настроить Dota») называет причину и шаг."""
        for lang, cause, step in (("ru", "Steam не найден на этом ПК", "нажми «Настроить Dota»"),
                                  ("en", "Steam wasn't found on this PC", "press “Set up Dota”")):
            with self.subTest(lang=lang):
                installed.i18n.set_lang(lang)
                self.addCleanup(installed.i18n.set_lang, "ru")
                text = installed.panel_view(view_state(dota_ok=None, steam=False))["steps"][1]["text"]
                self.assertIn(cause, text)
                self.assertIn(step, text)

    def test_steam_found_needs_the_folder_not_just_the_registry(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertTrue(installed.steam_found([root]))
            self.assertFalse(installed.steam_found([os.path.join(root, "нет")]))
            self.assertFalse(installed.steam_found([]))

    def test_window_fits_the_work_area(self):
        area = (0, 0, 1024, 728)  # 1024×768 минус панель задач
        self.assertEqual(installed.fit_window(600, 40, 50, area), (600, False, None))
        height, scroll, top = installed.fit_window(900, 40, 50, area)
        self.assertEqual((height, scroll, top), (688, True, 0))
        self.assertEqual(installed.fit_window(600, 40, 200, area), (600, False, 88))  # низ ушёл за край — вверх
        self.assertEqual(installed.fit_window(900, 40, 50, None), (900, False, None))

    def test_minimized_window_is_not_moved_or_resized(self):
        """Свёрнутое окно стоит в -32000: fit не должен его двигать, иначе оно разворачивается квадратиком 16x28."""
        calls = []

        class Win:
            def state(self):
                return "iconic"

            def __getattr__(self, name):
                return lambda *a, **k: calls.append(name)

        panel = installed.Panel.__new__(installed.Panel)
        panel.canvas, panel.window = Win(), Win()
        installed.Panel.fit(panel, 700)
        self.assertEqual(calls, [])
        self.assertEqual(panel.content_h, 700)  # при показе refit подгонит по запомненной высоте

    def test_busy_account_disables_its_buttons_but_not_the_dashboard(self):
        view = installed.panel_view(view_state(profile=LINKED, busy=True, notes={"steam": "Запрашиваем код…"}))
        self.assertEqual({k: b["enabled"] for k, b in self.buttons(view).items()},
                         {"dashboard": True, "unlink": False, "setup": True})
        self.assertEqual(view["steps"][0]["text"], "Запрашиваем код…")

    def test_changed_settings_offer_restart_only_when_idle(self):
        view = installed.panel_view(view_state(restart=True))
        self.assertEqual(view["overlay_note"], installed.RESTART_NOTE)
        self.assertEqual((view["restart"]["text"], view["restart"]["enabled"]), ("Перезапустить", True))
        in_match = installed.panel_view(view_state(restart=True, idle=False))
        self.assertEqual((in_match["restart"]["text"], in_match["restart"]["enabled"]), ("После матча", False))
        self.assertIsNone(installed.panel_view(view_state())["restart"])

    def test_steppers_stop_at_the_limits_and_update_check_waits(self):
        view = installed.panel_view(view_state(form={"capture": True, "winprob": False, "font": 40, "alpha": 0.2},
                                               checking=True, notes={"update": "проверяем обновления…"}))
        rows = {row["key"]: row for row in view["rows"]}
        self.assertEqual((rows["capture"]["on"], rows["winprob"]["on"]), (True, False))
        self.assertEqual((rows["font"]["value"], rows["font"]["up"], rows["font"]["down"]), ("40", False, True))
        self.assertEqual((rows["alpha"]["value"], rows["alpha"]["up"], rows["alpha"]["down"]), ("20 %", True, False))
        self.assertFalse(view["check"]["enabled"])
        self.assertEqual(view["version"], "Версия 1.2.3 · проверяем обновления…")


class DotaConfiguredTest(unittest.TestCase):
    def test_only_our_file_with_this_port_and_token_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(installed.dota_configured(3011, "token", dirs=[]))
            self.assertFalse(installed.dota_configured(3011, "token", dirs=[tmp]))
            installed.gsi_setup.install([tmp], 3011, "token")
            self.assertTrue(installed.dota_configured(3011, "token", dirs=[tmp]))
            self.assertFalse(installed.dota_configured(3012, "token", dirs=[tmp]))
            self.assertFalse(installed.dota_configured(3011, "other", dirs=[tmp]))


class PanelWindowTest(unittest.TestCase):
    """Настоящее окно Tk: всё внутри окна, нажатия попадают в свои действия, настройки пишутся сразу."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root_dir = Path(tmp.name)
        (self.root_dir / "client.json").write_text(json.dumps({
            "server": "https://example.com", "manifest": "https://example.com/manifest.json",
            "release_keys": {"test": "01" * 32}}), encoding="utf-8")
        self.client = installed.Installed(self.root_dir)
        self.idle = True
        try:
            import tkinter as tk
            self.tk_root = tk.Tk()
        except Exception as exc:  # noqa: BLE001 — нет дисплея или Tk
            self.skipTest("нет Tk: %s" % exc)
        self.tk_root.withdraw()
        self.addCleanup(self.destroy)
        for target, name, value in ((installed, "dota_configured", lambda *a, **k: False),
                                    (installed, "read_dota_files", lambda *a, **k: FILES_BAD),
                                    (installed.Panel, "run_account", lambda panel, action: self.actions.append(action)),
                                    # своё имя события: не перехватить просьбу «покажи окно» у настоящего клиента
                                    (installed.launcher, "ShowSignal", lambda real=launcher.ShowSignal: real(self.signal_name))):
            patcher = unittest.mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.actions = []
        self.signal_name = "Local\\DotaImproveShowWindowPanelTest%d" % id(self)
        self.panel = installed.Panel(self.tk_root, self.client, lambda: self.idle)
        self.panel.notes = {}
        self.panel.steam = True  # не зависеть от Steam на машине тестов
        self.panel.refresh()

    def destroy(self):
        try:
            self.tk_root.destroy()
        except Exception:  # noqa: BLE001 — окно уже закрыто перезапуском
            pass

    def press(self, action):
        box = next(hit for hit in self.panel.hits if hit[4] == action)
        self.panel.click((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)

    def test_everything_is_inside_the_window_in_every_state(self):
        states = [dict(profile=None, gsi_text=installed.WAITING, dota_ok=False),
                  dict(profile=LINKED, gsi_text="Dota подключена · в матче", dota_ok=True),
                  dict(profile={"account_id": "42", "name": "Очень Длинное Имя Игрока Из Steam 2026"}, dota_ok=None,
                       gsi_text="Ожидаем первый сигнал. Dota передаёт данные при входе в матч.",
                       notes={"steam": "Код ABCD-1234. Сверь его в браузере и подтверди привязку.",
                              "dota": "Не удалось настроить связь. Файл уже есть и не наш; не перезаписываю",
                              "update": "версия 9.9.9 готова, установится между матчами"}),
                  dict(profile=LINKED, gsi_text="Dota подключена", dota_ok=False, files=FILES_BAD, report_log=True,
                       notes={"report": r"Журнал сохранён в C:\Users\игрок\AppData\Local\DotaImprove\profile"
                                        r"\reports\dotaimprove-0.1.13-20261209-120000.txt — перетащи файл в форму."
                                        " Он же в буфере обмена."}),
                  dict(profile=LINKED, gsi_text=installed.WAITING, dota_ok=True,
                       files={"flag": None, "mode": None, "legacy": []}),
                  # самые длинные заметки шага Dota — подсказки «Dota не найдена»
                  dict(profile=None, gsi_text=installed.WAITING, dota_ok=None,
                       notes={"dota": installed.i18n.t("win.note.no_dota")}),
                  dict(profile=None, gsi_text=installed.WAITING, dota_ok=None,
                       notes={"dota": installed.i18n.t("win.note.no_steam")})]
        c = self.panel.canvas
        for n, attrs in enumerate(states):
            with self.subTest(state=n):
                self.panel.notes = {}
                for key, value in attrs.items():
                    setattr(self.panel, key, value)
                self.panel.form["font"] = 13 + n  # настройки изменены: появляется строка перезапуска
                self.panel.refresh()
                # на маленьком экране (машина CI) окно ниже содержимого и прокручивается: граница — вся прокрутка
                width, height = int(c.cget("width")), max(int(c.cget("height")), self.panel.content_h)
                texts = []
                for item in c.find_all():
                    x0, y0, x1, y1 = c.bbox(item)
                    self.assertTrue(0 <= x0 and x1 <= width and 0 <= y0 and y1 <= height, c.type(item))
                    if c.type(item) == "text":
                        texts.append(((x0, y0, x1, y1), c.itemcget(item, "text")))
                for i, (a, ta) in enumerate(texts):
                    for b, tb in texts[i + 1:]:
                        overlap = min(a[2], b[2]) - max(a[0], b[0]) > 2 and min(a[3], b[3]) - max(a[1], b[1]) > 2
                        self.assertFalse(overlap, "«%s» и «%s»" % (ta, tb))
                for x0, y0, x1, y1, action in self.panel.hits:
                    self.assertEqual(self.panel.hit((x0 + x1) / 2, (y0 + y1) / 2), action)

    def test_window_without_steam_says_so_at_once(self):
        """Окно открыто на ПК без Steam: «Steam не найден» видно сразу, «Настроить Dota» не нажимали."""
        with unittest.mock.patch.object(installed, "steam_found", lambda *a, **k: False):
            self.panel.steam = installed.steam_found()
        self.panel.dota_ok = None
        self.panel.refresh()
        c = self.panel.canvas
        texts = [c.itemcget(i, "text") for i in c.find_all() if c.type(i) == "text"]
        self.assertTrue(any("Steam не найден на этом ПК" in t for t in texts), texts)

    def test_clicks_reach_actions_and_settings_are_saved_at_once(self):
        self.press("link")
        self.assertEqual(self.actions, ["profile", "link"])
        self.press("toggle:capture")
        self.press("font+")
        self.press("alpha-")
        saved = installed.Installed(self.root_dir).settings
        self.assertEqual((saved["capture"], saved["font"], saved["alpha"]), (True, 14, 0.82))
        self.assertEqual(self.panel.drawn["overlay_note"], installed.RESTART_NOTE)
        self.press("toggle:capture")
        self.press("font-")
        self.press("alpha+")
        self.assertIsNone(self.panel.drawn["restart"])  # вернули как было: перезапуск не нужен
        self.assertEqual(self.panel.drawn["overlay_note"], "")

    def press_setup_without_dota(self, roots):
        with unittest.mock.patch.object(installed.gsi_setup, "steam_roots", lambda: roots):
            self.press("setup")
        self.panel.refresh()
        return self.panel.drawn["steps"][1]["text"]

    def test_setup_without_steam_tells_to_install_steam(self):
        """Чистая Windows без Steam: нажатие не молчит, а говорит, что ставить; путь в реестре без папки — тоже «нет Steam»."""
        for roots in ([], [str(self.root_dir / "removed-steam")]):
            text = self.press_setup_without_dota(roots)
            self.assertIn("Steam не найден", text)
            self.assertIn("Настроить Dota", text)
            self.assertIsNone(self.panel.dota_ok)

    def test_setup_with_steam_but_no_dota_explains_libraries(self):
        steam = self.root_dir / "Steam"
        (steam / "steamapps").mkdir(parents=True)
        text = self.press_setup_without_dota([str(steam)])
        self.assertIn("ни в одной библиотеке Steam", text)
        self.assertIn("Хранилище", text)
        self.assertNotIn("Steam не найден", text)

    def test_restart_button_restarts_only_when_idle(self):
        self.press("font+")
        self.idle = False
        self.panel.refresh()
        self.assertNotIn("restart", [hit[4] for hit in self.panel.hits])
        self.idle = True
        self.panel.refresh()
        self.press("restart")
        self.assertEqual(self.client.exit_code, launcher.RESTART)

    def test_window_hidden_by_close_comes_back_on_second_launch(self):
        """Крестик во время проверки обновлений прячет окно (withdraw); второй клик по ярлыку — событие лаунчера —
        возвращает его, и закрытие отменяется: игрок передумал."""
        self.client.checking = True
        self.panel.close()
        self.tk_root.update()
        self.assertEqual(self.panel.window.state(), "withdrawn")
        self.assertTrue(self.panel.close_requested)
        self.assertTrue(launcher.ask_to_show(self.signal_name))
        with unittest.mock.patch.object(self.panel.window, "focus_force"):  # фокус у игрока не отнимаем
            self.panel.tick()
        self.tk_root.update()
        self.assertEqual(self.panel.window.state(), "normal")
        self.assertFalse(self.panel.close_requested)
        self.client.checking = False
        self.panel.tick()  # проверка закончилась — окно не закрывается само
        self.assertEqual(self.panel.window.state(), "normal")
