"""Воспроизводимая сборка zip клиента: python tools/build_client.py [--out путь] [--beta-payload [--catalog папка]].

Полный пакет обновления (--beta-payload) несёт каталог героев: catalog/index.json и catalog/heroes/<id>.json.
Папка каталога — та, где лежит index.json, или корень с current.json (как data/_catalog сервера и dist/catalog
после tools/fetch_catalog.py). Без --catalog берётся dist/catalog; каталога нет — сборка падает: ZIP без каталога
не выпускаем (design/builds-contract.md, раздел 6)."""
import argparse
import hashlib
import json
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tracker"))
from client_files import FILES, OPTIONAL  # noqa: E402

STAMP = (1980, 1, 1, 0, 0, 0)
DEFAULT_CATALOG = os.path.join(ROOT, "dist", "catalog")
HERO_FILE = re.compile(r"[0-9]{1,4}\.json")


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


def catalog_folder(path):
    """Папка версии каталога: сама path (есть index.json) или path/<current.json version>; нет — ValueError."""
    if os.path.isfile(os.path.join(path, "index.json")):
        return path
    try:
        with open(os.path.join(path, "current.json"), encoding="utf-8") as f:
            version = json.load(f)["version"]
    except (OSError, ValueError, KeyError, TypeError):
        version = None
    if isinstance(version, str) and re.fullmatch(r"v[0-9]+", version)             and os.path.isfile(os.path.join(path, version, "index.json")):
        return os.path.join(path, version)
    raise ValueError("Нет каталога героев в %s: скачай его (python tools/fetch_catalog.py <сервер>) "
                     "или укажи --catalog <папка с index.json>" % path)


def catalog_files(path):
    """{имя в ZIP: байты} каталога: index.json и пакеты всех героев индекса; чего-то не хватает — ValueError."""
    folder = catalog_folder(path)
    with open(os.path.join(folder, "index.json"), "rb") as f:
        raw = f.read()
    index = json.loads(raw)
    heroes = index.get("heroes") if isinstance(index, dict) else None
    if not isinstance(heroes, dict) or not heroes:
        raise ValueError("В %s/index.json нет героев" % folder)
    files = {"catalog/index.json": raw}
    for hid in sorted(heroes, key=int):
        name = "%d.json" % int(hid)
        if not HERO_FILE.fullmatch(name):
            raise ValueError("Странный id героя в каталоге: %r" % hid)
        with open(os.path.join(folder, "heroes", name), "rb") as f:
            data = f.read()
        if json.loads(data).get("hero_id") != int(hid):
            raise ValueError("Пакет %s не о герое %s" % (name, hid))
        files["catalog/heroes/" + name] = data
    return files


def build(root, out_path, version=None, *, beta_payload=False, catalog=None):
    """Пишет zip клиента в out_path, возвращает его sha256 (hex). beta_payload — со стартовыми данными и каталогом."""
    names = sorted(n for n in FILES if n not in OPTIONAL or os.path.exists(os.path.join(root, "tracker", n)))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    files = seed_files(root) if beta_payload else {}
    if beta_payload:
        files.update(catalog_files(catalog or DEFAULT_CATALOG))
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
    ap.add_argument("--catalog", help="папка каталога героев (index.json или current.json); по умолчанию dist/catalog")
    args = ap.parse_args()
    out = args.out
    out = out or os.path.join(ROOT, "dist", f"dota-tracker-client-{version(ROOT)}.zip")
    try:
        digest = build(ROOT, out, beta_payload=args.beta_payload, catalog=args.catalog)
    except ValueError as exc:
        sys.exit(str(exc))
    print(f"{digest}  {os.path.basename(out)} {os.path.getsize(out)}")


if __name__ == "__main__":
    main()
