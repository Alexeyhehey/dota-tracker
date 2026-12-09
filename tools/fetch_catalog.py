"""Скачать текущую версию каталога героев с сервера для сборки клиента (design/builds-contract.md, раздел 6).

    python tools/fetch_catalog.py https://<сервер> [папка]      папка по умолчанию — dist/catalog

Сервер: GET /api/catalog говорит версию, GET /catalog/<версия>/index.json и /catalog/<версия>/heroes/<id>.json —
неизменяемые файлы. Пишет <папка>/<версия>/index.json, <папка>/<версия>/heroes/<id>.json и <папка>/current.json;
tools/build_client.py --beta-payload берёт оттуда каталог в ZIP. Версия скачивается целиком во временную папку
и подменяет прежнюю одним переименованием: оборванная загрузка не оставляет половину каталога."""
import argparse
import json
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT = os.path.join(ROOT, "dist", "catalog")
TIMEOUT = 30
MAX_FILE = 2 * 1024 * 1024
VERSION_RE = re.compile(r"v[0-9]{1,6}")


def get_json(url, opener=urllib.request.urlopen):
    req = urllib.request.Request(url, headers={"User-Agent": "dota-tracker-build"})
    with opener(req, timeout=TIMEOUT) as reply:
        raw = reply.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ValueError("слишком большой ответ: %s" % url)
    return raw, json.loads(raw)


def fetch(server, folder=DEFAULT, get=get_json, log=print):
    """Скачивает текущую версию; возвращает (версия, число героев)."""
    base = server.rstrip("/")
    url = urllib.parse.urlsplit(base)
    if not (url.scheme == "https" or (url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost"))):
        raise ValueError("адрес сервера должен быть https")
    _, info = get(base + "/api/catalog")
    version = info.get("version") if isinstance(info, dict) else None
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ValueError("сервер не назвал версию каталога: %r" % (version,))
    raw, index = get("%s/catalog/%s/index.json" % (base, version))
    heroes = index.get("heroes") if isinstance(index, dict) else None
    if not isinstance(heroes, dict) or not heroes or index.get("version") != version:
        raise ValueError("index.json версии %s без героев или другой версии" % version)
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, version + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.join(tmp, "heroes"))
    with open(os.path.join(tmp, "index.json"), "wb") as f:
        f.write(raw)
    for hid in sorted(heroes, key=lambda h: int(h)):
        hero = int(hid)
        raw, pack = get("%s/catalog/%s/heroes/%d.json" % (base, version, hero))
        if not isinstance(pack, dict) or pack.get("hero_id") != hero:
            raise ValueError("пакет героя %d не о нём" % hero)
        with open(os.path.join(tmp, "heroes", "%d.json" % hero), "wb") as f:
            f.write(raw)
    target = os.path.join(folder, version)
    shutil.rmtree(target, ignore_errors=True)
    os.replace(tmp, target)
    with open(os.path.join(folder, "current.json"), "w", encoding="utf-8") as f:
        json.dump({"version": version, "server": base}, f)
    log("каталог %s: %d героев -> %s" % (version, len(heroes), target))
    return version, len(heroes)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("server")
    ap.add_argument("folder", nargs="?", default=DEFAULT)
    args = ap.parse_args(argv)
    try:
        fetch(args.server, args.folder)
    except (OSError, ValueError) as exc:
        sys.exit("каталог не скачан: %s" % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
