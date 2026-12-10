"""Сборщик: OpenDota → docs/data/*.json для сайта. Запускается в GitHub Actions каждые 3 часа и локально.

python tracker/collect.py            обновить всех игроков из config.json
python tracker/collect.py --bench    заодно пересчитать эталоны профи (иначе раз в 7 дней)
python tracker/collect.py --refetch ID[,ID...]  заново загрузить детали указанных матчей
"""
import json
import math
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_pack  # noqa: E402
import od  # noqa: E402
import rules  # noqa: E402

ROOT = od.ROOT
# Сервер запускает сбор для каждого игрока со своим каталогом данных (DOTA_DATA) и конфигом (DOTA_CONFIG).
DATA = os.environ.get("DOTA_DATA") or os.path.join(ROOT, "docs", "data")
PROJECT = ["hero_id", "kills", "deaths", "assists", "last_hits", "denies", "gold_per_min", "xp_per_min",
           "duration", "radiant_win", "player_slot", "lane_role", "start_time", "version", "lobby_type",
           "party_size", "game_mode", "item_0", "item_1", "item_2", "item_3", "item_4", "item_5"]
TRACK_CHEAP = {"dust", "gem", "ward_sentry", "ward_dispenser", "magic_wand"}
MEDALS = ["Herald", "Guardian", "Crusader", "Archon", "Legend", "Ancient", "Divine", "Immortal"]
MAX_FETCH = 150
DETAIL_VERSION = 3  # 3: позиция матча 1–5, участие в убийствах, варды и стаки (R, 09.12)
SUPPORT = (4, 5)
POS_WINDOW = 20      # позиция героя — самая частая среди стольких последних матчей с известной позицией
NORM_WINDOW = 20     # личная норма поддержки — среднее стольких последних игр
NORM_MIN = 5         # меньше игр — нормы нет
PROFILE_TTL = 6 * 3600   # профиль игрока (медаль, имя, аватар) не чаще раза в 6 часов: бюджет OpenDota общий
POOL_DAYS = 60       # пул героев из каталога — по играм за столько суток


def load(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save(path, data):
    od.atomic_write_json(path, data, ensure_ascii=False, separators=(",", ":"))


def constants():
    heroes = od.get("constants/heroes", ttl=7 * 86400)
    items = od.get("constants/items", ttl=7 * 86400)
    H = {int(h["id"]): {"name": h["localized_name"], "key": h["name"].replace("npc_dota_hero_", ""),
                        "img": (h.get("img") or "").split("?")[0]} for h in heroes.values()}
    I = {k: v for k, v in items.items() if isinstance(v, dict) and "id" in v}
    by_id = {v["id"]: k for k, v in I.items()}
    return H, I, by_id


# ---------- эталоны профи ----------

def _window(since, patches):
    """Условие по времени и патчу матчей: JOIN match_patch только если патчи заданы (иначе — окно по дате)."""
    if not patches:
        return "", "m.start_time > %d" % since
    for p in patches:
        if not all(c.isalnum() or c == "." for c in p):
            raise ValueError("странное имя патча %r" % p)
    return (" JOIN match_patch mp ON mp.match_id = m.match_id",
            "m.start_time > %d AND mp.patch IN (%s)" % (since, ",".join("'%s'" % p for p in patches)))


def bench_sql(ids, since, patches=None):
    """SQL ориентиров профи (крипы к 10/20/30-й, GPM, смерти) по героям ids (строка «1,2,3»).
    patches — имена патчей («7.42»): тогда матчи только этих патчей, иначе окно since по дате."""
    join, when = _window(since, patches)
    base = ("FROM matches m JOIN player_matches pm ON m.match_id = pm.match_id%s "
            "WHERE pm.hero_id IN (%s) AND %s AND pm.lh_t IS NOT NULL" % (join, ids, when))
    pc = lambda q, col: "percentile_cont(%s) within group (order by %s)" % (q, col)
    cols = []
    for minute in (10, 20, 30):
        for q in (0.5, 0.75, 0.9):
            cols.append("%s l%d_%d" % (pc(q, "pm.lh_t[%d]" % (minute + 1)), minute, int(q * 100)))
    win = "((pm.player_slot < 128) = m.radiant_win)"
    if patches:  # сколько из игр роли сыграно на текущем (первом) патче — для подписи «мало игр на новом патче»
        cols.append("count(*) FILTER (WHERE mp.patch = '%s') ncur" % patches[0])
    return ("SELECT pm.hero_id, pm.lane_role, count(*) n, %s, %s g50, %s g75, "
            "avg(CASE WHEN %s THEN pm.deaths END) dw, avg(CASE WHEN NOT %s THEN pm.deaths END) dl %s GROUP BY 1, 2"
            % (", ".join(cols), pc(0.5, "pm.gold_per_min"), pc(0.75, "pm.gold_per_min"), win, win, base))


def timing_sql(ids, keys, since, patches=None):
    """SQL медианы минуты первой покупки предметов keys по героям ids и ролям. С патчами — ещё и ncur: в скольких
    из этих матчей предмет куплен на текущем (первом) патче."""
    join, when = _window(since, patches)
    pt, ncur = (", mp.patch pt", ", count(*) FILTER (WHERE pt = '%s') ncur" % patches[0]) if patches else ("", "")
    group = ", mp.patch" if patches else ""
    return ("SELECT hero_id, lane_role, it, count(*) n%s, percentile_cont(0.5) within group (order by t) med FROM ("
            "SELECT pm.hero_id, pm.lane_role, x->>'key' it, min((x->>'time')::int) t%s "
            "FROM matches m JOIN player_matches pm ON m.match_id = pm.match_id%s, unnest(pm.purchase_log) x "
            "WHERE pm.hero_id IN (%s) AND %s AND pm.lh_t IS NOT NULL AND x->>'key' IN (%s) "
            "GROUP BY pm.match_id, pm.hero_id, pm.lane_role, x->>'key'%s) s GROUP BY 1, 2, 3"
            % (ncur, pt, join, ids, when, ",".join("'%s'" % k for k in keys), group))


def builds_sql(ids, keys, since, patches, pool):
    """SQL вариантов сборки: для каждого матча ядро = первый купленный предмет пула героя на его роли;
    дальше по ядру — сколько матчей купили предмет и медиана минуты его первой покупки.
    pool — {(hero_id, lane_role): [предметы-кандидаты]}; в ответе только ядра минимум из 30 матчей."""
    join, when = _window(since, patches)
    lines = []
    for (hid, role), items in sorted(pool.items()):
        if items:
            lines.append("'%d:%d:%s'" % (int(hid), int(role), ",".join(items)))
    return ("WITH pool AS (SELECT split_part(s, ':', 1)::int hero_id, split_part(s, ':', 2)::int lane_role, "
            "unnest(string_to_array(split_part(s, ':', 3), ',')) it FROM unnest(ARRAY[%s]) s), "
            "purch AS (SELECT pm.match_id, pm.hero_id, pm.lane_role, mp.patch pt, x->>'key' it, min((x->>'time')::int) t "
            "FROM matches m JOIN player_matches pm ON m.match_id = pm.match_id%s, unnest(pm.purchase_log) x "
            "WHERE pm.hero_id IN (%s) AND %s AND pm.lh_t IS NOT NULL AND x->>'key' IN (%s) "
            "GROUP BY pm.match_id, pm.hero_id, pm.lane_role, mp.patch, x->>'key'), "
            "first AS (SELECT DISTINCT ON (p.match_id, p.hero_id, p.lane_role) p.match_id, p.hero_id, p.lane_role, "
            "p.pt, p.it core FROM purch p JOIN pool q ON q.hero_id = p.hero_id AND q.lane_role = p.lane_role AND q.it = p.it "
            "ORDER BY p.match_id, p.hero_id, p.lane_role, p.t, p.it), "
            "big AS (SELECT hero_id, lane_role, core FROM first GROUP BY 1, 2, 3 HAVING count(*) >= %d) "
            "SELECT f.hero_id, f.lane_role, f.core, p.it, count(*) n, count(*) FILTER (WHERE f.pt = '%s') ncur, "
            "percentile_cont(0.5) within group (order by p.t) med "
            "FROM first f JOIN big b ON b.hero_id = f.hero_id AND b.lane_role = f.lane_role AND b.core = f.core "
            "JOIN purch p ON p.match_id = f.match_id AND p.hero_id = f.hero_id AND p.lane_role = f.lane_role "
            "GROUP BY 1, 2, 3, 4 HAVING count(*) >= 3"
            % (",".join(lines), join, ids, when, ",".join("'%s'" % k for k in keys), catalog_pack.CAND_MIN, patches[0]))


def update_bench(cfg, force=False):
    path = os.path.join(DATA, "bench.json")
    old = load(path, {})
    if not force and old and time.time() - old.get("updated", 0) < 7 * 86400:
        return old
    ids = ",".join(cfg["heroes"].keys())
    since = int(time.time() - 365 * 86400)
    rows = od.explorer(bench_sql(ids, since))
    keys = sorted({k for h in cfg["heroes"].values() for k in h["key_items"]})
    trow = od.explorer(timing_sql(ids, keys, since))
    out = {"updated": int(time.time()), "source": "https://www.opendota.com/explorer",
           "note": "Турнирные матчи OpenDota за 365 дней, фактическая роль эталона указана в lane_role",
           "heroes": {}}
    rounded = lambda value, digits=None: round(float(value), digits) if value is not None else None
    for hid, hc in cfg["heroes"].items():
        cand = [r for r in rows if str(r["hero_id"]) == hid]
        if not cand:
            continue
        r = next((c for c in cand if c["lane_role"] == hc["lane_role"]), max(cand, key=lambda c: c["n"]))
        lr = r["lane_role"]
        h = {"lane_role": lr, "n": r["n"],
             "lh": {str(mm): [rounded(r["l%d_%d" % (mm, q)]) for q in (50, 75, 90)] for mm in (10, 20, 30)},
             "gpm": [rounded(r["g50"]), rounded(r["g75"])],
             "deaths": {"win": rounded(r["dw"], 1), "loss": rounded(r["dl"], 1)},
             "timing": {}, "share": {}}
        if all(None in q[:2] for q in h["lh"].values()):
            continue  # оверлею нужна хотя бы одна опорная точка для кривой крипов
        for t in trow:
            if str(t["hero_id"]) == hid and t["lane_role"] == lr and t["med"] is not None:
                h["timing"][t["it"]] = round(float(t["med"]) / 60, 1)
                h["share"][t["it"]] = round(t["n"] / r["n"], 2)
        out["heroes"][hid] = h
    save(path, out)
    return out


# ---------- матчи ----------

def lite(row, by_id):
    side = row.get("player_slot")
    outcome = row.get("radiant_win")
    win = (side < 128) == outcome if isinstance(side, int) and isinstance(outcome, bool) else None
    return {"id": row["match_id"], "t": row["start_time"], "hero": row["hero_id"], "win": win,
            "dur": row.get("duration"), "k": row.get("kills"), "d": row.get("deaths"), "a": row.get("assists"),
            "lh": row.get("last_hits"), "dn": row.get("denies"), "gpm": row.get("gold_per_min"),
            "xpm": row.get("xp_per_min"), "ranked": row.get("lobby_type") == 7,
            "party": row.get("party_size"), "lane_role": row.get("lane_role"),
            "items": [by_id[row["item_%d" % i]] for i in range(6) if row.get("item_%d" % i) in by_id],
            **mode_key(row), "lite": True}


def mode_key(row):
    """{"gm": режим} только для особых режимов (Turbo и др.): у обычных игр ключа нет, файл не растёт."""
    gm = row.get("game_mode")
    return {"gm": gm} if _num(gm) and gm not in rules.ORDINARY_MODES else {}


def lobby_mmr(players):
    """Средний MMR лобби по медалям игроков, у которых OpenDota знает медаль (нужно хотя бы 4)."""
    xs = [rt_mmr(p.get("rank_tier")) for p in players]
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs)) if len(xs) >= 4 else None


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def position(players, me):
    """Позиция 1–5 игрока me в матче или None (правило контракта design/roles-contract.md).

    Богатство — заработанное золото (gold_per_min, при равенстве net_worth) среди 5 игроков своей команды.
    С разобранным реплеем (свой lane_role 1–3): кор линии — у кого больше крипов к 10-й (нет их — больше золота);
    он получает позицию = lane_role;
    остальные на линии — поддержки: на лёгкой 5, на сложной 4, в миде — по месту в команде.
    Без lane_role: двое последних по золоту — 4 (богаче) и 5, коров без линии не угадываем (None)."""
    rad = me["player_slot"] < 128
    team = [p for p in players if (p["player_slot"] < 128) == rad]
    if len(team) != 5 or not all(_num(p.get("gold_per_min")) for p in team):
        return None
    worth = lambda p: (p["gold_per_min"], p["net_worth"] if _num(p.get("net_worth")) else 0)
    order = sorted(team, key=worth, reverse=True)
    rank = next(i for i, p in enumerate(order) if p is me)
    by_rank = None
    if rank >= 3 and worth(order[3]) != worth(order[4]):  # равное золото у двух последних — кто 4, кто 5, не понять
        by_rank = rank + 1
    lr = me.get("lane_role")
    if lr not in (1, 2, 3):
        return by_rank
    mates = [p for p in team if p.get("lane_role") == lr]
    lh10 = lambda p: (p.get("lh_t") or [])[10] if len(p.get("lh_t") or []) > 10 else None
    # на линии кор — кто добивал крипов к 10-й (приоритет на линии), без них — кто больше заработал за игру
    lane_key = (lambda p: (lh10(p), worth(p))) if all(_num(lh10(p)) for p in mates) else worth
    if max(mates, key=lane_key) is me:
        # один на линии и среди двух беднейших в команде — кор или поддержка, честно не сказать
        return lr if len(mates) > 1 or rank < 3 else None
    return {1: 5, 3: 4}.get(lr, by_rank)


def support_facts(players, me):
    """Участие в убийствах и вклад поддержки: tk, kp (%), obs, sen, stk; чего нет в данных — None."""
    rad = me["player_slot"] < 128
    team = [p for p in players if (p["player_slot"] < 128) == rad]
    kills = [p.get("kills") for p in team]
    tk = sum(kills) if len(team) == 5 and all(_num(k) for k in kills) else None
    k, a = me.get("kills"), me.get("assists")
    kp = round((k + a) * 100 / tk) if tk and _num(k) and _num(a) else None
    pick = lambda f: me.get(f) if _num(me.get(f)) else None
    return {"tk": tk, "kp": min(kp, 100) if kp is not None else None,
            "obs": pick("obs_placed"), "sen": pick("sen_placed"), "stk": pick("camps_stacked")}


def compact(d, row, I, by_id):
    players = [p for p in d.get("players") or [] if isinstance(p.get("player_slot"), int)]
    me = next((p for p in players if p["player_slot"] == row.get("player_slot")), None)
    if me is None:
        raise ValueError("OpenDota пока не вернул слот игрока")
    row = {**row, **{k: me[k] for k in PROJECT if row.get(k) is None and me.get(k) is not None}}
    if row.get("game_mode") is None and d.get("game_mode") is not None:  # режим — поле матча, не игрока
        row["game_mode"] = d["game_mode"]
    if row.get("radiant_win") is None and isinstance(d.get("radiant_win"), bool):
        row["radiant_win"] = d["radiant_win"]
    rad = me["player_slot"] < 128
    lh_t = me.get("lh_t") or []
    buys = {}
    for x in me.get("purchase_log") or []:
        k, when = x.get("key"), x.get("time")
        if k in buys or k not in I or not isinstance(when, (int, float)):
            continue
        cost = I[k].get("cost") or 0
        if (cost >= 1000 and when > 0) or k in TRACK_CHEAP:
            buys[k] = round(max(when, 0) / 60, 1)
    enemies = [p for p in players if (p["player_slot"] < 128) != rad]
    allies = [p for p in players if (p["player_slot"] < 128) == rad and p is not me]
    final = {by_id.get(me.get(f)) for f in INVENTORY_FIELDS} - {None}
    rec = lite(row, by_id)
    rec.pop("lite")
    rec.update({
        "hd": me.get("hero_damage"), "td": me.get("tower_damage"), "rank": me.get("rank_tier"),
        "lobby_mmr": lobby_mmr(players), "dv": DETAIL_VERSION,
        "parsed": bool(d.get("version") or any(v is not None for v in lh_t)), "lh5": [lh_t[i] for i in range(5, len(lh_t), 5)],
        "dn10": me["dn_t"][10] if len(me.get("dn_t") or []) > 10 else None,
        "lane_eff": me.get("lane_efficiency_pct"), "nt": by_id.get(me.get("item_neutral")),
        "buys": buys, "en": [p["hero_id"] for p in enemies if p.get("hero_id")], "al": [p["hero_id"] for p in allies if p.get("hero_id")],
        "eni": {str(p["hero_id"]): [by_id[p["item_%d" % i]] for i in range(6) if p.get("item_%d" % i) in by_id]
                for p in enemies if p.get("hero_id")},
        "nw": me.get("net_worth"), "gsrc": gold_sources(me), "ec": enemy_networth_leader(enemies),
        "dis": disassembled(me.get("purchase_log") or [], final, I) if any(
            me.get(field) is not None for field in INVENTORY_FIELDS[:6]) else [],
    })
    # позиция с линией из разобранного реплея — уверенная (pos); 4/5 только по золоту без линии — догадка (pos_guess):
    # ей верим лишь вместе с позицией героя (hero_pos), иначе бедная игра кора стала бы игрой поддержки
    guess = position(players, me)
    lane_known = me.get("lane_role") in (1, 2, 3)
    rec.update(pos=guess if lane_known else None, pos_guess=None if lane_known else guess)
    rec.update(support_facts(players, me))
    return rec


INVENTORY_FIELDS = ["item_%d" % i for i in range(6)] + ["backpack_%d" % i for i in range(3)] + ["item_neutral"]
# Причины золота Dota (EDOTA_GoldModifyReason): 12 — убийство героя, 13 — крипы на линии, 14 — нейтралы;
# Смерть, выкуп и продажа предметов не входят в заработок.
GOLD_KILL, GOLD_FARM = {"12"}, {"13", "14"}
GOLD_EXCLUDED = {"1", "2", "6"}


def gold_sources(me):
    """Сколько золота за матч от убийств героев, от фарма и прочего (OpenDota gold_reasons, только в разобранных)."""
    reasons = me.get("gold_reasons")
    if not isinstance(reasons, dict) or not reasons:
        return None
    out = {"kill": 0, "farm": 0, "other": 0}
    for k, v in reasons.items():
        if str(k) in GOLD_EXCLUDED or not isinstance(v, (int, float)) or v <= 0:
            continue
        out["kill" if str(k) in GOLD_KILL else "farm" if str(k) in GOLD_FARM else "other"] += int(v)
    return out


def enemy_networth_leader(enemies):
    """Враг с наибольшим итоговым нетворсом. Роль игрока из него не выводится."""
    rich = [p for p in enemies if p.get("hero_id") and isinstance(p.get("net_worth"), (int, float))]
    if not rich:
        return None
    p = max(rich, key=lambda x: x["net_worth"])
    lh_t = p.get("lh_t") or []
    return {"hero": p["hero_id"], "lh": p.get("last_hits"), "nw": p["net_worth"], "gpm": p.get("gold_per_min"),
            "k": p.get("kills"), "d": p.get("deaths"), "lh5": [lh_t[i] for i in range(5, len(lh_t), 5)]}


def _parts(key, I, depth=0):
    """Все компоненты предмета, вглубь (рецепты не в счёт)."""
    out = set()
    for c in (I.get(key) or {}).get("components") or []:
        if not c.startswith("recipe_") and depth < 4:
            out |= {c} | _parts(c, I, depth + 1)
    return out


ABSORBED_ITEMS = {"ultimate_scepter", "ultimate_scepter_2", "aghanims_shard", "moon_shard", "consumable_scepter"}


def disassembled(purchase_log, final, I):
    """Исчезнувшие снаряжения и возможные связи по покупкам компонентов."""
    buys = [(x["time"], x["key"]) for x in purchase_log
            if x.get("key") in I and isinstance(x.get("time"), (int, float))]
    buys.sort(key=lambda purchase: purchase[0])  # порядок событий внутри одной секунды остаётся как в реплее
    last_purchase = {key: index for index, (_, key) in enumerate(buys)}
    parts = {key: _parts(key, I) for key in last_purchase}
    out = []
    for key, index in last_purchase.items():
        if key in final or key in ABSORBED_ITEMS or (I[key].get("cost") or 0) < 2000 or not parts[key]:
            continue
        when = buys[index][0]
        later = [(j, t, item) for j, (t, item) in enumerate(buys) if j > index and item in final]
        if any(key in parts[item] for _, _, item in later):
            continue  # апгрейд X вошёл в итоговый Y
        suggested = None
        for j, t, item in later:
            rebought = {component for _, component in buys[index + 1:j]}
            if (parts[key] & parts[item]) - rebought:
                suggested = (t, item)
                break
        t, item = suggested or (None, None)
        out.append({"from": key, "bought": round(max(when, 0) / 60, 1), "to": item,
                    "min": round(t / 60, 1) if t is not None else None})
    return out


STAR_MMR = 154  # ширина одной звезды медали до Divine включительно


def rt_range(rt):
    """Диапазон MMR медали по rank_tier OpenDota (например 44 = Archon IV). Immortal — только нижняя граница."""
    if not isinstance(rt, int):
        return None, None
    t, s = divmod(rt, 10)
    if not 1 <= t <= 8:
        return None, None
    if t == 8:
        return 35 * STAR_MMR, None
    s = max(1, min(5, s or 1))
    floor = ((t - 1) * 5 + (s - 1)) * STAR_MMR
    return floor, floor + STAR_MMR - 1


def rt_mmr(rt):
    lo, hi = rt_range(rt)
    if lo is None:
        return None
    return lo if hi is None else (lo + hi) // 2


def mmr_block(p, matches, prof):
    """Оценка MMR: якорь Алекса ± MMR за каждую рейтинговую игру после якоря, зажатая в диапазон текущей медали.

    Неранговые игры MMR не меняют — их число показываем отдельно. Вторая, независимая оценка — средняя медаль
    лобби в последних рейтинговых играх (у OpenDota это rank_tier игроков матча)."""
    rt = prof.get("rank_tier") or 0
    medal = None
    floor, ceil = rt_range(rt)
    if floor is not None:
        t, s = divmod(rt, 10)
        medal = "%s %s" % (MEDALS[t - 1], ["I", "II", "III", "IV", "V"][s - 1]) if t < 8 and 1 <= s <= 5 else MEDALS[t - 1]
    # Игрок сервиса мог не задать якорь: считаем от нижней границы медали до следующей медали.
    anchor = p.get("mmr_anchor", floor or 0)
    p = {"mmr_per_game": 25, "mmr_target": anchor if ceil is None else ceil + 1, **p, "mmr_anchor": anchor}
    since = [m for m in matches if m["t"] >= p["anchor_time"]]
    ranked = [m for m in since if m["ranked"] and m.get("win") is not None]
    w = sum(m["win"] for m in ranked)
    lo = len(ranked) - w
    raw = p["mmr_anchor"] + p["mmr_per_game"] * (w - lo)
    est, note, note_en = raw, None, None
    if floor is not None and raw < floor:
        est, note = floor, "оценка ниже медали %s — подняли до её нижней границы" % medal
        note_en = "estimate was below the %s medal — raised to its lower bound" % medal
    elif ceil is not None and raw > ceil:
        est, note = ceil, "оценка выше медали %s — опустили до её верхней границы" % medal
        note_en = "estimate was above the %s medal — lowered to its upper bound" % medal
    last = [m for m in sorted(matches, key=lambda m: -m["t"]) if m["ranked"] and m.get("win") is not None][:30]
    wr = sum(m["win"] for m in last) / len(last) if last else None
    remaining = max(0, p["mmr_target"] - est)
    need = 0 if remaining == 0 else None
    if remaining and wr and wr > 0.5 and p["mmr_per_game"] > 0:
        need = math.ceil(remaining / p["mmr_per_game"] / (2 * wr - 1))
    last_ranked = [m for m in sorted(matches, key=lambda m: -m["t"]) if m["ranked"]][:10]
    lobby = [m["lobby_mmr"] for m in last_ranked if m.get("lobby_mmr") is not None]
    return {"anchor": p["mmr_anchor"], "anchor_time": p["anchor_time"], "est": est, "est_raw": raw, "note": note,
            "note_en": note_en,
            "w": w, "l": lo, "unranked": sum(not m["ranked"] for m in since),
            "target": p["mmr_target"], "per_game": p["mmr_per_game"], "medal": medal, "medal_floor": floor,
            "medal_ceil": ceil, "lobby_mmr": round(sum(lobby) / len(lobby)) if lobby else None,
            "lobby_n": len(lobby),
            "wr30": round(wr, 3) if wr is not None else None, "games_needed": need}


def avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def wards_of(m):
    """Варды obs + sen за матч или None (нужен разобранный реплей)."""
    if not m.get("parsed") or not (_num(m.get("obs")) or _num(m.get("sen"))):
        return None
    return (m.get("obs") or 0) + (m.get("sen") or 0)


def stacks_of(m):
    return m.get("stk") if m.get("parsed") and _num(m.get("stk")) else None


def match_pos_any(m):
    """Позиция матча для подсчёта долей: уверенная, иначе догадка 4/5, иначе None."""
    for key in ("pos", "pos_guess"):
        if m.get(key) in (1, 2, 3, 4, 5):
            return m[key]
    return None


def pos_counts_of(ms):
    """{"1": n, …, "null": n} — позиции матчей (уверенные и догадки); матчи без позиции — в "null", в знаменателе."""
    counts = {}
    for m in ms:
        x = match_pos_any(m)
        key = str(x) if x is not None else "null"
        counts[key] = counts.get(key, 0) + 1
    return counts


def hero_pos(hc, ms):
    """(позиция, источник, {позиция: матчей}) героя у игрока: своя из пула > авто > роль каталога.

    Авто считается по последним POS_WINDOW подробным матчам героя, матчи без позиции — в знаменателе:
    4/5 — только если матчей поддержки (уверенных и догадок по золоту) больше половины окна; 1–3 — самая частая
    уверенная позиция кора (из разобранных реплеев), если таких матчей хотя бы два. Иначе — каталог."""
    window = sorted(ms, key=lambda m: m["t"])[-POS_WINDOW:]
    counts = pos_counts_of(window)
    manual = hc.get("pos_manual", hc.get("pos"))  # pos — для героев, заданных в config.json вручную
    if manual in (1, 2, 3, 4, 5):
        return manual, "manual", counts
    sup = {k: counts.get(str(k), 0) for k in SUPPORT}
    if window and sum(sup.values()) * 2 > len(window):
        return min(SUPPORT, key=lambda k: (-sup[k], k)), "auto", counts
    core = {}
    for m in window:
        if m.get("pos") in (1, 2, 3):
            core[m["pos"]] = core.get(m["pos"], 0) + 1
    if core:
        best = min(core, key=lambda k: (-core[k], k))
        if core[best] >= 2:
            return best, "auto", counts
    role = hc.get("lane_role")  # главная роль пакета каталога или роль героя из config.json
    return (role, "catalog", counts) if role in (1, 2, 3) else (None, None, counts)


def match_support(m, hero_position):
    """Поддержка ли в этом матче: уверенная позиция матча (с линией из реплея), а если её нет — позиция героя.
    Догадка pos_guess сюда не идёт: бедная неразобранная игра кора остаётся игрой кора."""
    pos = m.get("pos") if m.get("pos") in (1, 2, 3, 4, 5) else hero_position
    return pos in SUPPORT


def personal_norm(values):
    """Личная норма: среднее последних NORM_WINDOW значений, None при < NORM_MIN (флагам — по играм до матча)."""
    xs = [x for x in values if x is not None][-NORM_WINDOW:]
    return (round(sum(xs) / len(xs), 1), len(xs)) if len(xs) >= NORM_MIN else (None, len(xs))


RECENT = 5  # «сейчас» в целях — среднее стольких последних игр


def goal_norm(values):
    """Норма для цели героя: среднее до NORM_WINDOW игр ДО последних RECENT (окна «норма» и «сейчас» не
    пересекаются, как baseline во флагах); нужно не меньше NORM_MIN таких игр, т. е. всего ≥ RECENT + NORM_MIN."""
    xs = [x for x in values if x is not None]
    return personal_norm(xs[:-RECENT]) if len(xs) > RECENT else (None, 0)


SUPPORT_GOALS = (  # ключ, поле ряда, подпись ru, подпись en
    ("kp", "kp", "Участие в убийствах, %", "Kill participation, %"),
    ("wards", "wards", "Вардов за игру", "Wards per game"),
    ("stacks", "stacks", "Стаков за игру", "Stacks per game"),
)


def support_goals(series):
    goals = []
    for key, field, label, label_en in SUPPORT_GOALS:
        values = [s[field] for s in series if s.get(field) is not None]
        norm, n = goal_norm(values)
        if norm is None:
            continue
        goals.append({"key": key, "label": label, "label_en": label_en, "target": norm,
                      "target_note": "личная норма, %d игр" % n, "target_note_en": "personal norm, %d games" % n,
                      "norm": None, "value": avg(values[-RECENT:]), "n": min(len(values), RECENT), "more": True})
    return goals


BUILD_WINDOW = 20    # сборка игрока — по стольким последним подробным матчам героя
BUILD_MIN = 3        # и если одно ядро начато не меньше стольких раз


def player_build(hc, bench_h, ms, I):
    """Сборка игрока на герое (design/builds-contract.md, раздел 2) или None, если ядра нет.

    Ядро матча — первый купленный предмет-кандидат героя на роли (catalog_pack.match_core). Авто: самое частое ядро
    последних BUILD_WINDOW подробных матчей, если оно в ≥ BUILD_MIN матчах (при равенстве — то, что играно позже);
    иначе default — ядро роли. Ручной выбор из пула (hc["build_manual"]) побеждает авто. catalog — есть ли у профи
    вариант с этим ядром; тайминг — варианта каталога, иначе медиана своих покупок."""
    window = sorted(ms, key=lambda m: m["t"])[-BUILD_WINDOW:]
    pool = catalog_pack.candidate_pool((bench_h or {}).get("n") or 0, (bench_h or {}).get("share"), I) if bench_h else []
    cores = [catalog_pack.match_core(m.get("buys") or {}, pool, I) for m in window]
    counts, last = {}, {}
    for i, core in enumerate(cores):
        if core:
            counts[core] = counts.get(core, 0) + 1
            last[core] = i
    manual = hc.get("build_manual")
    if isinstance(manual, str) and manual in I:
        core, source = manual, "manual"
    else:
        best = max(counts, key=lambda k: (counts[k], last[k])) if counts else None
        if best and counts[best] >= BUILD_MIN:
            core, source = best, "auto"
        else:
            core, source = hc.get("core"), "default"
    if not core:
        return None
    variant = catalog_pack.variant_of(bench_h, core, I)
    own = [m["buys"][core] for m in window if isinstance((m.get("buys") or {}).get(core), (int, float))]
    timing_from = None
    if variant is not None:
        timing = (variant.get("timing") or {}).get(core)
    elif own:
        timing = round(statistics.median(own), 1)
    else:  # своих покупок нет и варианта нет: медиана профи по роли, если она есть (профи мало, но не ноль)
        timing = ((bench_h or {}).get("timing") or {}).get(core)
        timing_from = "role" if timing is not None else None
    return {"core": core, "source": source, "n": counts.get(core, 0), "catalog": variant is not None,
            "timing": timing, **({"timing_from": timing_from} if timing_from else {})}


def hero_block(hid, hc, ms, bench_h, I, deaths_max=4, hpos=None, hpos_source=None, hpos_counts=None, build=None):
    ms = sorted(ms, key=lambda m: m["t"])
    core_key = build["core"] if build else hc["core"]
    series = []
    for m in ms:
        b = m.get("buys") or {}
        series.append({"id": m["id"], "t": m["t"], "win": m["win"], "gpm": m["gpm"], "d": m["d"],
                       "lh10": rules.lh_at(m, 10), "lh20": rules.lh_at(m, 20), "lh30": rules.lh_at(m, 30),
                       "core": b.get(core_key), "boots": b.get(hc["boots"]), "ranked": m["ranked"],
                       "pos": m.get("pos"), "kp": m.get("kp"), "wards": wards_of(m), "stacks": stacks_of(m)})
    support = hpos in SUPPORT
    # цели героя — по матчам его позиции: на 4–5 без матчей на корах, на 1–3 без матчей на поддержке
    gseries = [s for s, m in zip(series, ms) if match_support(m, hpos) == support]
    keys = ("gpm", "lh10", "lh20", "lh30", "d", "core", "boots")
    stats = lambda s: {k: avg([x[k] for x in s]) for k in keys}
    items = {}
    for m in ms:
        if m.get("win") is None:
            continue
        b = m.get("buys") or {}
        for k in set(m.get("items") or []) | set(b):
            it = I.get(k) or {}
            if not it.get("components") or (it.get("cost") or 0) < 1000:
                continue
            g = items.setdefault(k, [0, 0, []])
            g[0] += 1
            g[1] += m["win"]
            if k in b:
                g[2].append(b[k])
    items = sorted(([k, g, w, avg(t)] for k, (g, w, t) in items.items()), key=lambda x: -x[1])[:16]
    mu = {}
    for m in ms:
        if m.get("win") is None:
            continue
        for e in m.get("en") or []:
            g = mu.setdefault(e, [0, 0])
            g[0] += 1
            g[1] += m["win"]
    mu = [[e, g, w] for e, (g, w) in mu.items() if g >= 2]
    goals = []
    last5_all = gseries[-5:]
    if support:
        goals = support_goals(gseries)
    elif bench_h:
        role = rules.bench_role_note(bench_h, hc)
        role_en = rules.bench_role_note(bench_h, hc, "en")
        for mm in (10, 20, 30):
            # bench lh = [p50, p75, p90]; цель ступенчатая: сначала медиана профи, потом лучшая четверть
            q = bench_h["lh"][str(mm)]
            if None in q[:2]:
                continue
            key = "lh%d" % mm
            values = [s[key] for s in gseries if s[key] is not None]
            level, streak = rules.cs_goal(values, q[0])
            other = 1 - level
            if level == 0:
                step = "ступень 1 из 2: %d игр подряд не ниже %d — и цель станет %d (%s); засчитано %d" % (
                    rules.GOAL_STREAK, q[0], q[1], rules.GOAL_LEVELS[1], streak)
                step_en = "step 1 of 2: %d games in a row at %d or above — then the goal becomes %d (%s); counted %d" % (
                    rules.GOAL_STREAK, q[0], q[1], rules.GOAL_LEVELS_EN[1], streak)
            else:
                step = "ступень 2 из 2: вернётся к %d (%s) после %d игр подряд ниже неё; подряд ниже %d" % (
                    q[0], rules.GOAL_LEVELS[0], rules.GOAL_STREAK, streak)
                step_en = "step 2 of 2: goes back to %d (%s) after %d games in a row below it; in a row below: %d" % (
                    q[0], rules.GOAL_LEVELS_EN[0], rules.GOAL_STREAK, streak)
            goals.append({"key": key, "label": "Крипы к %d-й минуте" % mm, "target": q[level],
                          "target_note": rules.GOAL_LEVELS[level] + role, "norm": q[other],
                          "norm_note": rules.GOAL_LEVELS[other], "level": level, "streak": streak, "step_note": step,
                          "label_en": "Last hits by minute %d" % mm,
                          "target_note_en": rules.GOAL_LEVELS_EN[level] + role_en,
                          "norm_note_en": rules.GOAL_LEVELS_EN[other], "step_note_en": step_en,
                          "value": avg(values[-5:]), "n": min(len(values), 5), "more": True})
        med = build["timing"] if build else bench_h["timing"].get(hc["core"])
        if med:
            pro = not build or build["catalog"]
            by_role = build and build.get("timing_from") == "role"  # своих покупок нет: медиана профи по роли
            note = ("медиана профи" + role) if pro else                 ("мало игр профи по этой сборке — медиана роли" if by_role else "мало игр профи — сравниваем с твоими играми")
            note_en = ("pro median" + role_en) if pro else                 ("few pro games for this build — role median" if by_role else "few pro games — comparing with your own games")
            goals.append({"key": "core", "label": "%s, минута" % I.get(core_key, {}).get("dname", core_key),
                          "target": med, "target_note": note, "norm": None,
                          "label_en": "%s, minute" % I.get(core_key, {}).get("dname", core_key),
                          "target_note_en": note_en,
                          "value": avg([s["core"] for s in last5_all]), "more": False})
    goals.insert(0 if support else len(goals), {"key": "d", "label": "Смертей за игру", "target": deaths_max, "target_note": "личная цель",
                  "label_en": "Deaths per game", "target_note_en": "personal goal",
                  "norm": None, "value": avg([s["d"] for s in last5_all]), "more": False})
    for g in goals:
        g["ok"] = None if g["value"] is None else (g["value"] >= g["target"] if g["more"] else g["value"] <= g["target"])
    decided = [m for m in ms if m.get("win") is not None]
    last10 = decided[-10:]
    return {"games": len(ms), "decided": len(decided), "wins": sum(m["win"] for m in decided),
            "last10": [sum(m["win"] for m in last10), len(last10)],
            "avg": {"all": stats(series), "last10": stats(series[-10:])},
            "series": series, "items": items, "matchups": mu, "goals": goals,
            "pos": hpos, "pos_source": hpos_source, "pos_counts": hpos_counts or {}, "support": support,
            **({"build": build} if build else {})}


def list_query(aid):
    """Запрос полного списка матчей игрока с нужными полями: по нему и матчи, и пул героев."""
    return "players/%d/matches?significant=0&" % aid + "&".join("project=" + f for f in PROJECT)


def collect_player(p, cfg, H, I, by_id, bench, refetch=None, catalog_version=None, listing=None):
    refetch = refetch or set()
    aid = p["account_id"]
    path = os.path.join(DATA, "p%d.json" % aid)
    old = load(path, {})
    store = {m["id"]: m for m in old.get("matches", [])}
    state = old.get("state") or {}
    state.setdefault("req", {})
    # listing — список, уже скачанный main для выбора пула: второй раз его не просим
    rows = {row["match_id"]: row for row in (listing if listing is not None else od.get(list_query(aid)))
            if all(row.get(key) is not None for key in ("match_id", "hero_id", "start_time", "player_slot"))}
    # recentMatches и список матчей могут обновиться в разное время.
    details = {}
    refetched = set()
    # Лимит OpenDota исчерпан: остальные матчи упрутся в него же — докачка останавливается, но уже скачанное
    # сохраняется в снимок, а исключение уходит наверх только после записи (иначе следующий прогон качал бы заново).
    limit = None
    can_post = True  # 429 на заказ разбора гасит только заказы этого прогона, сбор идёт дальше
    for mid in sorted(refetch - rows.keys()):
        try:
            detail = od.get("matches/%d" % mid)
        except od.OpenDotaLimit as exc:
            limit = exc
            break
        except Exception as exc:
            print("пропуск", mid, exc)
            continue
        me = next((entry for entry in detail.get("players") or [] if entry.get("account_id") == aid), None)
        if me and me.get("hero_id") and detail.get("start_time") is not None:
            rows[mid] = {**me, "match_id": mid, **{key: detail.get(key)
                         for key in ("start_time", "duration", "radiant_win", "lobby_type", "game_mode")}}
            details[mid] = detail
    now = time.time()
    fetched = 0
    # сколько подробных матчей докачать за прогон: сервер кладёт max_fetch в конфиг игрока (первый sync — меньше)
    max_fetch = cfg.get("max_fetch")
    max_fetch = max_fetch if type(max_fetch) is int and max_fetch >= 0 else MAX_FETCH
    # перезагрузка деталей ради новой DETAIL_VERSION — только последних POS_WINDOW подробных матчей каждого героя
    # (позиции героя хватает этого окна), а не всего detail_days: бюджет OpenDota общий
    for mid, row in rows.items():  # режим из списка матчей (уже скачан): старым подробным записям, без перекачки
        rec = store.get(mid)
        if rec is not None and not rec.get("lite"):
            gm = mode_key(row).get("gm")
            if gm is not None:
                rec["gm"] = gm
    by_hero = {}
    for rec in sorted(store.values(), key=lambda r: -r["t"]):
        if not rec.get("lite") and rules.ordinary(rec):
            by_hero.setdefault(rec["hero"], []).append(rec["id"])
    migratable = {mid for ids in by_hero.values() for mid in ids[:POS_WINDOW]}
    for mid, row in sorted(rows.items(), key=lambda pair: (pair[0] not in refetch, -pair[0])):
        hid = str(row.get("hero_id"))
        age = (now - row["start_time"]) / 86400
        rec = store.get(mid)
        if rec is None or rec.get("lite"):
            store[mid] = lite(row, by_id)
        if mid not in refetch and mode_key(row):  # особый режим (Turbo и др.): подробности не качаем, бюджет OpenDota общий
            continue
        migrate = rec and not rec.get("lite") and rec.get("dv") != DETAIL_VERSION and mid in migratable
        if mid not in refetch and (hid not in cfg["heroes"] or (age > cfg["detail_days"] and not migrate)):
            continue
        recent = age <= cfg["parse_request_days"]
        need = mid in refetch or rec is None or rec.get("lite") or migrate or (
            not rec.get("parsed") and recent and now - rec.get("fetched", 0) > 3 * 3600)
        if not need or (mid not in refetch and fetched >= max_fetch):
            continue
        fetched += 1
        if limit is not None:
            break
        try:
            updated = compact(details.get(mid) or od.get("matches/%d" % mid), row, I, by_id)
        except od.OpenDotaLimit as exc:
            limit = exc
            break
        except Exception as e:  # noqa: BLE001 — сохраняем lite и пробуем следующий матч
            print("пропуск", mid, e)
            continue
        if rec and rec.get("parsed") and not updated["parsed"]:
            # разбор пропал из ответа OpenDota: старую запись не портим, но новые поля дописываем и dv поднимаем,
            # иначе миграция качала бы этот матч каждый прогон
            rec.update({k: updated.get(k) for k in ("tk", "kp", "pos_guess") if rec.get(k) is None})
            rec["dv"] = DETAIL_VERSION
            continue
        updated["fetched"] = int(now)
        store[mid] = updated
        if mid in refetch:
            refetched.add(mid)
        if can_post and not updated["parsed"] and recent and str(mid) not in state["req"]:
            try:
                od.post("request/%d" % mid)
                state["req"][str(mid)] = int(now)
            except od.OpenDotaLimit as exc:
                can_post = False
                print("разбор не заказан, лимит:", exc)
            except Exception as e:  # noqa: BLE001
                print("разбор не заказан", mid, e)
    state["req"] = {k: v for k, v in state["req"].items() if now - v < 30 * 86400}

    matches = sorted(store.values(), key=lambda m: m["t"])
    hname = lambda h: H.get(h, {}).get("name", str(h))
    iname = lambda k: I.get(k, {}).get("dname", k)
    # цели, сборка и позиция героя — только по обычным играм: в Turbo золото и опыт ускорены, Ability Draft и др. не про норму
    detailed = {hid: [m for m in matches if str(m["hero"]) == hid and not m.get("lite") and rules.ordinary(m)]
                for hid in cfg["heroes"]}
    positions = {hid: hero_pos(hc, detailed[hid]) for hid, hc in cfg["heroes"].items()}
    # сборка игрока: у поддержки (4–5) ядра нет, у кора — по последним подробным матчам героя
    builds = {hid: None if positions[hid][0] in SUPPORT else
              player_build(hc, (bench.get("heroes") or {}).get(hid), detailed[hid], I)
              for hid, hc in cfg["heroes"].items()}
    hist, shist = {}, {}
    for m in matches:
        hid = str(m["hero"])
        if m.get("lite") or hid not in cfg["heroes"]:
            continue
        if not rules.ordinary(m):  # особый режим: флагов нет, личные нормы не трогает
            m["flags"], m["rv"] = [], rules.RULES_VERSION
            continue
        support = match_support(m, positions[hid][0])
        prev = hist.setdefault(hid, [])
        base = int(statistics.median(prev[-20:])) if len(prev) >= 5 else None
        sprev = shist.setdefault(hid, {"kp": [], "wards": [], "stacks": []})
        norms = {k: personal_norm(v)[0] for k, v in sprev.items()}
        tmp = dict(m, en_names=[H.get(e, {}).get("key") for e in m.get("en") or []])
        if m.get("ec"):
            tmp["ec"] = dict(m["ec"], key=H.get(m["ec"]["hero"], {}).get("key"))
        m["flags"] = rules.flags(tmp, cfg["heroes"][hid], (bench.get("heroes") or {}).get(hid), base,
                                 lambda k: hname(next((i for i, h in H.items() if h["key"] == k), k)), iname,
                                 support=support, norms=norms, build=builds[hid])
        m["rv"] = rules.RULES_VERSION
        if support:
            for key, value in (("kp", m.get("kp")), ("wards", wards_of(m)), ("stacks", stacks_of(m))):
                if value is not None:
                    sprev[key].append(value)
        elif m.get("gpm") is not None:
            prev.append(m["gpm"])

    prof = None
    if limit is None:
        try:
            prof = od.get("players/%d" % aid, ttl=PROFILE_TTL)
        except od.OpenDotaLimit as exc:
            limit = exc
    if prof is None:  # профиль недоступен из-за лимита: последний из кэша, иначе медаль и имя из прежнего снимка
        prof = od.cached("players/%d" % aid) or {}
    deaths_max = (cfg.get("goals") or {}).get("deaths_max", 4)
    heroes = {hid: hero_block(hid, hc, detailed[hid], (bench.get("heroes") or {}).get(hid), I, deaths_max,
                              *positions[hid], build=builds[hid])
              for hid, hc in cfg["heroes"].items()}
    # позиции подробных матчей за 60 дней; без позиции — "null" (в знаменателе, как у героя)
    pos_counts = pos_counts_of([m for m in matches if not m.get("lite") and rules.ordinary(m)
                                and now - m["t"] <= 60 * 86400])
    out = {"account_id": aid, "name": p["name"], "updated": int(now), "rules_version": rules.RULES_VERSION,
           "overview": {"games": len(matches), "decided": sum(m.get("win") is not None for m in matches),
                        "wins": sum(m.get("win") is True for m in matches),
                        "mmr": mmr_block(p, matches, prof), "pos_counts": pos_counts},
           "heroes": heroes, "matches": matches[::-1], "state": state}
    info = (prof or {}).get("profile") or {}
    shown = {k: info[src] for k, src in (("name", "personaname"), ("avatar", "avatarmedium"))
             if isinstance(info.get(src), str)}
    if shown:
        out["profile"] = shown
    if not prof:
        if (old.get("overview") or {}).get("mmr") is not None:
            out["overview"]["mmr"] = old["overview"]["mmr"]
        if old.get("profile"):
            out["profile"] = old["profile"]
    if catalog_version is not None:  # ключ идёт после profile, как раньше; снимок пишется один раз
        out["catalog_version"] = catalog_version
    save(path, out)
    print("игрок %d: матчей %d, загружено деталей %d, разобрано %d" % (
        aid, len(matches), fetched, sum(1 for m in matches if m.get("parsed"))))
    if limit is not None:
        raise limit
    return out, refetched


def catalog_mode(cfg):
    """Папка каталога, если в конфиге есть catalog и в нём лежит current.json; иначе None."""
    root = cfg.get("catalog")
    return root if root and os.path.exists(os.path.join(root, "current.json")) else None


def catalog_pool(cfg, root, limit=5, listing=None):
    """Пул игрока из каталога: до limit героев с пакетом по числу игр за POOL_DAYS суток.
    listing — {account_id: полный список матчей (list_query)}: из него берутся герои и роли, отдельного запроса за
    60 суток нет; без него список спрашивается здесь же.
    Возвращает (версия, {hid: hcfg}, {hid: bench_h})."""
    folder, index = catalog_pack.load_current(root)
    if cfg.get("pool"):  # свой список игрока из кабинета: OpenDota не спрашиваем, роль — его или главная героя
        heroes, bench = manual_pool(cfg["pool"], folder, index)
        if heroes:  # все его герои пропали из каталога — работаем как авто, а не с пустым конфигом
            return index["version"], heroes, bench
    games, roles = {}, {}
    since = time.time() - POOL_DAYS * 86400
    for p in cfg["players"]:
        rows = listing[p["account_id"]] if listing is not None else od.get(list_query(p["account_id"]))
        for r in rows:
            start = r.get("start_time")
            if not _num(start) or start < since or mode_key(r):  # особые режимы героя в пул не приносят
                continue
            hid = r.get("hero_id")
            if hid is None:
                continue
            games[hid] = games.get(hid, 0) + 1
            if r.get("lane_role") is not None:
                counts = roles.setdefault(hid, {})
                counts[r["lane_role"]] = counts.get(r["lane_role"], 0) + 1
    heroes, bench = {}, {}
    for hid in sorted(games, key=lambda h: (-games[h], h)):
        if len(heroes) >= limit:
            break
        pack = catalog_pack.load_hero(folder, hid) if str(hid) in index.get("heroes", {}) else None
        if pack is None:
            continue
        counts = roles.get(hid) or {}
        role = min(counts, key=lambda r: (-counts[r], r)) if counts else None
        heroes[str(hid)], bench_h = catalog_pack.hero_config(pack, role)
        if bench_h:
            bench[str(hid)] = bench_h
    return index["version"], heroes, bench


def manual_pool(pool, folder, index, limit=8):
    """Пул, выбранный игроком: порядок его, герои без пакета в каталоге пропускаются."""
    heroes, bench = {}, {}
    for item in pool:
        hid = item.get("hero_id") if isinstance(item, dict) else None
        if type(hid) is not int or str(hid) in heroes or str(hid) not in index.get("heroes", {}):
            continue
        pack = catalog_pack.load_hero(folder, hid)
        if pack is None:
            continue
        pos = item.get("pos", item.get("role"))
        pos = pos if pos in (1, 2, 3, 4, 5) else None
        build = item.get("build") if isinstance(item.get("build"), str) and item["build"] else None
        heroes[str(hid)], bench_h = catalog_pack.hero_config(pack, pos if pos in (1, 2, 3) else None, build)
        if pos is not None:
            heroes[str(hid)]["pos_manual"] = pos
        if build:
            heroes[str(hid)]["build_manual"] = build
        if bench_h:
            bench[str(hid)] = bench_h
        if len(heroes) >= limit:
            break
    return heroes, bench


def main():
    cfg = load(os.environ.get("DOTA_CONFIG") or os.path.join(ROOT, "config.json"), None)
    cfg_path = os.environ.get("DOTA_CONFIG") or os.path.join(ROOT, "config.json")
    args = sys.argv[1:]
    refetch = set()
    if "--refetch" in args:
        value = args[args.index("--refetch") + 1]
        refetch = {int(x) for x in value.split(",") if x}
    os.makedirs(DATA, exist_ok=True)
    H, I, by_id = constants()
    cat_root = catalog_mode(cfg)
    listing = None
    if cat_root:  # герои и эталоны игрока из каталога: explorer не нужен
        # один запрос списка матчей на игрока на пул героев и на сбор матчей (раньше — два: за 60 суток и полный)
        listing = {p["account_id"]: od.get(list_query(p["account_id"])) for p in cfg["players"]}
        version, cfg["heroes"], bench_heroes = catalog_pool(cfg, cat_root, listing=listing)
        cfg["catalog_version"] = version
        bench = {"updated": int(time.time()), "source": "catalog " + version, "catalog_version": version,
                 "heroes": bench_heroes}
        save(os.path.join(DATA, "bench.json"), bench)
        od.atomic_write_json(cfg_path, cfg, ensure_ascii=False)
    else:
        try:
            bench = update_bench(cfg, force="--bench" in sys.argv)
        except od.OpenDotaLimit:
            raise
        except Exception as e:  # noqa: BLE001
            print("эталоны не обновлены:", e)
            bench = load(os.path.join(DATA, "bench.json"), {})
    used_i, players = set(), []
    loaded = set()
    hero_pos_of, build_of = {}, {}
    for p in cfg["players"]:
        out, done = collect_player(p, cfg, H, I, by_id, bench, refetch,
                                   cfg["catalog_version"] if cat_root else None,
                                   listing[p["account_id"]] if listing else None)
        loaded.update(done)
        players.append({"account_id": p["account_id"], "name": p["name"]})
        for m in out["matches"]:
            used_i.update((m.get("items") or []) + list((m.get("buys") or {}).keys()) + [m.get("nt")])
            for its in (m.get("eni") or {}).values():
                used_i.update(its)
        for hid, hb in out["heroes"].items():
            used_i.update(x[0] for x in hb["items"])
            hero_pos_of.setdefault(hid, (hb.get("pos"), hb.get("pos_source")))
            if hb.get("build"):
                build_of.setdefault(hid, hb["build"])
    if cat_root and build_of:  # у авторского героя со сборкой, описанной в пакете, этапы оверлея — её
        folder = catalog_pack.load_current(cat_root)[0]
        swapped = False
        for hid, b in build_of.items():
            stages = catalog_pack.stages_for(catalog_pack.load_hero(folder, hid) or {}, b["core"])
            if stages is not None and cfg["heroes"][hid].get("stages") != stages:
                cfg["heroes"][hid]["stages"] = stages
                swapped = True
        if swapped:
            od.atomic_write_json(cfg_path, cfg, ensure_ascii=False)
    for hc in cfg["heroes"].values():
        used_i.update(hc["key_items"])
    used_i.update(b["core"] for b in build_of.values())
    const = {"hero_order": list(cfg["heroes"]), "heroes": {str(h): [v["name"], v["img"]] for h, v in H.items()},
             "items": {k: [I[k].get("dname", k), (I[k].get("img") or "").split("?")[0]] for k in used_i if k in I},
             "costs": {k: I[k].get("cost") for k in [k for hc in cfg["heroes"].values() for k in hc["key_items"]]
                       + [b["core"] for b in build_of.values()] if k in I and I[k].get("cost")},
             "cfg_heroes": {hid: {"core": build_of[hid]["core"] if hid in build_of else hc["core"],
                                  "boots": hc["boots"], "lane_role": hc["lane_role"],
                                  "pos": hero_pos_of.get(hid, (None, None))[0],
                                  "pos_source": hero_pos_of.get(hid, (None, None))[1]}
                            for hid, hc in cfg["heroes"].items()}}
    save(os.path.join(DATA, "const.json"), const)
    save(os.path.join(DATA, "index.json"), {"updated": int(time.time()), "players": players})
    if refetch:
        print("refetched:", json.dumps(sorted(loaded)))


if __name__ == "__main__":
    try:
        main()
    except od.OpenDotaLimit as exc:  # без трассировки: сервер кладёт хвост stderr в ошибку задачи
        sys.exit(str(exc))
