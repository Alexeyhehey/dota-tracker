"""Каталог героев в клиенте: пакеты героев из ZIP (catalog/index.json, catalog/heroes/<id>.json) плюс личное из
client/me (позиция, сборка) -> настройки героя для оверлея и эталон роли. Только файлы, без сети.

Форма пакета и личных данных — design/builds-contract.md (разделы 1 и 4). Оверлей и Coach читают героев как
раньше читали config.json["heroes"] и bench.json["heroes"]: через .get(str(hero_id)). HeroBook отдаёт два таких
вида (config_heroes, bench_heroes) и сам решает, откуда взять героя: пакет каталога, иначе прежние файлы."""
import json
import os
import re

ROLE_KEYS = ("lane_role", "n", "lh", "gpm", "deaths", "timing", "share")
ITEM_RE = re.compile(r"[a-z0-9_]{1,64}")
MAX_PACK = 512 * 1024  # пакет героя ~6 КБ; больше — битый файл


def _read(path, limit=None):
    with open(path, "rb") as f:
        raw = f.read(limit + 1) if limit else f.read()
    if limit and len(raw) > limit:
        raise ValueError("файл больше %d байт: %s" % (limit, path))
    return json.loads(raw.decode("utf-8"))


class Catalog:
    """Папка каталога: index.json и heroes/<id>.json. Пакеты читаются по требованию и запоминаются."""

    def __init__(self, folder):
        self.folder = folder
        self.index = _read(os.path.join(folder, "index.json"))
        if not isinstance(self.index, dict) or not isinstance(self.index.get("heroes"), dict):
            raise ValueError("catalog/index.json без heroes")
        self.version = self.index.get("version")
        self._packs = {}

    def __contains__(self, hid):
        return str(hid) in self.index["heroes"]

    def pack(self, hid):
        """Пакет героя или None (нет в каталоге, файл не читается)."""
        key = str(hid)
        if key not in self._packs:
            pack = None
            if key.isdigit() and key in self.index["heroes"]:
                try:
                    pack = _read(os.path.join(self.folder, "heroes", key + ".json"), MAX_PACK)
                except (OSError, ValueError):
                    pack = None
            self._packs[key] = pack if isinstance(pack, dict) else None
        return self._packs[key]


def load(folder):
    """Catalog из папки или None, если каталога там нет (git-клон: в catalog/ лежат только авторские части)."""
    if not folder or not os.path.isfile(os.path.join(folder, "index.json")):
        return None
    try:
        return Catalog(folder)
    except (OSError, ValueError):
        return None


def _bench(role):
    out = {k: role[k] for k in ROLE_KEYS if k in role}
    out["timing"] = dict(role.get("timing") or {})
    return out


def _role_key(roles, pos, auth, main_role):
    for candidate in (pos, auth.get("lane_role") if auth else None, main_role):
        if candidate is not None and str(candidate) in roles:
            return str(candidate)
    return next(iter(sorted(roles)), None)


def _variant(role, core):
    """Вариант сборки роли с этим ядром (contract 1: roles.<r>.builds) или None."""
    for build in (role or {}).get("builds") or []:
        if isinstance(build, dict) and build.get("core") == core:
            return build
    return None


def hero_setup(pack, pos=None, build=None):
    """(hcfg, bench_h) для героя: hcfg — как config.json heroes.<id> (name, lane_role, core, boots, key_items,
    stages), bench_h — как bench.json heroes.<id> (lh, gpm, timing…), None — у пакета нет ролей.

    Порядок: авторская часть пакета (этапы), если позиция игрока не задана или совпадает с её ролью; иначе блок роли
    без этапов. Сборка игрока (build.core) заменяет core: у авторской части — её вариантом authored.builds.<core>
    (этапы этого варианта), а без такого варианта этапы снимаются — они написаны под другое ядро. Ориентиры
    тайминга — варианта каталога roles.<r>.builds с этим ядром, минута цели — build.timing (contract 2)."""
    roles = pack.get("roles") if isinstance(pack.get("roles"), dict) else {}
    auth = pack.get("authored") if isinstance(pack.get("authored"), dict) else None
    want = (build or {}).get("core")
    want = want if isinstance(want, str) and ITEM_RE.fullmatch(want) else None
    rkey = _role_key(roles, pos, auth, pack.get("main_role"))
    role = roles.get(rkey) if rkey else None
    bench = _bench(role) if isinstance(role, dict) else None
    use_auth = auth is not None and (pos is None or pos == auth.get("lane_role"))
    if use_auth:
        hcfg = {k: auth.get(k) for k in ("name", "lane_role", "core", "boots")}
        hcfg["key_items"] = list(auth.get("key_items") or [])
        hcfg["stages"] = list(auth.get("stages") or [])
        if want and want != hcfg["core"]:
            variant = ((auth.get("builds") or {}) if isinstance(auth.get("builds"), dict) else {}).get(want)
            if isinstance(variant, dict):
                hcfg.update({k: variant[k] for k in ("boots", "key_items", "stages") if k in variant})
            else:
                hcfg["stages"] = []
                catalog_variant = _variant(role, want)
                if catalog_variant and catalog_variant.get("key_items"):
                    hcfg["key_items"] = list(catalog_variant["key_items"])
            hcfg["core"] = want
    elif isinstance(role, dict):
        hcfg = {"name": pack.get("name"), "lane_role": role.get("lane_role"), "core": role.get("core"),
                "boots": role.get("boots"), "key_items": list(role.get("key_items") or []), "stages": []}
        if want and want != hcfg["core"]:
            catalog_variant = _variant(role, want)
            if catalog_variant and catalog_variant.get("key_items"):
                hcfg["key_items"] = list(catalog_variant["key_items"])
            hcfg["core"] = want
    else:
        hcfg = {"name": pack.get("name"), "lane_role": pos, "core": want, "boots": None, "key_items": [],
                "stages": []}
    if bench is not None:
        catalog_variant = _variant(role, hcfg["core"])
        if catalog_variant and isinstance(catalog_variant.get("timing"), dict):
            bench["timing"].update(catalog_variant["timing"])
    timing = (build or {}).get("timing")
    if hcfg["core"] and type(timing) in (int, float) and 0 < timing < 120:
        bench = bench if bench is not None else {"timing": {}}
        bench["timing"][hcfg["core"]] = float(timing)
    return hcfg, bench


class _View:
    """Только чтение: .get(str(hero_id)) как у dict из config.json / bench.json."""

    def __init__(self, book, part):
        self.book, self.part = book, part

    def get(self, key, default=None):
        found = self.book.resolve(key)
        value = found[self.part] if found else None
        return default if value is None else value

    def __getitem__(self, key):
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value

    def __contains__(self, key):
        return self.get(key) is not None

    def __bool__(self):
        return True


class HeroBook:
    """Герои для оверлея: каталог (если есть) поверх прежних config.json/bench.json, с личным из client/me.
    resolve кэширует ответ до смены личных данных; вызывать под замком модели."""

    def __init__(self, catalog=None, config_heroes=None, bench_heroes=None, personal=None):
        self.catalog = catalog
        self.config_heroes = config_heroes if isinstance(config_heroes, dict) else {}
        self.bench_heroes = bench_heroes if isinstance(bench_heroes, dict) else {}
        self.personal = {}
        self._cache = {}
        self.set_personal(personal or {})
        self.config_view, self.bench_view = _View(self, 0), _View(self, 1)

    def set_personal(self, personal):
        """personal: {hero_id(int): {"pos": 1–5|None, "build": {"core", "timing", "catalog"}|None}}."""
        self.personal = dict(personal)
        self._cache = {}

    def resolve(self, hid):
        """(hcfg, bench_h) или None, если героя нет ни в каталоге, ни в прежних файлах."""
        key = str(hid)
        if key in self._cache:
            return self._cache[key]
        found = None
        pack = self.catalog.pack(key) if self.catalog is not None and key.isdigit() else None
        if pack is not None:
            mine = self.personal.get(int(key)) or {}
            found = hero_setup(pack, mine.get("pos"), mine.get("build"))
        elif key in self.config_heroes or key in self.bench_heroes:
            found = (self.config_heroes.get(key), self.bench_heroes.get(key))
        self._cache[key] = found
        return found
