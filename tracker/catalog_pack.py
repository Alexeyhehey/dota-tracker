"""Каталог героев: чтение пакета и перевод в настройки героя и эталон. Только файлы, без сети."""
import json
import os

ROLE_KEYS = ("lane_role", "n", "lh", "gpm", "deaths", "timing", "share")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_current(root):
    """(папка текущей версии, её index.json); нет current.json — FileNotFoundError."""
    version = _read(os.path.join(root, "current.json"))["version"]
    folder = os.path.join(root, version)
    return folder, _read(os.path.join(folder, "index.json"))


def load_hero(version_dir, hid):
    """Пакет героя или None, если его нет в версии."""
    try:
        return _read(os.path.join(version_dir, "heroes", "%s.json" % int(hid)))
    except FileNotFoundError:
        return None


def _bench(role):
    return {k: role[k] for k in ROLE_KEYS if k in role}


def hero_config(pack, lane_role=None):
    """(hcfg, bench_h): настройки героя для правил и эталон для роли; bench_h None, если ролей нет."""
    roles = pack.get("roles") or {}
    auth = pack.get("authored")
    if auth:
        role = roles.get(str(auth.get("lane_role"))) or roles.get(str(pack.get("main_role")))
        hcfg = {k: auth.get(k) for k in ("name", "lane_role", "core", "boots")}
        hcfg["key_items"] = list(auth.get("key_items") or [])
        hcfg["stages"] = auth.get("stages") or []
        return hcfg, _bench(role) if role else None
    role = roles.get(str(lane_role)) or roles.get(str(pack.get("main_role")))
    if not role:
        return {"name": pack.get("name"), "lane_role": lane_role, "core": None, "boots": None,
                "key_items": [], "stages": []}, None
    hcfg = {"name": pack.get("name"), "lane_role": role["lane_role"], "core": role.get("core"),
            "boots": role.get("boots"), "key_items": list(role.get("key_items") or []), "stages": []}
    return hcfg, _bench(role)
