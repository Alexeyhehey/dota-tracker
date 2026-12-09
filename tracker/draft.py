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
from collect import DATA, ROOT, constants, load, save  # noqa: E402

CONFIG = os.environ.get("DOTA_CONFIG") or os.path.join(ROOT, "config.json")

OUTPUT = os.path.join(DATA, "draft.json")

# Подсказки для оверлея живут в draft_core.py (он входит в клиент); здесь они доступны под прежними именами.
from draft_core import (  # noqa: E402,F401
    BUILD_PICK, BUILD_PRIORITY, BUILD_WHY, CATEGORY_SETS, COUNTER_RULES, COUNTERS, FIGHT_HERO, ITEM_SHORT, PLAN_HERO,
    _delta, _enemy_ids, _names, _stats, _title, advise, categories, current_data, draft_tips, hero_key, item_label,
    load_draft)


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
            if match.get("lite") or hid not in me or match.get("win") is None:
                continue
            for enemy in match.get("en") or []:
                eid = str(enemy)
                stats = me[hid].setdefault(eid, [0, 0])
                stats[0] += 1
                stats[1] += int(bool(match.get("win")))

    by_key = {hero["key"]: int(hid) for hid, hero in H.items()}
    cats = categories(by_key)
    playbook = {
        rule: {hid: list(tips) for hid, tips in rules.PLAYBOOK[rule].items() if hid == "*" or hid in cfg["heroes"]}
        for rule in COUNTER_RULES
    }
    playbook_en = {
        rule: {hid: list(tips) for hid, tips in rules.PLAYBOOK_EN[rule].items() if hid == "*" or hid in cfg["heroes"]}
        for rule in COUNTER_RULES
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
        "playbook_en": playbook_en,  # те же правила и герои по-английски (русский playbook остаётся для старых клиентов)
        "hero_order": my_ids,
    }
    out["deltas"] = {hid: {eid: _delta(hid, eid, out) for eid in out["heroes"]} for hid in my_ids}
    save(OUTPUT, out)
    return out



# короткие прозвища игроков → key OpenDota
ALIASES = {"pa": "phantom_assassin", "am": "antimage", "cm": "crystal_maiden", "lc": "legion_commander", "wr": "windrunner",
           "sf": "nevermore", "od": "obsidian_destroyer", "ta": "templar_assassin", "ck": "chaos_knight", "dk": "dragon_knight",
           "es": "earthshaker", "et": "elder_titan", "pl": "phantom_lancer", "qop": "queenofpain", "wd": "witch_doctor",
           "sk": "sand_king", "bh": "bounty_hunter", "nyx": "nyx_assassin", "ns": "night_stalker", "ss": "shadow_shaman",
           "void": "faceless_void", "jugg": "juggernaut", "spec": "spectre", "ember": "ember_spirit", "storm": "storm_spirit"}


def resolve_hero(query, data):
    query = str(query).strip().casefold()
    if not query:
        return None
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
    if selected is None:
        print("Все герои из твоего пула уже заняты.")
        return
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


def advice_for_queries(enemies, hero, data):
    if not 1 <= len(enemies) <= 5:
        raise ValueError("укажи от одного до пяти вражеских героев")
    enemy_ids = []
    for name in enemies:
        hid = resolve_hero(name, data)
        if hid is None:
            raise ValueError("неизвестный вражеский герой: " + name)
        enemy_ids.append(hid)
    hero_id = resolve_hero(hero, data) if hero else None
    if hero and (hero_id is None or hero_id not in data["core"]):
        raise ValueError("герой не входит в пул: " + hero)
    return advise(enemy_ids, hero_id=hero_id, data=data)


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
    data = load_draft()
    try:
        advice = advice_for_queries(args.enemies, args.hero, data)
    except ValueError as exc:
        parser.error(str(exc))
    print_advice(advice, data)


if __name__ == "__main__":
    main()
