"""Сборка переносимого Windows ZIP из установленного CPython x64 и payload клиента."""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import build_client

ROOT = Path(build_client.ROOT)
sys.path.insert(0, str(ROOT / "tracker"))
import installed  # noqa: E402

CONFIG = ROOT / "tools" / "beta.json"  # публичный адрес беты и канал обновлений
SETUP = ROOT / "tools" / "setup.cmd"  # заготовка установщика одним файлом
SETUP_EXE = ROOT / "tools" / "setup_exe.cs"  # загрузчик DotaImprove-Setup.exe: запускает PowerShell-часть setup.cmd
SETUP_MANIFEST = ROOT / "tools" / "setup_exe.manifest"  # asInvoker: без запроса прав администратора
SCRIPT_LIMIT = 32000  # скрипт идёт загрузчиком через переменную окружения, а она не длиннее 32767 знаков
START = '@echo off\r\nstart "" "%~dp0runtime\\pythonw.exe" "%~dp0launcher.pyw"\r\n'


def copy_runtime(source, target):
    source = Path(source)
    python_dlls = [p for p in source.glob("python*.dll") if p.stem[6:].isdigit() and len(p.stem) > 7]
    if len(python_dlls) != 1:
        raise ValueError("Выбери каталог полного Windows CPython с DLL, Lib и Tcl/Tk")
    target.mkdir()
    for path in (source / "python.exe", source / "pythonw.exe", source / "python3.dll",
                 *python_dlls, *source.glob("vcruntime*.dll"), source / "LICENSE.txt"):
        shutil.copy2(path, target)
    ignore = shutil.ignore_patterns("__pycache__", "site-packages", "ensurepip", "test", "tests")
    for directory in ("DLLs", "Lib", "tcl"):
        shutil.copytree(source / directory, target / directory, ignore=ignore)
    (target / (python_dlls[0].stem + "._pth")).write_text(".\nDLLs\nLib\n", encoding="ascii")


def build(out, runtime, config, catalog=None):
    out = Path(out).resolve()
    with tempfile.TemporaryDirectory(prefix="dota-beta-build-") as directory:
        root = Path(directory) / "client"
        root.mkdir()
        (root / "client.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
        installed.read_config(root)
        copy_runtime(runtime, root / "runtime")
        shutil.copy2(ROOT / "tracker" / "launcher.py", root / "launcher.pyw")
        (root / "DotaImprove.cmd").write_bytes(START.encode("ascii"))
        (root / "BETA.txt").write_text(
            "Распакуй весь ZIP в отдельную папку. Запусти DotaImprove.cmd.\n"
            "В окне войди через Steam. Нажми «Настроить Dota» и добавь параметр запуска -gamestateintegration.\n"
            "Стабильные обновления загружаются в фоне и применяются между матчами.\n",
            encoding="utf-8")
        payload = Path(directory) / "payload.zip"
        build_client.build(str(ROOT), payload, beta_payload=True, catalog=catalog)
        dest = root / "versions" / build_client.version(ROOT)
        with zipfile.ZipFile(payload) as archive:
            archive.extractall(dest)
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(root))
    return out


def setup_script(archive, url, version):
    """Текст установщика: адрес ZIP и его SHA-256 вшиты, чтобы ставилась именно проверенная сборка."""
    digest = hashlib.sha256(Path(archive).read_bytes()).hexdigest().upper()
    text = SETUP.read_text(encoding="utf-8")
    for mark, value in (("@ZIP_URL@", url), ("@SHA256@", digest), ("@VERSION@", version)):
        if "'" in value or mark not in text:
            raise ValueError("не удалось подставить %s в установщик" % mark)
        text = text.replace(mark, value)
    return "\r\n".join(text.splitlines()) + "\r\n"


def csc_path():
    """csc.exe из .NET Framework 4.x: есть в любой Windows 10/11, ставить ничего не нужно. Нет — None."""
    windows = Path(os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows")
    for framework in ("Framework64", "Framework"):
        path = windows / "Microsoft.NET" / framework / "v4.0.30319" / "csc.exe"
        if path.is_file():
            return path
    return None


def setup_exe(script, out):
    """DotaImprove-Setup.exe из текста setup_script: его PowerShell-часть (после #PS#) вшита ресурсом загрузчика.

    Логика установки одна на .cmd и .exe. Сборка воспроизводима: одинаковый скрипт — одинаковые байты .exe.
    """
    csc = csc_path()
    if csc is None:
        raise RuntimeError("нет csc.exe из .NET Framework 4.x: установщик .exe собирается только в Windows")
    ps = script[script.rindex("#PS#") + 4:].lstrip("\r\n")
    version = re.search(r"^\$version = '(\d+(?:\.\d+)*)'\r?$", ps, re.M)
    if not version or len(ps) > SCRIPT_LIMIT:
        raise ValueError("установщик .exe: нет версии в скрипте или скрипт длиннее %d знаков" % SCRIPT_LIMIT)
    # Антивирус может держать свежий .exe открытым: недоудалённая временная папка — не ошибка сборки.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        (tmp / "setup.ps1").write_bytes(ps.encode("utf-8"))
        (tmp / "info.cs").write_text(
            '[assembly: System.Reflection.AssemblyTitle("DotaImprove Setup")]\n'
            '[assembly: System.Reflection.AssemblyProduct("DotaImprove")]\n'
            '[assembly: System.Reflection.AssemblyInformationalVersion("%s")]\n' % version.group(1), encoding="ascii")
        exe = tmp / "DotaImprove-Setup.exe"
        done = subprocess.run(
            [str(csc), "/nologo", "/noconfig", "/reference:System.dll", "/target:exe",
             "/platform:anycpu", "/optimize+", "/debug-", "/codepage:65001", "/utf8output",
             "/win32manifest:" + str(SETUP_MANIFEST), "/resource:%s,setup.ps1" % (tmp / "setup.ps1"),
             "/out:" + str(exe), str(tmp / "info.cs"), str(SETUP_EXE)],
            capture_output=True, timeout=120)
        if done.returncode:
            raise RuntimeError("csc.exe: " + done.stdout.decode("utf-8", "replace"))
        data = deterministic(exe.read_bytes())
    Path(out).write_bytes(data)
    return Path(out)


def deterministic(data):
    """Убирает из сборки csc 4.x (у него нет /deterministic) время сборки и случайный MVID модуля."""
    data = bytearray(data)
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("не PE-файл")
    sections, optional_size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    optional = pe + 24
    magic = struct.unpack_from("<H", data, optional)[0]
    directories = optional + (96 if magic == 0x10B else 112)
    table = optional + optional_size

    def offset(rva):
        for n in range(sections):
            size, address, _, raw = struct.unpack_from("<IIII", data, table + 40 * n + 8)
            if address <= rva < address + size:
                return rva - address + raw
        raise ValueError("RVA %#x вне секций" % rva)

    struct.pack_into("<I", data, pe + 8, 0)  # TimeDateStamp
    clr = offset(struct.unpack_from("<I", data, directories + 14 * 8)[0])
    root = offset(struct.unpack_from("<I", data, clr + 8)[0])
    if struct.unpack_from("<I", data, root)[0] != 0x424A5342:
        raise ValueError("нет метаданных .NET")
    at = root + 16 + struct.unpack_from("<I", data, root + 12)[0]
    streams = struct.unpack_from("<H", data, at + 2)[0]
    at += 4
    for _ in range(streams):
        start, size = struct.unpack_from("<II", data, at)
        name = bytes(data[at + 8:data.index(b"\0", at + 8)])
        if name == b"#GUID":
            mvid = root + start
            data[mvid:mvid + 16] = bytes(16)
            data[mvid:mvid + 16] = hashlib.sha256(data).digest()[:16]
            return bytes(data)
        at += 8 + (len(name) + 4) // 4 * 4
    raise ValueError("нет потока #GUID")


def client_config(path, server=None, manifest=None, public_keys=None):
    """client.json для ZIP: адреса и ключи из файла конфигурации сборки, параметры командной строки важнее."""
    base = json.loads(Path(path).read_text(encoding="utf-8"))
    keys = dict(key.split(":", 1) for key in public_keys) if public_keys else base["release_keys"]
    return {"server": server or base["server"], "manifest": manifest or base["manifest"], "release_keys": keys}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=CONFIG, help="адрес сервера, манифест и ключи выпуска")
    ap.add_argument("--server", help="вместо адреса из --config")
    ap.add_argument("--manifest", help="вместо манифеста из --config")
    ap.add_argument("--public-key", action="append", metavar="ID:HEX", help="вместо ключей из --config")
    ap.add_argument("--runtime", type=Path, default=Path(sys.executable).parent)
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "Dota-Tracker-Beta-Windows.zip")
    ap.add_argument("--catalog", help="папка каталога героев; по умолчанию dist/catalog (tools/fetch_catalog.py)")
    args = ap.parse_args()
    out = build(args.out, args.runtime, client_config(args.config, args.server, args.manifest, args.public_key),
                args.catalog)
    # Установщик качает ZIP по адресу с номером версии: прежние установщики работают и после новых выпусков.
    version = build_client.version(ROOT)
    url = json.loads(args.config.read_text(encoding="utf-8"))["zip_url"].format(version=version)
    versioned = out.with_name(url.rsplit("/", 1)[1])
    shutil.copy2(out, versioned)
    setup = out.with_name("DotaImprove-Setup.cmd")
    script = setup_script(versioned, url, version)
    setup.write_bytes(script.encode("utf-8"))  # прежний установщик — пока владелец не решит его убрать
    exe = setup_exe(script, out.with_name("DotaImprove-Setup.exe"))
    print(out, versioned, setup, exe, sep="\n")


if __name__ == "__main__":
    main()
