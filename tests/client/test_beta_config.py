"""Конфигурация сборки беты: tools/beta.json годится клиенту, сборка и подпись берут адреса из неё."""
import functools
import hashlib
import http.server
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

from tracker import installed

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_beta, release_sign = load("build_beta"), load("release_sign")


class BetaConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.config = json.loads(build_beta.CONFIG.read_text(encoding="utf-8"))

    def test_checked_in_config_is_a_valid_https_client_config(self):
        (self.tmp / "client.json").write_text(json.dumps(build_beta.client_config(build_beta.CONFIG)),
                                              encoding="utf-8")
        server, manifest, keys = installed.read_config(self.tmp)
        self.assertTrue(server.startswith("https://") and manifest.startswith("https://"))
        self.assertEqual(server, self.config["server"])
        self.assertEqual(set(keys), set(self.config["release_keys"]))
        self.assertTrue(self.config["payload_url"].startswith("https://"))

    def test_command_line_overrides_config(self):
        got = build_beta.client_config(build_beta.CONFIG, "http://127.0.0.1:8080",
                                       "http://127.0.0.1:8081/manifest.json", ["test:" + "01" * 32])
        self.assertEqual(got, {"server": "http://127.0.0.1:8080", "manifest": "http://127.0.0.1:8081/manifest.json",
                               "release_keys": {"test": "01" * 32}})

    def test_config_holds_only_public_keys(self):
        text = build_beta.CONFIG.read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE", text)
        self.assertEqual(sorted(self.config), ["account_day_share", "manifest", "new_per_day", "open", "opendota_day", "payload_url",
                                             "release_keys", "seats", "server", "zip_url"])

    def test_payload_url_takes_version_from_package(self):
        payload = self.tmp / "p.zip"
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("tracker/version.py", 'VERSION = "1.2.3"\n')
        config = self.tmp / "beta.json"
        config.write_text(json.dumps({"payload_url": "https://example.com/dl/app-{version}.zip"}), encoding="utf-8")
        self.assertEqual(release_sign.payload_url(payload, config), "https://example.com/dl/app-1.2.3.zip")
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("tracker/version.py", "import os\n")
        with self.assertRaises(ValueError):
            release_sign.payload_url(payload, config)


KEY_FILES = ("launcher.pyw", "client.json", "runtime/pythonw.exe", "runtime/python.exe")


def remove_tree(path):
    """Удаляет папку проверки: антивирус секунду-другую держит только что собранный .exe открытым."""
    for _ in range(20):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.5)
    shutil.rmtree(path, ignore_errors=True)


class SetupScriptTest(unittest.TestCase):
    """Установщик одним файлом: ставит проверенный ZIP в папку пользователя и делает ярлык."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(remove_tree, self.tmp)
        self.archive = self.tmp / "served" / "app.zip"
        self.archive.parent.mkdir()
        with zipfile.ZipFile(self.archive, "w") as archive:
            for name in KEY_FILES:
                archive.writestr(name, "x")
            archive.writestr("versions/1.2.3/tracker/version.py", 'VERSION = "1.2.3"\n')
            archive.writestr("versions/1.2.3/tracker/overlay.py", "pass\n")

    def test_script_pins_address_and_hash_of_the_archive(self):
        text = build_beta.setup_script(self.archive, "https://example.com/dl/app-1.2.3.zip", "1.2.3")
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest().upper()
        self.assertIn("$url = 'https://example.com/dl/app-1.2.3.zip'", text)
        self.assertIn("$sha = '%s'" % digest, text)
        self.assertNotRegex(text, r"@[A-Z0-9_]+@")  # все метки подставлены
        self.assertNotIn("\n", text.replace("\r\n", ""))
        text.split("#PS#")[0].encode("ascii")  # часть для cmd читается в любой кодовой странице
        with self.assertRaises(ValueError):
            build_beta.setup_script(self.archive, "https://example.com/a'b.zip", "1.2.3")

    def run_setup(self, url, target, **extra):
        return self.run_setup_out(url, target, **extra)[0]

    def run_setup_out(self, url, target, cwd=None, **extra):
        """(код выхода, вывод). Сообщения — по-английски: в трубу Windows PowerShell пишет в кодовой странице OEM."""
        env = dict(os.environ, DOTAIMPROVE_TEST=str(target), DOTAIMPROVE_LANG="en")
        for name, value in extra.items():  # os.environ в Windows хранит имена заглавными; None — убрать переменную
            env.pop(name.upper(), None) if value is None else env.__setitem__(name.upper(), value)
        done = self.launch(build_beta.setup_script(self.archive, url, "1.2.3"), env, cwd=cwd)
        return done.returncode, done.stdout.decode("ascii", "replace")

    kind = "cmd"  # SetupExeTest гоняет те же проверки через DotaImprove-Setup.exe

    def launch(self, text, env, cwd=None, timeout=120, name="DotaImprove-Setup"):
        """Запускает установщик из текста setup_script так, как его запустит игрок: .cmd или собранный .exe."""
        path = self.tmp / (name + "." + self.kind)
        if self.kind == "exe":
            build_beta.setup_exe(text, path)
            argv = [str(path)]
        else:
            path.write_bytes(text.encode("utf-8"))
            argv = ["cmd", "/c", str(path)]
        return subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, cwd=cwd)

    def closed_url(self):
        """Адрес, где никто не слушает: так выглядит «нет связи» для установщика."""
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        return "http://127.0.0.1:%d/app.zip" % port

    def fake_install(self, target, version, state=None, missing=()):
        """Установленный клиент версии version с данными игрока в profile."""
        home = target / "DotaImprove"
        for name in KEY_FILES + ("versions/%s/tracker/overlay.py" % version,):
            if name not in missing:
                (home / name).parent.mkdir(parents=True, exist_ok=True)
                (home / name).write_text("old " + version, encoding="utf-8")
        (home / "state.json").write_text(json.dumps(state or {"current": version}), encoding="utf-8")
        (home / "profile" / "logs").mkdir(parents=True)
        (home / "profile" / "settings.json").write_text('{"lang": "en", "capture": true}', encoding="utf-8")
        (home / "profile" / "steam-0123456789abcdef.bin").write_bytes(bytes(range(256)))
        (home / "profile" / "logs" / "launcher.log").write_text("old log\n", encoding="utf-8")
        return home

    def assert_profile_kept(self, home):
        self.assertEqual((home / "profile" / "settings.json").read_text(encoding="utf-8"),
                         '{"lang": "en", "capture": true}')
        self.assertEqual((home / "profile" / "steam-0123456789abcdef.bin").read_bytes(), bytes(range(256)))
        self.assertEqual((home / "profile" / "logs" / "launcher.log").read_text(encoding="utf-8"), "old log\n")

    def serve(self):
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

        handler = functools.partial(Quiet, directory=str(self.archive.parent))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return "http://127.0.0.1:%d/app.zip" % server.server_address[1]

    def test_setup_calls_system_programs_by_full_path(self):
        # cmd ищет программу сначала в текущей папке — там, где игрок дважды щёлкнул установщик («Загрузки»).
        # Вызов по имени запустил бы лежащий там powershell.bat; поэтому каждая программа — с полным путём.
        text = (ROOT / "tools" / "setup.cmd").read_text(encoding="utf-8")
        batch, ps = text.split("\n#PS#\n", 1)
        builtin = {"@echo", "echo", "setlocal", "endlocal", "set", "exit", "pause", "rem", "goto"}
        for line in batch.splitlines():
            line = re.sub(r'^if (not )?"[^"]*"=="[^"]*" ', "", line.strip())  # if: проверяем команду после условия
            if not line or line.split()[0].lower() == "rem":
                continue
            word = line.split()[0].lower()
            if word not in builtin:
                self.assertRegex(line, r'^"%SystemRoot%\\System32\\[^"%]+\.exe" ', "вызов без полного пути: " + line)
        # PowerShell текущую папку не обыскивает, но запуски программ и в нём — только переменной с полным путём.
        for call in re.findall(r"(?m)(?:^|[;{(]\s*|\s)(?:&|Start-Process)\s+(\S+)", ps):
            self.assertTrue(call.startswith("$"), "программа без полного пути в PowerShell-части: " + call)
        self.assertIn("$tar = Join-Path $env:SystemRoot 'System32\\tar.exe'", ps)

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_planted_powershell_next_to_setup_does_not_run(self):
        # Подложенный в папку с установщиком powershell.bat (рабочая папка cmd) не должен перехватить запуск.
        marker = self.tmp / "planted.txt"
        (self.tmp / "powershell.bat").write_text('@echo planted>"%s"\r\n' % marker, encoding="ascii")
        target = self.tmp / "target"
        target.mkdir()
        # Claude Code и часть терминалов ставят NoDefaultCurrentDirectoryInExePath — у игрока его нет.
        self.assertEqual(self.run_setup(self.serve(), target, cwd=self.tmp, NoDefaultCurrentDirectoryInExePath=None), 0)
        self.assertFalse(marker.exists())
        self.assertTrue((target / "DotaImprove" / "launcher.pyw").is_file())

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_setup_survives_powershell_7_modules_in_the_environment(self):
        # Запуск из терминала PowerShell 7 (или Codex) оставляет в PSModulePath его модули;
        # Windows PowerShell находит там Get-FileHash, загрузить не может, и установка падает на проверке суммы.
        module = self.tmp / "ps7" / "Microsoft.PowerShell.Utility"
        module.mkdir(parents=True)
        (module / "Microsoft.PowerShell.Utility.psd1").write_text(
            '@{ModuleVersion = "7.0.0.0"; GUID = "1da87e53-152b-403e-98dc-74d7b4d63d59"; '
            'CompatiblePSEditions = @("Core"); PowerShellVersion = "3.0"; '
            'CmdletsToExport = @("Invoke-Expression", "Write-Host", "Invoke-WebRequest", "Get-FileHash"); '
            'NestedModules = @("Microsoft.PowerShell.Commands.Utility.dll")}', encoding="ascii")
        path = "%s;%s" % (module.parent, os.environ.get("PSModulePath", ""))
        target = self.tmp / "установка"
        target.mkdir()
        self.assertEqual(self.run_setup(self.serve(), target, PSModulePath=path), 0)
        self.assertTrue((target / "DotaImprove" / "launcher.pyw").is_file())

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_setup_waits_while_fresh_files_are_being_scanned(self):
        # Антивирус проверяет только что распакованные файлы и секунду-другую не даёт переименовать папку:
        # на настоящем ZIP так падала каждая четвёртая установка («Отказано в доступе … DotaImprove.new»).
        with zipfile.ZipFile(self.archive, "a") as archive:  # долгая распаковка: файл успеваем занять до переименования
            archive.writestr("runtime/big.bin", bytes(30 << 20), compress_type=zipfile.ZIP_DEFLATED)
        target = self.tmp / "занято"
        target.mkdir()
        held = []

        def hold():
            deadline = time.time() + 60
            while time.time() < deadline:
                try:
                    handle = open(target / "DotaImprove.new" / "launcher.pyw", "rb")
                except OSError:
                    time.sleep(0.002)
                    continue
                held.append(True)
                time.sleep(2)
                handle.close()
                return

        thread = threading.Thread(target=hold, daemon=True)
        thread.start()
        code = self.run_setup(self.serve(), target)
        thread.join(5)
        self.assertTrue(held)
        self.assertEqual(code, 0)
        self.assertTrue((target / "DotaImprove" / "launcher.pyw").is_file())
        self.assertFalse((target / "DotaImprove.new").exists())

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_setup_installs_makes_shortcut_and_refuses_a_changed_archive(self):
        url = self.serve()
        target = self.tmp / "папка пользователя"
        target.mkdir()
        self.assertEqual(self.run_setup(url, target), 0)
        self.assertTrue((target / "DotaImprove" / "launcher.pyw").is_file())
        self.assertTrue((target / "DotaImprove" / "runtime" / "pythonw.exe").is_file())
        self.assertTrue((target / "DotaImprove.lnk").is_file())
        self.assertFalse((target / "DotaImprove.new").exists())
        (target / "DotaImprove" / "profile").mkdir()  # повторный запуск не трогает установленное
        self.assertEqual(self.run_setup(url, target), 0)
        self.assertTrue((target / "DotaImprove" / "profile").is_dir())
        other = self.tmp / "вторая"
        other.mkdir()
        script = build_beta.setup_script(self.archive, url, "1.2.3")
        with zipfile.ZipFile(self.archive, "a") as archive:  # архив на сервере подменён после сборки установщика
            archive.writestr("extra.txt", "x")
        done = self.launch(script, dict(os.environ, DOTAIMPROVE_TEST=str(other), DOTAIMPROVE_LANG="en"),
                           name="old-setup")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(os.listdir(other), [])
        out = done.stdout.decode("ascii", "replace")
        self.assertIn("checksum does not match", out)
        self.assertIn("SHA-256 mismatch", out)

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_network_error_says_what_to_do(self):
        target = self.tmp / "сеть"
        target.mkdir()
        code, out = self.run_setup_out(self.closed_url(), target)
        self.assertEqual(code, 1)
        self.assertIn("No connection to GitHub", out)
        self.assertIn("run this file again", out)
        self.assertIn("https://github.com/Alexeyhehey/dota-tracker/issues/new", out)
        self.assertIn("Details: ", out)  # сырой текст ошибки остаётся строкой ниже
        self.assertNotIn("Could not install DotaImprove.\r\nSomething went wrong", out)
        self.assertFalse((target / "DotaImprove").exists())

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_low_disk_space_is_reported_before_download(self):
        target = self.tmp / "место"
        target.mkdir()
        code, out = self.run_setup_out(self.closed_url(), target, DOTAIMPROVE_TEST_NEED_MB="1e15")
        self.assertEqual(code, 1)
        self.assertIn("Not enough disk space", out)
        self.assertEqual(os.listdir(target), [])

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_messages_follow_windows_language(self):
        text = build_beta.SETUP.read_text(encoding="utf-8")
        self.assertIn("Get-UICulture", text)
        ru = text.split("ru = @{")[1].split("en = @{")[0]
        en = text.split("en = @{")[1].split("}[$lang]")[0]
        keys = lambda block: sorted(re.findall(r"^\s+(\w+) = '", block, re.M))
        self.assertEqual(keys(ru), keys(en))
        self.assertGreater(len(keys(ru)), 10)
        self.assertNotRegex(en, "[А-Яа-яЁё]")

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_older_install_is_replaced_and_player_data_kept(self):
        target = self.tmp / "старая"
        target.mkdir()
        home = self.fake_install(target, "1.2.2", {"current": "1.2.2", "previous": "1.2.1", "pending": None,
                                                   "bad": ["1.2.3", "1.2.0"], "max_seq": 7, "install_id": "abc"})
        (target / "DotaImprove.old-20200101-000000" / "versions").mkdir(parents=True)  # след прошлой переустановки
        code, out = self.run_setup_out(self.serve(), target)
        self.assertEqual(code, 0, out)
        self.assertIn("Version 1.2.2 is installed. Installing DotaImprove 1.2.3", out)
        self.assertTrue((home / "versions" / "1.2.3" / "tracker" / "overlay.py").is_file())
        self.assertFalse((home / "versions" / "1.2.2").exists())
        self.assertEqual((home / "launcher.pyw").read_text(encoding="utf-8"), "x")
        self.assert_profile_kept(home)
        raw = (home / "state.json").read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))  # лаунчер читает utf-8 без BOM
        state = json.loads(raw)
        self.assertEqual(state, {"current": "1.2.3", "previous": None, "pending": None, "bad": ["1.2.0"],
                                 "max_seq": 7, "install_id": "abc"})
        olds = [p.name for p in target.iterdir() if p.name.startswith("DotaImprove.old-")]
        self.assertEqual(len(olds), 1)  # хранится только последняя копия
        self.assertTrue((target / olds[0] / "versions" / "1.2.2").is_dir())
        self.assertFalse((target / "DotaImprove.new").exists())

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_running_app_is_not_replaced(self):
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        name = "Local\\DotaImproveSetupTest-%d" % os.getpid()
        handle = kernel.CreateMutexW(None, False, name)
        self.addCleanup(kernel.CloseHandle, ctypes.c_void_p(handle))
        target = self.tmp / "запущена"
        target.mkdir()
        home = self.fake_install(target, "1.2.2")
        code, out = self.run_setup_out(self.serve(), target, DOTAIMPROVE_TEST_MUTEX=name)
        self.assertEqual(code, 1)
        self.assertIn("DotaImprove is running. Close the app window", out)
        self.assertEqual((home / "launcher.pyw").read_text(encoding="utf-8"), "old 1.2.2")
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["DotaImprove"])

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_damaged_install_is_repaired(self):
        target = self.tmp / "битая"
        target.mkdir()
        home = self.fake_install(target, "1.2.3", missing=("runtime/python.exe",))
        code, out = self.run_setup_out(self.serve(), target)
        self.assertEqual(code, 0, out)
        self.assertIn("damaged (runtime\\python.exe is missing)", out)
        self.assertTrue((home / "runtime" / "python.exe").is_file())
        self.assert_profile_kept(home)
        self.assertEqual(json.loads((home / "state.json").read_text(encoding="utf-8"))["current"], "1.2.3")

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_newer_or_same_healthy_install_is_not_touched(self):
        for version in ("1.2.4", "1.2.3"):
            target = self.tmp / ("целая-" + version)
            target.mkdir()
            home = self.fake_install(target, version)
            code, out = self.run_setup_out(self.closed_url(), target)  # без сети: значит, ничего не качали
            self.assertEqual(code, 0, out)
            self.assertIn("DotaImprove %s is already installed" % version, out)
            self.assertEqual((home / "launcher.pyw").read_text(encoding="utf-8"), "old " + version)
            self.assertEqual(sorted(p.name for p in target.iterdir()), ["DotaImprove", "DotaImprove.lnk"])


    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_setup_interrupted_between_renames_keeps_player_data(self):
        # Обрыв после «DotaImprove -> .old-*», но до «.new -> DotaImprove»: папки DotaImprove нет.
        # Следующий запуск берёт profile и state.json из копии и не удаляет её, пока данные не перенесены.
        target = self.tmp / "оборвалась"
        target.mkdir()
        home = self.fake_install(target, "1.2.2", {"current": "1.2.2", "max_seq": 7, "install_id": "abc"})
        home.rename(target / "DotaImprove.old-20261210-120000")
        (target / "DotaImprove.old-20200101-000000" / "profile").mkdir(parents=True)  # ещё более старая, без лаунчера
        (target / "DotaImprove.old-20200101-000000" / "profile" / "settings.json").write_text("{}", encoding="utf-8")
        code, out = self.run_setup_out(self.serve(), target)
        self.assertEqual(code, 0, out)
        self.assertIn("damaged (DotaImprove is missing)", out)
        self.assert_profile_kept(home)
        state = json.loads((home / "state.json").read_text(encoding="utf-8"))
        self.assertEqual((state["current"], state["max_seq"], state["install_id"]), ("1.2.3", 7, "abc"))
        olds = sorted(p.name for p in target.iterdir() if p.name.startswith("DotaImprove.old-"))
        self.assertEqual(olds, [])  # данные перенесены — копии больше не нужны

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_setup_puts_old_folder_back_when_new_one_cannot_take_its_place(self):
        # Вторая попытка переименования не удалась: прежняя установка возвращается на место целой.
        # Вместо 30 с ожидания — сразу ошибка: на месте DotaImprove.new стоит файл, Rename-Item падает.
        target = self.tmp / "назад"
        target.mkdir()
        home = self.fake_install(target, "1.2.2", {"current": "1.2.2", "max_seq": 7, "install_id": "abc"})
        text = build_beta.setup_script(self.archive, self.serve(), "1.2.3")
        text = text.replace("try { Rename-Item $new 'DotaImprove'; break }",
                            "try { throw [IO.IOException]'test: new folder is locked' }")
        self.assertIn("test: new folder is locked", text)
        env = dict(os.environ, DOTAIMPROVE_TEST=str(target), DOTAIMPROVE_LANG="en")
        done = self.launch(text, env, timeout=180)
        out = done.stdout.decode("ascii", "replace")
        self.assertEqual(done.returncode, 1, out)
        self.assertIn("test: new folder is locked", out)
        self.assertEqual((home / "launcher.pyw").read_text(encoding="utf-8"), "old 1.2.2")
        self.assert_profile_kept(home)
        self.assertEqual(json.loads((home / "state.json").read_text(encoding="utf-8"))["install_id"], "abc")
        self.assertEqual([p.name for p in target.iterdir() if p.name.startswith("DotaImprove.old-")], [])

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_setup_handles_unknown_and_huge_installed_versions(self):
        # Лаунчер есть, а versions пуст: версию не узнать — ставим заново без «Version . is installed».
        target = self.tmp / "без-версий"
        target.mkdir()
        home = self.fake_install(target, "1.2.2", {"current": "bad"})
        shutil.rmtree(home / "versions" / "1.2.2")
        code, out = self.run_setup_out(self.serve(), target)
        self.assertEqual(code, 0, out)
        self.assertIn("Could not tell which version is installed. Installing DotaImprove 1.2.3", out)
        self.assertNotIn("Version . is", out)
        self.assert_profile_kept(home)
        # Номер больше int32 — это версия, а не ошибка установщика: битая установка чинится.
        target = self.tmp / "огромная"
        target.mkdir()
        home = self.fake_install(target, "1.4294967296", missing=("runtime/python.exe",))
        code, out = self.run_setup_out(self.serve(), target)
        self.assertEqual(code, 0, out)
        self.assertIn("damaged (runtime\\python.exe is missing)", out)
        self.assertTrue((home / "runtime" / "python.exe").is_file())

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    def test_version_key_rejects_too_long_part_as_a_whole(self):
        # return внутри «$parts = foreach» оставлял уже выведенные части: вместо $null выходил массив.
        text = (ROOT / "tools" / "setup.cmd").read_text(encoding="utf-8")
        start = text.index("function VersionKey")
        func = text[start:text.index("\n}\n", start) + 3]
        script = func + """
$r = VersionKey '1.123456789012345678901'
Write-Output ("null=" + ($null -eq $r))
Write-Output ("order=" + ((VersionKey '1.2') -lt (VersionKey '1.10')))
Write-Output ("huge=" + ((VersionKey '1.4294967296') -gt (VersionKey '1.99')))
"""
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=60).stdout.split()
        self.assertEqual(out, ["null=True", "order=True", "huge=True"])


@unittest.skipUnless(sys.platform == "win32" and build_beta.csc_path(), "нужен csc.exe из .NET Framework 4.x")
class SetupExeTest(SetupScriptTest):
    """DotaImprove-Setup.exe: те же проверки установки, что у .cmd, плюс вшитые данные и воспроизводимость."""

    kind = "exe"

    def build(self, url="https://example.com/dl/app-1.2.3.zip", version="1.2.3", name="setup.exe"):
        text = build_beta.setup_script(self.archive, url, version)
        return build_beta.setup_exe(text, self.tmp / name).read_bytes(), text

    def test_exe_pins_version_address_and_hash(self):
        data, text = self.build()
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest().upper()
        # Ресурс setup.ps1 — PowerShell-часть того же setup.cmd с подставленными метками, байт в байт.
        ps = text[text.rindex("#PS#") + 4:].lstrip("\r\n").encode("utf-8")
        self.assertIn(ps, data)
        for line in ("$url = 'https://example.com/dl/app-1.2.3.zip'", "$sha = '%s'" % digest, "$version = '1.2.3'"):
            self.assertIn(line.encode("ascii"), data)
        self.assertNotRegex(data, rb"@(ZIP_URL|SHA256|VERSION)@")
        self.assertIn("1.2.3".encode("utf-16-le"), data)  # версия видна в свойствах файла
        self.assertIn(b'level="asInvoker"', data)  # без запроса прав администратора, хотя имя со словом Setup
        self.assertLess(len(data), 100 << 10)

    def test_exe_build_is_reproducible(self):
        first, _ = self.build(name="a.exe")
        time.sleep(1.1)  # csc пишет в PE время сборки: секунда разницы попала бы в байты
        second, _ = self.build(name="b.exe")
        self.assertEqual(first, second)
        other, _ = self.build(url="https://example.com/dl/app-1.2.4.zip", version="1.2.4", name="c.exe")
        self.assertNotEqual(first, other)

    def test_exe_refuses_a_script_without_version(self):
        text = build_beta.setup_script(self.archive, "https://example.com/a.zip", "1.2.3")
        with self.assertRaises(ValueError):
            build_beta.setup_exe(text.replace("$version = '1.2.3'", "$version = '1.2.3\"'"), self.tmp / "x.exe")
        with self.assertRaises(ValueError):
            build_beta.setup_exe(text + "#" * build_beta.SCRIPT_LIMIT, self.tmp / "x.exe")


if __name__ == "__main__":
    unittest.main()
