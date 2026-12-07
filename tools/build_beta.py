"""Сборка переносимого Windows ZIP из установленного CPython x64 и payload клиента."""
import argparse
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import build_client

ROOT = Path(build_client.ROOT)
sys.path.insert(0, str(ROOT / "tracker"))
import installed  # noqa: E402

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


def build(out, runtime, config):
    out = Path(out).resolve()
    with tempfile.TemporaryDirectory(prefix="dota-beta-build-") as directory:
        root = Path(directory) / "client"
        root.mkdir()
        (root / "client.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
        installed.read_config(root)
        copy_runtime(runtime, root / "runtime")
        shutil.copy2(ROOT / "tracker" / "launcher.py", root / "launcher.pyw")
        (root / "Dota Tracker.cmd").write_bytes(START.encode("ascii"))
        (root / "BETA.txt").write_text(
            "Распакуй весь ZIP в отдельную папку. Запусти Dota Tracker.cmd.\n"
            "В окне войди через Steam. Нажми «Настроить Dota» и добавь параметр запуска -gamestateintegration.\n"
            "Стабильные обновления загружаются в фоне и применяются между матчами.\n",
            encoding="utf-8")
        payload = Path(directory) / "payload.zip"
        build_client.build(str(ROOT), payload, beta_payload=True)
        dest = root / "versions" / build_client.version(ROOT)
        with zipfile.ZipFile(payload) as archive:
            archive.extractall(dest)
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(root))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--server", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--public-key", action="append", required=True, metavar="ID:HEX")
    ap.add_argument("--runtime", type=Path, default=Path(sys.executable).parent)
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "Dota-Tracker-Beta-Windows.zip")
    args = ap.parse_args()
    config = {"server": args.server, "manifest": args.manifest,
              "release_keys": dict(key.split(":", 1) for key in args.public_key)}
    print(build(args.out, args.runtime, config))


if __name__ == "__main__":
    main()
