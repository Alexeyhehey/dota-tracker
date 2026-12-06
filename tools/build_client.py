"""Воспроизводимая сборка zip клиента: python tools/build_client.py [--out путь]."""
import argparse
import hashlib
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tracker"))
from client_files import FILES, OPTIONAL  # noqa: E402

STAMP = (1980, 1, 1, 0, 0, 0)


def version(root):
    ns = {}
    with open(os.path.join(root, "tracker", "version.py"), encoding="utf-8") as f:
        exec(f.read(), ns)
    return ns["VERSION"]


def build(root, out_path, version=None):
    """Пишет zip клиента в out_path, возвращает его sha256 (hex)."""
    names = sorted(n for n in FILES if n not in OPTIONAL or os.path.exists(os.path.join(root, "tracker", n)))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n in names:
            with open(os.path.join(root, "tracker", n), "rb") as f:
                info = zipfile.ZipInfo("tracker/" + n, STAMP)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                info.create_system = 3
                z.writestr(info, f.read(), zipfile.ZIP_DEFLATED, 9)
    with open(out_path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    out = ap.parse_args().out
    out = out or os.path.join(ROOT, "dist", f"dota-tracker-client-{version(ROOT)}.zip")
    digest = build(ROOT, out)
    print(f"{digest}  {os.path.basename(out)} {os.path.getsize(out)}")


if __name__ == "__main__":
    main()
