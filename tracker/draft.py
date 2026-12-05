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
    "phys": {"items": ["butterfly", "assault", "shivas_guard"], "why": "физический урон", "rule": "R-PHYS", "min": 2},
    "lock": {"items": ["sphere"], "why": "одиночный контроль", "rule": "R-LINKEN", "min": 2},
}
CATEGORY_SETS = {
    "evasion": rules.EVASION_HEROES,
    "invis": rules.INVIS_HEROES,
    "control": rules.DISABLERS,
    "heal": rules.HEALERS,
    "phys": rules.PHYSICAL_HEROES,
    "lock": rules.SINGLE_TARGET_DISABLES,
}
COUNTER_RULES = tuple(c["rule"] for c in COUNTERS.values())


def categories(by_key):
    """Категории врагов {cat: [id героев]} из наборов rules; by_key — {ключ OpenDota: id}."""
    return {cat: sorted(by_key[key] for key in keys if key in by_key) for cat, keys in CATEGORY_SETS.items()}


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
        "hero_order": my_ids,
    }
    out["deltas"] = {hid: {eid: _delta(hid, eid, out) for eid in out["heroes"]} for hid in my_ids}
    save(OUTPUT, out)
    return out


def _stats(data, source, hero_id, enemy_id):
    return (data.get(source) or {}).get(str(hero_id), {}).get(str(enemy_id), [0, 0])


def _delta(hero_id, enemy_id, data):
    precomputed = data.get("deltas", {}).get(str(hero_id), {}).get(str(enemy_id))
    if precomputed is not None:
        return precomputed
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
    for hid in data.get("hero_order", data["core"]):
        if hid not in data["core"] or hid in taken:
            continue
        score = sum(_delta(hid, eid, data) for eid in enemies)
        scored.append((hid, score))
    scored.sort(key=lambda row: row[1], reverse=True)
    ranking = [{"hero": hid, "score": round(score, 3)} for hid, score in scored]
    selected = str(hero_id) if hero_id is not None else (ranking[0]["hero"] if ranking else None)
    if selected is None:
        return {"ranking": [], "hero": None, "enemies": [], "items": [], "tips": []}
    if selected not in data["core"]:
        raise ValueError("герой не входит в пул: %s" % selected)
    if selected in taken:
        raise ValueError("свой герой уже указан среди врагов")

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


# ---------- три совета на игру для оверлея (по пику врагов) ----------

ITEM_SHORT = {
    "black_king_bar": "BKB", "sphere": "Linken's", "butterfly": "Butterfly", "assault": "Assault Cuirass",
    "shivas_guard": "Shiva's", "skadi": "Skadi", "spirit_vessel": "Spirit Vessel", "monkey_king_bar": "MKB",
    "bloodthorn": "Bloodthorn", "dust": "Dust", "gem": "Gem", "ward_sentry": "Sentry",
}
# что собирать в первую очередь; невидимость — последней (её закрывает строка «план», если есть другие контры)
BUILD_PRIORITY = ("R-CONTROL", "R-PHYS", "R-LINKEN", "R-EVASION", "R-HEAL", "R-INVIS")
BUILD_PICK = {  # какой предмет из набора называть в подсказке
    "R-PHYS": ["butterfly", "assault"], "R-HEAL": ["skadi", "spirit_vessel"], "R-INVIS": ["dust", "gem"],
    "R-EVASION": ["monkey_king_bar"], "R-CONTROL": ["black_king_bar"], "R-LINKEN": ["sphere"],
}
BUILD_WHY = {"R-CONTROL": "контроль", "R-PHYS": "физ. урон", "R-LINKEN": "стан в цель", "R-EVASION": "уклонение",
             "R-HEAL": "лечение", "R-INVIS": "невидимость"}
FIGHT_HERO = {  # когда включаться, если врагов с сильным контролем меньше трёх
    "67": "Haunt — когда враги прожали станы", "104": "Duel — по цели без Linken's и сейва",
    "44": "Phantom Strike — после станов", "8": "Blade Fury — после станов врага",
}
PLAN_HERO = {"104": "Blink к 15-й минуте, дальше драки"}  # герой, который не фармит до ключевого предмета


def hero_key(name):
    """'npc_dota_hero_Spectre' и 'spectre' → 'spectre'."""
    return str(name or "").strip().casefold().removeprefix("npc_dota_hero_")


def load_draft():
    with open(OUTPUT, encoding="utf-8") as f:
        return json.load(f)


def current_data(data):
    """Данные драфта с категориями и контрпредметами из актуальных rules (draft.json мог собраться раньше)."""
    by_key = {hero[1]: int(hid) for hid, hero in data["heroes"].items()}
    out = dict(data)
    out["cats"] = categories(by_key)
    out["counters"] = copy.deepcopy(COUNTERS)
    return out


def _title(key):
    return key.replace("_", " ").title()


def _names(keys, heroes):
    names = [heroes.get(k) or _title(k) for k in keys]
    return ", ".join(names[:3]) + (" и ещё %d" % (len(names) - 3) if len(names) > 3 else "")


def draft_tips(enemy_names, hero_id=None, data=None):
    """Три коротких совета на игру по вражескому пику: [сборка, план, когда включаться в драки]. Без сети, детерминированно.

    enemy_names — ключи OpenDota («sven», «npc_dota_hero_sven»); hero_id — мой герой (None — герой ещё не выбран)."""
    data = current_data(load_draft() if data is None else data)
    keys = []
    for name in enemy_names:
        k = hero_key(name)
        if k and k not in keys:
            keys.append(k)
    by_key = {hero[1]: int(hid) for hid, hero in data["heroes"].items()}
    heroes = {hero[1]: hero[0] for hero in data["heroes"].values()}
    mine = str(hero_id) if hero_id is not None and str(hero_id) in data["core"] else None
    ids = [by_key[k] for k in keys if k in by_key]
    advice = advise(ids, hero_id=None if mine in map(str, ids) else mine, data=data)
    cat_of = {c["rule"]: cat for cat, c in COUNTERS.items()}
    active = {row["rule"]: row for row in advice["items"][1:]}

    def who(rule):
        return [k for k in keys if k in CATEGORY_SETS[cat_of[rule]]]

    # (а) сборка: две главные контры; если других нет, но есть невидимка — Dust и Gem
    order = [r for r in BUILD_PRIORITY if r in active]
    picks = [r for r in order if r != "R-INVIS"][:2] or order[:1]
    core_key = data["core"][mine]["core"] if mine else None
    if picks == ["R-INVIS"]:
        build = "Dust и Gem — против невидимости"
    elif picks:
        items = [ITEM_SHORT[BUILD_PICK[r][0]] for r in picks]
        build = "%s (%s)" % (", затем ".join(items), BUILD_WHY[picks[0]])
    else:
        build = "Без особых контр: %s по плану" % (item_label(core_key) if core_key else "ключевой предмет")

    # (б) стратегия: план героя + поправка на состав врагов
    plan = PLAN_HERO.get(mine) or ("Фарм до %s" % item_label(core_key) if core_key else "Фарми и следи за картой")
    invis, disablers = who("R-INVIS"), [k for k in keys if k in rules.DISABLERS]
    if invis and picks != ["R-INVIS"]:
        plan += ", Dust с собой (%s)" % _names(invis[:2], heroes)
    elif len(disablers) >= 3:
        plan += ", без BKB не ходи один"

    # (в) когда включаться
    if len(disablers) >= 3:
        fight = ("Haunt — только с BKB, после станов" if mine == "67"
                 else "В драку — только с BKB, после станов")
    elif disablers:
        fight = FIGHT_HERO.get(mine) or "Входи, когда враг прожал стан"
    else:
        fight = "Контроля у врага мало: входи первым"
    return [build, plan, fight]


def item_label(key):
    return ITEM_SHORT.get(key) or {"bfury": "Battle Fury"}.get(key) or _title(key)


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
