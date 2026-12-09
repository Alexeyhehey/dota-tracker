"""Сборка переносимого Windows ZIP из установленного CPython x64 и payload клиента."""
import argparse
import hashlib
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

CONFIG = ROOT / "tools" / "beta.json"  # публичный адрес беты и канал обновлений
SETUP = ROOT / "tools" / "setup.cmd"  # заготовка установщика одним файлом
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
    setup.write_bytes(setup_script(versioned, url, version).encode("utf-8"))
    print(out, versioned, setup, sep="\n")


if __name__ == "__main__":
    main()
