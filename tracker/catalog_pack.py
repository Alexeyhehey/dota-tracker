"""Каталог героев: чтение пакета и перевод в настройки героя и эталон. Только файлы, без сети."""
import json
import os

ROLE_KEYS = ("lane_role", "n", "lh", "gpm", "deaths", "timing", "share", "patches", "builds")
BOOTS = ("boots", "power_treads", "phase_boots", "arcane_boots", "tranquil_boots", "travel_boots", "travel_boots_2",
         "guardian_greaves")
CAND_COST = 2000       # предмет-кандидат в ядро: стоимость от 2000, не сапоги
CAND_SHARE = 0.08      # вариант сборки: не меньше 8 % игр роли
CAND_MIN = 30          # и не меньше 30 игр
MAX_BUILDS = 4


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


def _candidate(k, I):
    """Предмет, который может быть ядром: стоимость от 2000, не сапоги (правило builds-contract.md, раздел 1)."""
    return ((I.get(k) or {}).get("cost") or 0) >= CAND_COST and k not in BOOTS


def candidate_pool(n, share, I):
    """Предметы-кандидаты в ядро для героя на роли: покупали не меньше 8 % игр роли и не меньше 30 игр
    (иначе вариантом они стать не могут), без компонентов других кандидатов (Yasha при Manta).
    n — игр роли, share — {предмет: доля игр роли, где его купили}."""
    pool = {k for k, v in (share or {}).items() if _candidate(k, I) and v >= CAND_SHARE and v * n >= CAND_MIN}
    parts = {c for k in pool for c in (I[k].get("components") or [])}
    return sorted(k for k in pool if k not in parts)


def match_core(buys, pool, I):
    """Ядро матча: первый купленный предмет пула, а если из пула ничего не куплено — первый из прочих кандидатов
    матча (ядро вне каталога). buys — {предмет: минута первой покупки}; None, если кандидатов нет."""
    def first(keys):
        got = [(buys[k], k) for k in keys if isinstance(buys.get(k), (int, float))]
        return min(got)[1] if got else None
    core = first(pool)
    if core:
        return core
    other = {k for k in buys if _candidate(k, I)}
    parts = {c for k in other for c in (I[k].get("components") or [])}
    return first(sorted(other - parts))


def variant_of(bench_h, core, I):
    """(вариант каталога с этим ядром или None). Без builds (каталог v1, прежние эталоны) вариант строится из
    роли: ядро должно быть в пуле, тайминг — медиана роли."""
    if not bench_h or not core:
        return None
    if bench_h.get("builds") is not None:
        return next((b for b in bench_h["builds"] if b.get("core") == core), None)
    if core in candidate_pool(bench_h.get("n") or 0, bench_h.get("share"), I) and core in (bench_h.get("timing") or {}):
        return {"core": core, "timing": {core: bench_h["timing"][core]}}
    return None
