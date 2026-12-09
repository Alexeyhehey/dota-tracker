"""Каталог героев: ориентиры профи и тайминги предметов по всем героям OpenDota в версионированной папке.

python tools/catalog.py build [--root DIR] [--min-games 200] [--heroes 1,2,3]
"""
import argparse
import json
import os
import re
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tracker"))
import collect  # noqa: E402
import od  # noqa: E402

AUTHORED = os.path.join(ROOT, "catalog", "authored")
CHUNK = 20
KEEP = 4
TRIES = 6
PAUSE = 30
BOOTS = ("boots", "power_treads", "phase_boots", "arcane_boots", "tranquil_boots", "travel_boots", "travel_boots_2",
         "guardian_greaves")
RETRY_TEXT = ("timeout", "connection slots", "OpenDota не отвечает")
ROLES = (1, 2, 3)
sleep = time.sleep  # в тестах подменяется


def default_root():
    base = os.environ.get("DT_DATA")
    return os.path.join(base, "_catalog") if base else os.path.join(ROOT, ".cache", "_catalog")


def retry(fn):
    """Вызывает fn; на таймауты и занятые слоты explorer ждёт 30 с, всего 6 попыток."""
    for attempt in range(TRIES):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            text = str(exc).lower()
            if attempt == TRIES - 1 or not any(t.lower() in text for t in RETRY_TEXT):
                raise
            sleep(PAUSE)


def load_authored(directory=AUTHORED):
    out = {}
    if os.path.isdir(directory):
        for name in sorted(os.listdir(directory)):
            if name.endswith(".json"):
                with open(os.path.join(directory, name), encoding="utf-8") as f:
                    data = json.load(f)
                out[int(data["hero_id"])] = data
    return out


def timing_keys(I, authored):
    keys = {k for k, v in I.items() if (v.get("cost") or 0) >= 2000 and v.get("components")}
    keys.update(BOOTS)
    for a in authored.values():
        keys.update(a.get("key_items") or [])
        keys.update(k for k in (a.get("core"), a.get("boots")) if k)
    return sorted(k for k in keys if k in I)


def rounded(value, digits=None):
    return round(float(value), digits) if value is not None else None


def role_block(r, trow, I):
    """Эталон роли из строки explorer (формат update_bench) плюс сапоги, core и key_items; None без точек lh."""
    n = int(r["n"])
    h = {"lane_role": r["lane_role"], "n": n,
         "lh": {str(mm): [rounded(r["l%d_%d" % (mm, q)]) for q in (50, 75, 90)] for mm in (10, 20, 30)},
         "gpm": [rounded(r["g50"]), rounded(r["g75"])],
         "deaths": {"win": rounded(r["dw"], 1), "loss": rounded(r["dl"], 1)},
         "timing": {}, "share": {}}
    if all(None in q[:2] for q in h["lh"].values()):
        return None
    for t in trow:
        if t["hero_id"] == r["hero_id"] and t["lane_role"] == r["lane_role"] and t["med"] is not None:
            h["timing"][t["it"]] = round(float(t["med"]) / 60, 1)
            h["share"][t["it"]] = round(int(t["n"]) / n, 2)
    share, timing = h["share"], h["timing"]
    key = [k for k in share if k in I and (I[k].get("cost") or 0) >= 2000 and share[k] >= 0.25 and k not in BOOTS]
    # компонент другого ключевого предмета (Yasha при Manta) — не цель сам по себе
    parts = {c for k in key for c in (I[k].get("components") or [])}
    key = [k for k in key if k not in parts]
    key.sort(key=lambda k: (timing[k], k))
    key = key[:6]
    h["core"] = key[0] if key else None
    boots = [k for k in BOOTS if k != "boots" and share.get(k, 0) >= 0.10]
    h["boots"] = max(boots, key=lambda k: share[k]) if boots else None
    if h["boots"] and h["boots"] not in key:
        key = ([h["boots"]] + key)[:6]
    h["key_items"] = key
    return h


def hero_pack(hid, H, rows, trow, I, min_games, authored, version, built):
    """Пакет героя или None. rows/trow — строки explorer только этого героя."""
    cand = [r for r in rows if r["hero_id"] == hid and r["lane_role"] in ROLES]
    roles = {}
    for r in cand:
        c = r["l10_50"]
        if int(r["n"]) >= min_games and c is not None and float(c) >= 30:
            block = role_block(r, trow, I)
            if block:
                roles[str(r["lane_role"])] = block
    if authored:
        every = [r for r in rows if r["hero_id"] == hid]
        if every:  # тот же выбор строки, что в update_bench
            r = next((c for c in every if c["lane_role"] == authored["lane_role"]), max(every, key=lambda c: c["n"]))
            block = role_block(r, trow, I)
            if block:
                roles[str(r["lane_role"])] = block
    if not roles:
        return None
    main = max(roles.values(), key=lambda b: (b["n"], -b["lane_role"]))["lane_role"]
    return {"hero_id": hid, "key": H[hid]["key"], "name": H[hid]["name"],
            "level": "authored" if authored else "auto", "roles": roles, "main_role": main,
            "authored": authored,
            "sources": {"bench": "opendota explorer, 365 дней", "built": built, "catalog": version}}


def check(version_dir, items=None, authored=None):
    """Проверка версии перед переключением; любая ошибка — исключение."""
    if items is None:
        items = collect.constants()[1]
    if authored is None:
        authored = load_authored()
    with open(os.path.join(version_dir, "index.json"), encoding="utf-8") as f:
        index = json.load(f)
    if not index.get("heroes"):
        raise ValueError("в индексе нет героев")
    for hid in authored:
        if str(hid) not in index["heroes"]:
            raise ValueError("нет авторского героя %s" % hid)
    for hid in index["heroes"]:
        with open(os.path.join(version_dir, "heroes", "%s.json" % hid), encoding="utf-8") as f:
            pack = json.load(f)
        if not pack.get("roles"):
            raise ValueError("героя %s нет ролей" % hid)
        sources = [(b, "роль " + r) for r, b in pack["roles"].items()]
        if pack.get("authored"):
            sources.append((pack["authored"], "авторская часть"))
        for block, where in sources:
            if "lh" in block:
                for mm in ("10", "20", "30"):
                    q = block["lh"].get(mm)
                    if not isinstance(q, list) or len(q) != 3:
                        raise ValueError("герой %s, %s: lh %s не из трёх чисел" % (hid, where, mm))
            names = [block.get("core"), block.get("boots")] + list(block.get("key_items") or [])
            for k in names:
                if k is not None and k not in items:
                    raise ValueError("герой %s, %s: неизвестный предмет %s" % (hid, where, k))


def versions(root):
    out = []
    if os.path.isdir(root):
        for name in os.listdir(root):
            m = re.fullmatch(r"v(\d+)", name)
            if m and os.path.isdir(os.path.join(root, name)):
                out.append(int(m.group(1)))
    return sorted(out)


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def build(root, min_games=200, only=None, authored_dir=AUTHORED):
    """Собирает новую версию каталога; возвращает её имя. Сбой оставляет прежний current.json."""
    H, I, _by_id = collect.constants()
    ids = sorted(only) if only else sorted(H)
    unknown = [h for h in ids if h not in H]
    if unknown:
        raise ValueError("неизвестные герои: %s" % unknown)
    authored = {h: a for h, a in load_authored(authored_dir).items() if h in ids}
    keys = timing_keys(I, authored)
    since = int(time.time() - 365 * 86400)
    rows, trow = [], []
    for i in range(0, len(ids), CHUNK):
        chunk = ",".join(str(h) for h in ids[i:i + CHUNK])
        rows += retry(lambda: od.explorer(collect.bench_sql(chunk, since)))
        trow += retry(lambda: od.explorer(collect.timing_sql(chunk, keys, since)))
    nums = versions(root)
    version = "v%d" % ((nums[-1] if nums else 0) + 1)
    built = int(time.time())
    tmp = os.path.join(root, version + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        index = {"version": version, "built": built, "min_games": min_games, "heroes": {}}
        for hid in ids:
            pack = hero_pack(hid, H, [r for r in rows if r["hero_id"] == hid], [t for t in trow if t["hero_id"] == hid],
                             I, min_games, authored.get(hid), version, built)
            if pack is None:
                continue
            write_json(os.path.join(tmp, "heroes", "%d.json" % hid), pack)
            index["heroes"][str(hid)] = {"name": pack["name"], "level": pack["level"],
                                         "roles": sorted(int(r) for r in pack["roles"]), "main_role": pack["main_role"]}
        write_json(os.path.join(tmp, "index.json"), index)
        check(tmp, I, authored)
        os.replace(tmp, os.path.join(root, version))
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    od.atomic_write_json(os.path.join(root, "current.json"), {"version": version, "built": built})
    for n in versions(root)[:-KEEP]:
        shutil.rmtree(os.path.join(root, "v%d" % n), ignore_errors=True)
    return version


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--root", default=default_root())
    b.add_argument("--min-games", type=int, default=200)
    b.add_argument("--heroes", help="id через запятую (для отладки)")
    args = ap.parse_args(argv)
    only = [int(x) for x in args.heroes.split(",") if x] if args.heroes else None
    version = build(args.root, args.min_games, only)
    print("каталог %s готов: %s" % (version, args.root))


if __name__ == "__main__":
    main()
