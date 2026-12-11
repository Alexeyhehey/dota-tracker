"""Конфигурация сборки беты: tools/beta.json годится клиенту, сборка и подпись берут адреса из неё."""
import functools
import hashlib
import http.server
import importlib.util
import json
import os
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


def _cyrillic_ansi():
    """cmd и tar.exe установщика видят пути в кодовой странице ANSI: на английской Windows (CI) русская папка
    превращается в вопросы. У игроков из СНГ кодовая страница русская, поэтому проверяем там, где она такая."""
    if sys.platform != "win32":
        return False
    import ctypes
    return ctypes.windll.kernel32.GetACP() == 1251


_CYRILLIC_ANSI = _cyrillic_ansi()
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
        self.assertEqual(sorted(self.config), ["manifest", "new_per_day", "open", "opendota_day", "payload_url",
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


class SetupScriptTest(unittest.TestCase):
    """Установщик одним файлом: ставит проверенный ZIP в папку пользователя и делает ярлык."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.archive = self.tmp / "served" / "app.zip"
        self.archive.parent.mkdir()
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("launcher.pyw", "pass\n")
            archive.writestr("runtime/pythonw.exe", "exe")
            archive.writestr("versions/1.2.3/tracker/version.py", 'VERSION = "1.2.3"\n')

    def test_script_pins_address_and_hash_of_the_archive(self):
        text = build_beta.setup_script(self.archive, "https://example.com/dl/app-1.2.3.zip", "1.2.3")
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest().upper()
        self.assertIn("$url = 'https://example.com/dl/app-1.2.3.zip'", text)
        self.assertIn("$sha = '%s'" % digest, text)
        self.assertNotIn("@", text.split("#PS#")[-1].replace("@(", ""))  # все метки подставлены
        self.assertNotIn("\n", text.replace("\r\n", ""))
        text.split("#PS#")[0].encode("ascii")  # часть для cmd читается в любой кодовой странице
        with self.assertRaises(ValueError):
            build_beta.setup_script(self.archive, "https://example.com/a'b.zip", "1.2.3")

    def run_setup(self, url, target, **extra):
        script = self.tmp / "DotaImprove-Setup.cmd"
        script.write_bytes(build_beta.setup_script(self.archive, url, "1.2.3").encode("utf-8"))
        env = dict(os.environ, DOTAIMPROVE_TEST=str(target))
        env.update({name.upper(): value for name, value in extra.items()})  # os.environ в Windows хранит имена заглавными
        done = subprocess.run(["cmd", "/c", str(script)], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=120)
        if done.returncode:  # без вывода установщика падение теста на чужой машине не разобрать
            print("установщик, код %d:" % done.returncode, (done.stdout + done.stderr)[-1500:].decode("utf-8", "replace"),
                  file=sys.stderr)
        return done.returncode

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

    @unittest.skipUnless(sys.platform == "win32", "установщик только для Windows")
    @unittest.skipUnless(_CYRILLIC_ANSI, "папки теста названы по-русски, а кодовая страница системы их не вмещает (CI)")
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
    @unittest.skipUnless(_CYRILLIC_ANSI, "папки теста названы по-русски, а кодовая страница системы их не вмещает (CI)")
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
    @unittest.skipUnless(_CYRILLIC_ANSI, "папки теста названы по-русски, а кодовая страница системы их не вмещает (CI)")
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
        path = self.tmp / "old-setup.cmd"
        path.write_bytes(script.encode("utf-8"))
        code = subprocess.run(["cmd", "/c", str(path)], env=dict(os.environ, DOTAIMPROVE_TEST=str(other)),
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=120).returncode
        self.assertEqual(code, 1)
        self.assertEqual(os.listdir(other), [])


if __name__ == "__main__":
    unittest.main()
