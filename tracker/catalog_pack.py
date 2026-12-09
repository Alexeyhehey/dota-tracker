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


def stages_for(pack, core=None):
    """Этапы авторского пакета для сборки с ядром core: свои — у authored.builds[core]; общие — когда ядро игрока совпадает с
    ядром героя (или не названо); для чужого ядра этапов нет ([]), общие написаны под другую сборку. None без авторской части."""
    auth = pack.get("authored")
    if not auth:
        return None
    own = (auth.get("builds") or {}).get(core) or {}
    if own.get("stages"):
        return own["stages"]
    return (auth.get("stages") or []) if core is None or core == auth.get("core") else []


def hero_config(pack, lane_role=None, build_core=None):
    """(hcfg, bench_h): настройки героя для правил и эталон для роли; bench_h None, если ролей нет.
    build_core — ядро выбранной игроком сборки: у авторского героя этапы берутся её, если они там описаны."""
    roles = pack.get("roles") or {}
    auth = pack.get("authored")
    if auth:
        role = roles.get(str(auth.get("lane_role"))) or roles.get(str(pack.get("main_role")))
        hcfg = {k: auth.get(k) for k in ("name", "lane_role", "core", "boots")}
        hcfg["key_items"] = list(auth.get("key_items") or [])
        hcfg["stages"] = stages_for(pack, build_core)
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
    (иначе вариантом они стать не могут). Компоненты других кандидатов остаются: Diffusal, купленный первым, —
    ядро, даже если потом из него соберут Disperser; правило компонента касается только key_items.
    n — игр роли, share — {предмет: доля игр роли, где его купили}."""
    return sorted(k for k, v in (share or {}).items() if _candidate(k, I) and v >= CAND_SHARE and v * n >= CAND_MIN)


def match_core(buys, pool, I):
    """Ядро матча: первый купленный предмет пула, а если из пула ничего не куплено — первый из прочих кандидатов
    матча (ядро вне каталога). buys — {предмет: минута первой покупки}; None, если кандидатов нет."""
    def first(keys):
        got = [(buys[k], k) for k in keys if isinstance(buys.get(k), (int, float))]
        return min(got)[1] if got else None
    return first(pool) or first(sorted(k for k in buys if _candidate(k, I)))


def variant_of(bench_h, core, I):
    """Вариант каталога с этим ядром или None. Нет в builds (или каталог v1 без builds) — вариант строится из роли:
    предмет купили ≥ 8 % игр роли и ≥ 30 игр (так профи его собирают, пусть он и компонент другого кандидата,
    как Diffusal при Disperser у Slark), тайминг — медиана роли."""
    if not bench_h or not core:
        return None
    found = next((b for b in bench_h.get("builds") or [] if b.get("core") == core), None)
    if found is not None:
        return found
    n, share = bench_h.get("n") or 0, (bench_h.get("share") or {}).get(core)
    if _candidate(core, I) and share and share >= CAND_SHARE and share * n >= CAND_MIN and core in (bench_h.get("timing") or {}):
        return {"core": core, "timing": {core: bench_h["timing"][core]}}
    return None
