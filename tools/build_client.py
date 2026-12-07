"""Воспроизводимая сборка zip клиента: python tools/build_client.py [--out путь]."""
import argparse
import hashlib
import json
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


def seed_files(root):
    def read(name):
        with open(os.path.join(root, name), "rb") as stream:
            return json.load(stream)

    def encode(obj):
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    cfg = read("config.json")
    cfg["players"] = []
    cfg["overlay"]["capture"] = False
    draft = read("docs/data/draft.json")
    draft["me"] = {}
    draft.pop("deltas", None)
    files = {"config.json": encode(cfg), "docs/data/draft.json": encode(draft)}
    for name in ("const", "bench", "winprob"):
        path = f"docs/data/{name}.json"
        with open(os.path.join(root, path), "rb") as stream:
            files[path] = stream.read()
    return files


def build(root, out_path, version=None, *, beta_payload=False):
    """Пишет zip клиента в out_path, возвращает его sha256 (hex)."""
    names = sorted(n for n in FILES if n not in OPTIONAL or os.path.exists(os.path.join(root, "tracker", n)))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    files = seed_files(root) if beta_payload else {}
    for n in names:
        with open(os.path.join(root, "tracker", n), "rb") as f:
            files["tracker/" + n] = f.read()
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name, STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            z.writestr(info, data, zipfile.ZIP_DEFLATED, 9)
    with open(out_path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--beta-payload", action="store_true", help="добавить стартовые данные для обновления клиента")
    args = ap.parse_args()
    out = args.out
    out = out or os.path.join(ROOT, "dist", f"dota-tracker-client-{version(ROOT)}.zip")
    digest = build(ROOT, out, beta_payload=args.beta_payload)
    print(f"{digest}  {os.path.basename(out)} {os.path.getsize(out)}")


if __name__ == "__main__":
    main()
