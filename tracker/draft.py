"""Подсказка по драфту на основе личных матчей и встреч профессиональных игроков."""
import argparse
import copy
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import od  # noqa: E402
import rules  # noqa: E402
from collect import constants, load, save  # noqa: E402

ROOT = od.ROOT
DATA = os.path.join(ROOT, "docs", "data")
CONFIG = os.path.join(ROOT, "config.json")
OUTPUT = os.path.join(DATA, "draft.json")

COUNTERS = {
    "evasion": {"items": ["monkey_king_bar", "bloodthorn"], "why": "уклонение", "rule": "R-EVASION", "min": 1},
    "invis": {"items": ["dust", "ward_sentry", "gem"], "why": "невидимость", "rule": "R-INVIS", "min": 1},
    "control": {"items": ["black_king_bar"], "why": "много контроля", "rule": "R-CONTROL", "min": 3},
    "heal": {"items": ["skadi", "spirit_vessel"], "why": "лечение", "rule": "R-HEAL", "min": 1},
}


def build():
    cfg = load(CONFIG, None)
    H, _I, _by_id = constants()
    my_ids = list(cfg["heroes"])
    pro = {hid: {} for hid in my_ids}
    me = {hid: {} for hid in my_ids}

    for hid in my_ids:
        rows = od.get("heroes/%s/matchups" % hid, ttl=7 * 86400)
        for row in rows:
            pro[hid][str(row["hero_id"])] = [int(row["games_played"]), int(row["wins"])]

    for player in cfg["players"]:
        path = os.path.join(DATA, "p%d.json" % player["account_id"])
        for match in load(path, {}).get("matches", []):
            hid = str(match.get("hero"))
            if match.get("lite") or hid not in me:
                continue
            for enemy in match.get("en") or []:
                eid = str(enemy)
                stats = me[hid].setdefault(eid, [0, 0])
                stats[0] += 1
                stats[1] += int(bool(match.get("win")))

    by_key = {hero["key"]: int(hid) for hid, hero in H.items()}
    category_keys = {
        "evasion": rules.EVASION_HEROES,
        "invis": rules.INVIS_HEROES,
        "control": rules.DISABLERS,
        "heal": rules.HEALERS,
    }
    cats = {cat: sorted(by_key[key] for key in keys if key in by_key) for cat, keys in category_keys.items()}
    playbook = {
        rule: {hid: list(tips) for hid, tips in rules.PLAYBOOK[rule].items() if hid == "*" or hid in cfg["heroes"]}
        for rule in ("R-EVASION", "R-INVIS", "R-CONTROL", "R-HEAL")
    }
    out = {
        "updated": int(time.time()),
        "heroes": {str(hid): [hero["name"], hero["key"]] for hid, hero in H.items()},
        "pro": pro,
        "me": me,
        "cats": cats,
        "counters": copy.deepcopy(COUNTERS),
        "core": {
            hid: {"boots": hero["boots"], "core": hero["core"], "key_items": list(hero["key_items"])}
            for hid, hero in cfg["heroes"].items()
        },
        "playbook": playbook,
    }
    save(OUTPUT, out)
    return out


def _stats(data, source, hero_id, enemy_id):
    return (data.get(source) or {}).get(str(hero_id), {}).get(str(enemy_id), [0, 0])


def _delta(hero_id, enemy_id, data):
    n_me, w_me = _stats(data, "me", hero_id, enemy_id)
    n_pro, w_pro = _stats(data, "pro", hero_id, enemy_id)
    return (w_me + 0.3 * w_pro + 5) / (n_me + 0.3 * n_pro + 10) - 0.5


def _enemy_ids(enemy_ids, data):
    out = []
    seen = set()
    for enemy_id in enemy_ids:
        eid = str(enemy_id)
        if eid in seen or eid not in data["heroes"]:
            continue
        seen.add(eid)
        out.append(eid)
    return out


def advise(enemy_ids, hero_id=None, data=None):
    if data is None:
        with open(OUTPUT, encoding="utf-8") as f:
            data = json.load(f)
    enemies = _enemy_ids(enemy_ids, data)
    scored = []
    taken = set(enemies)  # герой, уже взятый врагом, мне недоступен
    for hid in [h for h in data["core"] if h not in taken] or list(data["core"]):
        score = sum(_delta(hid, eid, data) for eid in enemies)
        scored.append((hid, score))
    scored.sort(key=lambda row: row[1], reverse=True)
    ranking = [{"hero": hid, "score": round(score, 3)} for hid, score in scored]
    selected = str(hero_id) if hero_id is not None else ranking[0]["hero"]
    if selected not in data["core"]:
        raise ValueError("неизвестный мой герой: %s" % selected)

    enemy_rows = []
    for eid in enemies:
        delta = _delta(selected, eid, data)
        enemy_rows.append((eid, delta))
    enemy_rows.sort(key=lambda row: row[1])
    enemy_out = [
        {
            "id": eid,
            "name": data["heroes"][eid][0],
            "me": list(_stats(data, "me", selected, eid)),
            "pro": list(_stats(data, "pro", selected, eid)),
            "delta": round(delta, 3),
            "danger": delta <= -0.04,
        }
        for eid, delta in enemy_rows
    ]

    core = data["core"][selected]
    items = [{"items": [core["boots"], core["core"]]}]
    tips = []
    seen_tips = set()
    for cat, counter in data["counters"].items():
        cat_ids = {str(hid) for hid in data["cats"].get(cat, [])}
        names = [data["heroes"][eid][0] for eid in enemies if eid in cat_ids]
        if len(names) < counter["min"]:
            continue
        items.append({
            "items": list(counter["items"]),
            "why": "%s: %s" % (counter["why"], ", ".join(names)),
            "rule": counter["rule"],
        })
        hero_tips = data["playbook"].get(counter["rule"], {})
        for tip in hero_tips.get("*", []) + hero_tips.get(selected, []):
            if tip not in seen_tips and len(tips) < 4:
                tips.append(tip)
                seen_tips.add(tip)

    return {"ranking": ranking, "hero": selected, "enemies": enemy_out, "items": items, "tips": tips}


# короткие прозвища игроков → key OpenDota
ALIASES = {"pa": "phantom_assassin", "am": "antimage", "cm": "crystal_maiden", "lc": "legion_commander", "wr": "windrunner",
           "sf": "nevermore", "od": "obsidian_destroyer", "ta": "templar_assassin", "ck": "chaos_knight", "dk": "dragon_knight",
           "es": "earthshaker", "et": "elder_titan", "pl": "phantom_lancer", "qop": "queenofpain", "wd": "witch_doctor",
           "sk": "sand_king", "bh": "bounty_hunter", "nyx": "nyx_assassin", "ns": "night_stalker", "ss": "shadow_shaman",
           "void": "faceless_void", "jugg": "juggernaut", "spec": "spectre", "ember": "ember_spirit", "storm": "storm_spirit"}


def resolve_hero(query, data):
    query = str(query).casefold()
    query = ALIASES.get(query, query)
    exact = []
    prefixed = []
    for hid, (name, key) in data["heroes"].items():
        if query == str(hid):
            return hid
        names = (name.casefold(), key.casefold())
        if query in names:
            exact.append((name.casefold(), key.casefold(), hid))
        elif any(name.startswith(query) for name in names):
            prefixed.append((name.casefold(), key.casefold(), hid))
    matches = exact or prefixed
    return sorted(matches)[0][2] if matches else None


def print_advice(advice, data):
    selected = advice["hero"]
    selected_name = data["heroes"][selected][0]
    score = next(row["score"] for row in advice["ranking"] if row["hero"] == selected)
    print("Враги: " + (", ".join(row["name"] for row in advice["enemies"]) or "не выбраны"))
    print("Выбор: %s (%s), оценка %+.3f" % (selected_name, selected, score))
    print("Рейтинг: " + ", ".join(
        "%s %+.3f" % (data["heroes"][row["hero"]][0], row["score"]) for row in advice["ranking"]
    ))
    print("Матчапы: " + ("; ".join(
        "%s %+.0f%%%s (я %d/%d, профи %d/%d побед)" % (
            row["name"], 100 * row["delta"], ", опасен" if row["danger"] else "",
            row["me"][1], row["me"][0], row["pro"][1], row["pro"][0],
        ) for row in advice["enemies"]
    ) or "нет данных"))
    print("База: " + ", ".join(advice["items"][0]["items"]))
    for item in advice["items"][1:]:
        print("%s: %s — %s" % (item["rule"], ", ".join(item["items"]), item["why"]))
    print("Советы: " + ("; ".join(advice["tips"]) or "дополнительных рекомендаций нет"))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["build"]:
        build()
        print("Записан " + OUTPUT)
        return
    parser = argparse.ArgumentParser(description="Подсказка по драфту")
    parser.add_argument("enemies", nargs="+", help="имена или ключи вражеских героев")
    parser.add_argument("--hero", help="id, имя или ключ своего героя")
    args = parser.parse_args(argv)
    with open(OUTPUT, encoding="utf-8") as f:
        data = json.load(f)
    enemy_ids = []
    for name in args.enemies:
        hid = resolve_hero(name, data)
        if hid is None:
            parser.error("неизвестный вражеский герой: " + name)
        enemy_ids.append(hid)
    hero_id = resolve_hero(args.hero, data) if args.hero else None
    if args.hero and (hero_id is None or hero_id not in data["core"]):
        parser.error("герой не входит в config.json: " + args.hero)
    advice = advise(enemy_ids, hero_id=hero_id, data=data)
    print_advice(advice, data)


if __name__ == "__main__":
    main()
