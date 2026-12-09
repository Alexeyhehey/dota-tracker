"""Подсказки драфта для оверлея: чистые функции над готовым draft.json. Без сети и без сборщика данных —
этот модуль входит в настольный клиент; сборка draft.json остаётся в draft.py."""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import i18n  # noqa: E402
import paths  # noqa: E402
import rules  # noqa: E402

OUTPUT = os.path.join(os.environ.get("DOTA_DATA") or paths.DATA_DIR, "draft.json")

COUNTERS = {
    "evasion": {"items": ["monkey_king_bar", "bloodthorn"], "why": "уклонение", "rule": "R-EVASION", "min": 1},  # i18n-ok: запасной текст, на экране — dc.why.*
    "invis": {"items": ["dust", "ward_sentry", "gem"], "why": "невидимость", "rule": "R-INVIS", "min": 1},  # i18n-ok: запасной текст, на экране — dc.why.*
    "control": {"items": ["black_king_bar"], "why": "много контроля", "rule": "R-CONTROL", "min": 3},  # i18n-ok: запасной текст, на экране — dc.why.*
    "heal": {"items": ["skadi", "spirit_vessel"], "why": "лечение", "rule": "R-HEAL", "min": 1},  # i18n-ok: запасной текст, на экране — dc.why.*
    "phys": {"items": ["butterfly", "assault", "shivas_guard"], "why": "физический урон", "rule": "R-PHYS", "min": 2},  # i18n-ok: запасной текст, на экране — dc.why.*
    "lock": {"items": ["sphere"], "why": "одиночный контроль", "rule": "R-LINKEN", "min": 2},  # i18n-ok: запасной текст, на экране — dc.why.*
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


def playbook_of(data):
    """Советы на языке клиента; в draft.json, собранном до английского, остаётся русский playbook."""
    return (data.get("playbook_en") if i18n.lang() == "en" else None) or data.get("playbook") or {}


def categories(by_key):
    """Категории врагов {cat: [id героев]} из наборов rules; by_key — {ключ OpenDota: id}."""
    return {cat: sorted(by_key[key] for key in keys if key in by_key) for cat, keys in CATEGORY_SETS.items()}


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
        data = load_draft()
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
        raise ValueError("герой не входит в пул: %s" % selected)  # i18n-ok: ошибка вызова
    if selected in taken:
        raise ValueError("свой герой уже указан среди врагов")  # i18n-ok: ошибка вызова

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
    items = [{"items": [k for k in (core["boots"], core["core"]) if k]}]
    tips = []
    seen_tips = set()
    for cat, counter in data["counters"].items():
        cat_ids = {str(hid) for hid in data["cats"].get(cat, [])}
        names = [data["heroes"][eid][0] for eid in enemies if eid in cat_ids]
        if len(names) < counter["min"]:
            continue
        why = i18n.t("dc.why." + cat) if "dc.why." + cat in i18n.RU else counter["why"]
        items.append({
            "items": list(counter["items"]),
            "why": "%s: %s" % (why, ", ".join(names)),
            "rule": counter["rule"],
        })
        hero_tips = playbook_of(data).get(counter["rule"], {})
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
BUILD_WHY = {r: "dc.bw." + r for r in BUILD_PRIORITY}  # ключи i18n: подпись к сборке на языке клиента
FIGHT_HERO = {hero: "dc.fight." + hero for hero in ("67", "104", "44", "8")}  # когда включаться, если контроля у врага мало
PLAN_HERO = {"104": "dc.plan.104"}  # герой, который не фармит до ключевого предмета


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
    return ", ".join(names[:3]) + (i18n.t("dc.more", n=len(names) - 3) if len(names) > 3 else "")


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
        build = i18n.t("dc.build.invis")
    elif picks:
        items = [ITEM_SHORT[BUILD_PICK[r][0]] for r in picks]
        build = i18n.t("dc.build", items=i18n.t("dc.then").join(items), why=i18n.t(BUILD_WHY[picks[0]]))
    else:
        build = i18n.t("dc.build.none", item=item_label(core_key) if core_key else i18n.t("dc.core"))

    # (б) стратегия: план героя + поправка на состав врагов
    plan = i18n.t(PLAN_HERO[mine]) if mine in PLAN_HERO else (
        i18n.t("dc.plan.farm", item=item_label(core_key)) if core_key else i18n.t("dc.plan.default"))
    invis, disablers = who("R-INVIS"), [k for k in keys if k in rules.DISABLERS]
    if invis and picks != ["R-INVIS"]:
        plan += i18n.t("dc.plan.dust", names=_names(invis[:2], heroes))
    elif len(disablers) >= 3:
        plan += i18n.t("dc.plan.bkb")

    # (в) когда включаться
    if len(disablers) >= 3:
        fight = i18n.t("dc.fight.haunt" if mine == "67" else "dc.fight.bkb")
    elif disablers:
        fight = i18n.t(FIGHT_HERO[mine]) if mine in FIGHT_HERO else i18n.t("dc.fight.stun")
    else:
        fight = i18n.t("dc.fight.first")
    return [build, plan, fight]


def item_label(key):
    return ITEM_SHORT.get(key) or {"bfury": "Battle Fury"}.get(key) or _title(key)
