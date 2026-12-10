"""Жёсткие правила разбора катки. Ноль токенов: только факты матча, эталоны профи и личная норма.

Каждый флаг: id правила, уровень (bad / warn / good / info), текст на русском и ev — факты,
на которые он опирается. Модель обязана ссылаться только на эти id и ключи ev.
Меняешь правило — поднимай RULES_VERSION, чтобы A/B сравнивал честно.
"""

RULES_VERSION = "r7"  # r2: R-CSTOTAL для неразобранных реплеев; r3: подписи «медиана профи / лучшая четверть профи»,
                      # ступенчатая цель по крипам (cs_goal); r4: R-GOLDSRC, R-CARRY, R-DISASSEMBLE (05.12)
                      # r6: фактическая роль и пропуски эталонов, оценка крипов после 30, равные тайминги
                      # r7: позиции 4–5 — без кор-флагов, R-KP / R-WARDS / R-STACKS (09.12)
# Внутренние имена героев OpenDota (npc_dota_hero_<имя>) — они не меняются при переименованиях.
# Режимы игры OpenDota (constants/game_mode), в которых темп и правила обычные: цели, флаги и сборка считаются только по ним.
# 0 — режим неизвестен (старые записи), 1 All Pick, 2 Captains Mode, 3 Random Draft, 4 Single Draft, 5 All Random,
# 8 Reverse CM, 12 Least Played, 13 Limited Heroes, 14 Compendium, 16 Captains Draft, 17 Balanced Draft, 22 All Draft.
# Вне списка — Turbo 23 (золото и опыт ускорены), Ability Draft 18, Mid Only 11, 1v1 Mid 21, ARDM 20, Event 19, Mutation 24,
# Custom 15, Diretide 7, Greeviling 9, Intro 6, Tutorial 10, Coaches Challenge 25 и любые новые. Копия — server/usage.py.
ORDINARY_MODES = frozenset({0, 1, 2, 3, 4, 5, 8, 12, 13, 14, 16, 17, 22})


def ordinary(m):
    """Обычная ли игра: у матча нет game_mode (старые записи и обычные режимы: ключ gm пишется только для особых)
    или он в ORDINARY_MODES."""
    gm = m.get("gm")
    return gm is None or gm in ORDINARY_MODES


EVASION_HEROES = {"phantom_assassin", "windrunner", "brewmaster"}
EVASION_ITEMS = {"butterfly"}
TRUE_STRIKE = {"monkey_king_bar", "bloodthorn"}
INVIS_HEROES = {"riki", "bounty_hunter", "clinkz", "weaver", "nyx_assassin", "sand_king"}
INVIS_ITEMS = {"invis_sword", "silver_edge", "glimmer_cape"}
DETECTION = {"dust", "gem", "ward_sentry", "ward_dispenser"}
DISABLERS = {
    "lion", "shadow_shaman", "lina", "earthshaker", "tidehunter", "magnataur", "enigma", "mars", "bane",
    "doom_bringer", "faceless_void", "sven", "skywrath_mage", "obsidian_destroyer", "grimstroke",
    "elder_titan", "spirit_breaker", "centaur", "slardar", "ogre_magi", "kunkka", "puck", "silencer",
    "disruptor", "rubick", "batrider", "legion_commander", "beastmaster", "void_spirit", "storm_spirit",
    "pudge", "witch_doctor", "jakiro", "warlock", "treant", "shadow_demon", "primal_beast", "axe",
    "chaos_knight", "dragon_knight", "nyx_assassin", "sand_king", "vengefulspirit", "dark_seer",
}
HEALERS_STRONG = {"huskar", "alchemist", "necrolyte", "undying"}
HEALERS = HEALERS_STRONG | {"life_stealer", "slark", "oracle", "omniknight", "abaddon", "wisp", "dazzle", "chen", "treant"}
ANTI_HEAL = {"skadi", "spirit_vessel", "shivas_guard"}
# Только для подсказок драфта и оверлея (флаги разбора их не используют, RULES_VERSION не менялся).
PHYSICAL_HEROES = {
    "sven", "phantom_assassin", "juggernaut", "troll_warlord", "ursa", "slark", "faceless_void", "life_stealer",
    "monkey_king", "chaos_knight", "drow_ranger", "medusa", "luna", "lycan", "sniper",
}
SINGLE_TARGET_DISABLES = {  # стан или хекс точно в цель: Linken's сбивает
    "lion", "shadow_shaman", "bane", "doom_bringer", "skywrath_mage", "dragon_knight", "sven", "legion_commander",
    "ogre_magi", "vengefulspirit", "chaos_knight", "tiny", "rubick", "mars", "axe", "nyx_assassin",
}

BAD, WARN, GOOD, INFO = "bad", "warn", "good", "info"


def fmt(x, lang="ru"):
    text = "%.1f" % x if isinstance(x, float) else str(x)
    return text.replace(".", ",") if lang == "ru" else text


def kfmt(x):
    """30881 → «30.9k»."""
    return "%.1fk" % (x / 1000) if x >= 1000 else str(x)


def deaths_word(n):
    if n % 10 == 1 and n % 100 != 11:
        return "смерть"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "смерти"
    return "смертей"


def deaths_word_en(n):
    return "death" if n == 1 else "deaths"


def pro_lh_at(lh, minute, col):
    """Темп крипов по доступным точкам 0/10/20/30 (col 0 = p50, 1 = p75, 2 = p90)."""
    pts = [(0, 0)] + [(t, q[col]) for t in (10, 20, 30)
                     if (q := lh.get(str(t))) and len(q) > col and q[col] is not None]
    if len(pts) == 1:
        return None
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if minute <= t1:
            return v0 + (v1 - v0) * (minute - t0) / (t1 - t0)
    (t0, v0), (t1, v1) = pts[-2], pts[-1]
    return v1 + (v1 - v0) * (minute - t1) / (t1 - t0)


GOAL_STREAK = 5
GOAL_LEVELS = ("медиана профи", "лучшая четверть профи")
GOAL_LEVELS_EN = ("pro median", "pro top quarter")


def cs_goal(values, p50, n=GOAL_STREAK):
    """Ступенчатая цель по крипам к минуте (решение Алекса 04.12.2026).

    values — крипы к этой минуте по разобранным играм в порядке времени (None пропускаются).
    Ступень 0: цель — медиана профи (p50). n игр подряд не ниже p50 → ступень 1: цель — лучшая четверть (p75).
    На ступени 1 n игр подряд ниже p50 → обратно на ступень 0.
    Возвращает (ступень, сколько игр подряд уже засчитано к следующему переходу)."""
    level, streak = 0, 0
    for v in values:
        if v is None:
            continue
        hit = v >= p50 if level == 0 else v < p50
        streak = streak + 1 if hit else 0
        if streak >= n:
            level, streak = 1 - level, 0
    return level, streak


def lh_at(m, minute):
    """Крипы к минуте из ряда «каждые 5 минут» (индекс 0 = 5-я минута)."""
    i = minute // 5 - 1
    s = m.get("lh5") or []
    return s[i] if 0 <= i < len(s) else None


ROLE_NAMES = {1: "лёгкая линия", 2: "мид", 3: "сложная линия", 4: "лес"}
ROLE_NAMES_EN = {1: "safe lane", 2: "mid", 3: "offlane", 4: "jungle"}


def bench_role_note(bench, hcfg, lang="ru"):
    if "lane_role" not in bench or bench["lane_role"] == hcfg.get("lane_role"):
        return ""
    if lang == "en":
        return " (benchmark: %s)" % ROLE_NAMES_EN.get(bench["lane_role"], "role unknown")
    return " (эталон: %s)" % ROLE_NAMES.get(bench["lane_role"], "роль неизвестна")


# Флаги, которые на позициях 4–5 не выдаются: фарм, предметы и золото кора.
CORE_ONLY = {"R-CS10", "R-CS20", "R-CS30", "R-CSTOTAL", "R-CORE", "R-BOOTS", "R-GPM", "R-CARRY", "R-GOLDSRC",
             "R-EVASION", "R-CONTROL"}


def support_flags(m, norms, add, dur_min):
    """Флаги поддержки: участие в убийствах, варды, стаки — против личной нормы (norms: kp / wards / stacks)."""
    kp, base = m.get("kp"), norms.get("kp")
    if isinstance(kp, (int, float)):
        if base is not None and kp <= base - 15:
            add("R-KP", WARN, ("Участие в убийствах %d %% — ниже твоей нормы на этом герое (%s %%)." % (kp, fmt(base)),
                               "Kill participation %d%% — below your usual on this hero (%s%%)." % (kp, fmt(base, "en"))),
                kp=kp, baseline=base)
        elif base is not None and kp >= base + 10 and kp >= 50:
            add("R-KP", GOOD, ("Участие в убийствах %d %% — выше твоей нормы (%s %%)." % (kp, fmt(base)),
                               "Kill participation %d%% — above your usual (%s%%)." % (kp, fmt(base, "en"))),
                kp=kp, baseline=base)
        elif base is None and kp < 35 and dur_min >= 20:
            add("R-KP", WARN, ("Участие в убийствах всего %d %%: поддержка нужна в драках команды." % kp,
                               "Kill participation only %d%%: your team needs its support in fights." % kp), kp=kp)
    if not m.get("parsed"):
        return
    obs, sen = m.get("obs"), m.get("sen")
    if isinstance(obs, (int, float)) or isinstance(sen, (int, float)):
        wards, base = (obs or 0) + (sen or 0), norms.get("wards")
        ev = {"wards": wards, "obs": obs, "sen": sen}
        if base is not None:
            ev["baseline"] = base
        if dur_min >= 15 and (wards == 0 or (base is not None and wards <= base * 0.6)):
            tail = " (твоя норма %s)" % fmt(base) if base is not None else ""
            tail_en = " (your usual: %s)" % fmt(base, "en") if base is not None else ""
            add("R-WARDS", WARN, ("Вардов за игру: %d (обзор %s, сентри %s)%s." % (wards, obs or 0, sen or 0, tail),
                                  "Wards placed: %d (observer %s, sentry %s)%s." % (wards, obs or 0, sen or 0, tail_en)),
                **ev)
        elif base is not None and wards >= base * 1.3 and wards >= 5:
            add("R-WARDS", GOOD, ("Вардов за игру: %d — больше твоей нормы (%s)." % (wards, fmt(base)),
                                  "Wards placed: %d — more than your usual (%s)." % (wards, fmt(base, "en"))), **ev)
    stk, base = m.get("stk"), norms.get("stacks")
    if isinstance(stk, (int, float)) and dur_min >= 20:
        ev = {"stacks": stk}
        if base is not None:
            ev["baseline"] = base
        if stk == 0:
            add("R-STACKS", WARN, ("Ни одного стака за %d минут." % round(dur_min),
                                   "No camps stacked in %d minutes." % round(dur_min)), **ev)
        elif stk >= max(3, base or 0):
            tail = " (твоя норма %s)" % fmt(base) if base is not None else ""
            tail_en = " (your usual: %s)" % fmt(base, "en") if base is not None else ""
            add("R-STACKS", GOOD, ("Стаков: %d%s." % (stk, tail), "Camps stacked: %d%s." % (stk, tail_en)), **ev)


def flags(m, hcfg, bench, baseline_gpm, hname, iname, support=False, norms=None, build=None):
    """m — компактная запись матча; hcfg — настройки героя; bench — эталоны профи по герою (или None);
    baseline_gpm — медиана GPM прошлых игр на герое (или None); hname/iname — имена для текста.
    support — матч сыгран на позиции 4–5: кор-флаги (CORE_ONLY) не выдаются, эталон кор-роли не применяется,
    добавляются флаги поддержки против личной нормы norms ({kp, wards, stacks} или None).
    Текст флага — русский в text и английский в text_en (язык игрока выбирает сайт); старые данные без text_en
    показываются по-русски.
    build — сборка игрока на герое ({core, timing, catalog}, collect.player_build): R-CORE сравнивает с её ядром и
    таймингом; без неё (старые вызовы) — с core героя и медианой профи."""
    out = []

    def add(rid, sev, text, **ev):
        if support and rid in CORE_ONLY:
            return
        ru, en = text
        out.append({"id": rid, "sev": sev, "text": ru, "text_en": en, "ev": ev})

    if support:
        bench = None  # эталон кор-роли к поддержке не подходит: ни крипов, ни таймингов, ни смертей «у профи»

    mine = set(m.get("items") or []) | set((m.get("buys") or {}).keys())
    enemies = m.get("en_names") or []
    enemy_items = set(i for its in (m.get("eni") or {}).values() for i in its)
    dur_min = (m.get("dur") or 0) / 60

    if not m.get("parsed"):
        add("R-NODATA", INFO, ("Реплей не разобран: нет крипов по минутам и таймингов предметов.",
                               "Replay not parsed: no per-minute last hits or item timings."))

    role = bench_role_note(bench or {}, hcfg)
    role_en = bench_role_note(bench or {}, hcfg, "en")
    if bench:
        for minute in (10, 20, 30):
            v = lh_at(m, minute)
            p = (bench.get("lh") or {}).get(str(minute))
            if v is None or not p or None in p[:2] or dur_min < minute:
                continue
            p50, p75 = p[0], p[1]
            if v < p50:
                add("R-CS%d" % minute, WARN, (
                    "Крипы к %d-й: %d (медиана профи %d, лучшая четверть профи %d)%s." % (minute, v, p50, p75, role),
                    "Last hits at %d min: %d (pro median %d, pro top quarter %d)%s." % (minute, v, p50, p75, role_en)),
                    **{"lh%d" % minute: v, "pro_p50": p50, "pro_p75": p75})
            elif v >= p75:
                add("R-CS%d" % minute, GOOD, (
                    "Крипы к %d-й: %d — уровень лучшей четверти профи (%d)%s." % (minute, v, p75, role),
                    "Last hits at %d min: %d — pro top-quarter level (%d)%s." % (minute, v, p75, role_en)),
                    **{"lh%d" % minute: v, "pro_p75": p75})

        lh = bench.get("lh") or {}
        anchors = ("10", "20") if dur_min <= 20 else ("20", "30")
        if (not m.get("parsed") and dur_min >= 15 and m.get("lh") is not None
                and all(lh.get(t) and None not in lh[t][:2] for t in anchors)):
            p50, p75 = round(pro_lh_at(lh, dur_min, 0)), round(pro_lh_at(lh, dur_min, 1))
            mins = round(dur_min)
            estimate = "оценка по темпу 20–30 минут: " if dur_min > 30 else ""
            estimate_en = "estimated from the 20–30 min pace: " if dur_min > 30 else ""
            header = "Крипы за всю игру: %d за %d мин" % (m["lh"], mins)
            header_en = "Total last hits: %d in %d min" % (m["lh"], mins)
            if m["lh"] < p50:
                label = ("оценка по темпу 20–30 минут: %d по медиане профи, %d по лучшей четверти"
                         if estimate else "медиана профи %d, лучшая четверть профи %d") % (p50, p75)
                label_en = ("estimated from the 20–30 min pace: %d at pro median, %d at pro top quarter"
                            if estimate else "pro median %d, pro top quarter %d") % (p50, p75)
                add("R-CSTOTAL", WARN, ("%s (%s)%s." % (header, label, role),
                                        "%s (%s)%s." % (header_en, label_en, role_en)),
                    lh=m["lh"], minutes=mins, pro_p50=p50, pro_p75=p75)
            elif m["lh"] >= p75:
                add("R-CSTOTAL", GOOD, ("%s — уровень лучшей четверти профи (%s%d)%s." % (header, estimate, p75, role),
                                        "%s — pro top-quarter level (%s%d)%s." % (header_en, estimate_en, p75, role_en)),
                    lh=m["lh"], minutes=mins, pro_p75=p75)

        timing = bench.get("timing") or {}
        buys = m.get("buys") or {}
        core_key, core_med, own = hcfg.get("core"), timing.get(hcfg.get("core")), False
        if build and build.get("core"):  # сборка игрока: тайминг варианта каталога или, без профи, его собственный
            core_key, core_med = build["core"], build.get("timing")
            own = build.get("catalog") is False and build.get("timing_from") != "role"
        for rid, key, med in (("R-CORE", core_key, core_med), ("R-BOOTS", hcfg.get("boots"), timing.get(hcfg.get("boots")))):
            t = buys.get(key)
            if t is None or med is None:
                continue
            who, who_en = ("обычно у тебя", "you usually") if own and rid == "R-CORE" else ("у профи", "pros")
            ev = {"item": key, "minute": t, "pro_median": med, **({"own": True} if own and rid == "R-CORE" else {})}
            if t > med + 2:
                add(rid, WARN, ("%s на %s-й минуте (%s %s)%s." % (iname(key), fmt(t), who, fmt(med), role),
                                "%s at min %s (%s: %s)%s." % (iname(key), fmt(t, "en"), who_en, fmt(med, "en"), role_en)),
                    **ev)
            elif t <= med:
                label = ("быстрее " + ("обычного" if own and rid == "R-CORE" else "профи")) if t < med else (
                    "на уровне " + ("твоей медианы" if own and rid == "R-CORE" else "медианы профи"))
                label_en = ("faster than " + ("usual" if own and rid == "R-CORE" else "pros")) if t < med else (
                    "on " + ("your median" if own and rid == "R-CORE" else "the pro median"))
                add(rid, GOOD, ("%s на %s-й минуте — %s (%s)%s." % (iname(key), fmt(t), label, fmt(med), role),
                                "%s at min %s — %s (%s)%s." % (iname(key), fmt(t, "en"), label_en, fmt(med, "en"),
                                                               role_en)),
                    **ev)

    d = m.get("d")
    dw = ((bench or {}).get("deaths") or {})
    if d is not None and d >= 7:
        known = {k: dw[k] for k in ("win", "loss") if dw.get(k) is not None}
        parts = [fmt(v) + (" в победах" if k == "win" else " в поражениях") for k, v in known.items()]
        parts_en = [fmt(v, "en") + (" in wins" if k == "win" else " in losses") for k, v in known.items()]
        tail = " У профи на этом герое: %s%s." % (", ".join(parts), role) if parts else ""
        tail_en = " Pros on this hero: %s%s." % (", ".join(parts_en), role_en) if parts_en else ""
        add("R-DEATHS", BAD, ("%d %s.%s" % (d, deaths_word(d), tail), "%d %s.%s" % (d, deaths_word_en(d), tail_en)),
            deaths=d, **{"pro_" + k: v for k, v in known.items()})
    elif d is not None and d <= 3 and dur_min >= 20:
        add("R-DEATHS", GOOD, ("Всего %d %s — так и выигрываются игры." % (d, deaths_word(d)),
                               "Only %d %s — that's how games get won." % (d, deaths_word_en(d))), deaths=d)

    if baseline_gpm and m.get("gpm") is not None:
        diff = (m["gpm"] - baseline_gpm) / baseline_gpm
        if diff >= 0.10:
            add("R-GPM", GOOD, ("GPM %d — на %d %% выше твоей нормы (%d)." % (m["gpm"], round(diff * 100), baseline_gpm),
                                "GPM %d — %d%% above your usual (%d)." % (m["gpm"], round(diff * 100), baseline_gpm)),
                gpm=m["gpm"], baseline=baseline_gpm)
        elif diff <= -0.15:
            add("R-GPM", WARN, ("GPM %d — на %d %% ниже твоей нормы (%d)." % (m["gpm"], round(-diff * 100), baseline_gpm),
                                "GPM %d — %d%% below your usual (%d)." % (m["gpm"], round(-diff * 100), baseline_gpm)),
                gpm=m["gpm"], baseline=baseline_gpm)

    ev_names = [hname(h) for h in enemies if h in EVASION_HEROES]
    if (ev_names or enemy_items & EVASION_ITEMS) and not mine & TRUE_STRIKE and dur_min > 25:
        who = ", ".join(ev_names) or "Butterfly у врага"
        who_en = ", ".join(ev_names) or "enemy Butterfly"
        add("R-EVASION", WARN, ("У врага уклонение (%s), а MKB или Bloodthorn не было." % who,
                                "The enemy has evasion (%s) and you had no MKB or Bloodthorn." % who_en), threat=who)

    inv_names = [hname(h) for h in enemies if h in INVIS_HEROES]
    inv_items = enemy_items & INVIS_ITEMS
    if (inv_names or inv_items) and m.get("parsed"):  # без реплея покупки Dust не видны
        if not mine & DETECTION:
            who = ", ".join(inv_names + [iname(i) for i in sorted(inv_items)])
            add("R-INVIS", WARN, ("У врага невидимость (%s), а Dust или Gem не покупал." % who,
                                  "The enemy has invisibility (%s) and you didn't buy Dust or Gem." % who), threat=who)

    dis = [hname(h) for h in enemies if h in DISABLERS]
    if len(dis) >= 3 and "black_king_bar" not in mine and d is not None and d >= 6:
        add("R-CONTROL", WARN, (
            "У врага %d героев с сильным контролем (%s), BKB не было, смертей %d." % (len(dis), ", ".join(dis), d),
            "The enemy has %d heroes with heavy control (%s), no BKB, %d deaths." % (len(dis), ", ".join(dis), d)),
            disablers=len(dis), deaths=d)

    gs = m.get("gsrc")
    if gs and dur_min >= 10:
        earned = gs["kill"] + gs["farm"] + gs["other"]
        if earned > 0:
            share = gs["kill"] / earned
            kill_gpm, farm_gpm = round(gs["kill"] / dur_min), round(gs["farm"] / dur_min)
            text = "Золото: %d %% от убийств героев (%d GPM), фарм крипов и леса — %d GPM." % (
                round(share * 100), kill_gpm, farm_gpm)
            text_en = "Gold: %d%% from hero kills (%d GPM), creep and jungle farm — %d GPM." % (
                round(share * 100), kill_gpm, farm_gpm)
            add("R-GOLDSRC", INFO, (text, text_en),
                kill_gpm=kill_gpm, farm_gpm=farm_gpm, kill_share=round(share * 100))

    ec = m.get("ec")
    if ec and ec.get("lh") is not None and m.get("lh") is not None and ec.get("nw") and m.get("nw"):
        name = hname(ec.get("key") or ec["hero"])
        text = "Лидер врагов по нетворсу, %s: %d крипов, нетворс %s — у тебя %d крипов, %s." % (
            name, ec["lh"], kfmt(ec["nw"]), m["lh"], kfmt(m["nw"]))
        text_en = "Enemy net worth leader, %s: %d last hits, net worth %s — you had %d last hits, %s." % (
            name, ec["lh"], kfmt(ec["nw"]), m["lh"], kfmt(m["nw"]))
        a, b = lh_at(m, 10), lh_at(ec, 10)
        if a is not None and b is not None:
            text += " К 10-й минуте: %d против %d." % (a, b)
            text_en += " At 10 min: %d vs %d." % (a, b)
        add("R-CARRY", INFO, (text, text_en), enemy=ec["hero"], enemy_lh=ec["lh"], enemy_nw=ec["nw"],
            lh=m["lh"], nw=m["nw"])

    for x in m.get("dis") or []:
        if x.get("to"):
            text = "%s (куплен на %d-й): его компонент мог войти в %s на %d-й минуте." % (
                iname(x["from"]), round(x["bought"]), iname(x["to"]), round(x["min"]))
            text_en = "%s (bought at min %d): its component could have gone into %s at min %d." % (
                iname(x["from"]), round(x["bought"]), iname(x["to"]), round(x["min"]))
        else:
            text = "%s (куплен на %d-й) отсутствует в итоговом инвентаре." % (iname(x["from"]), round(x["bought"]))
            text_en = "%s (bought at min %d) is missing from your final inventory." % (
                iname(x["from"]), round(x["bought"]))
        add("R-DISASSEMBLE", INFO, (text, text_en), item=x["from"], into=x.get("to"), minute=x.get("min"))

    heal = [h for h in enemies if h in HEALERS]
    if (set(heal) & HEALERS_STRONG or len(heal) >= 2) and not mine & ANTI_HEAL and dur_min > 30:
        who = ", ".join(hname(h) for h in heal)
        add("R-HEAL", INFO, ("У врага сильное лечение (%s): против него Skadi, Spirit Vessel или Shiva's." % who,
                             "The enemy has strong healing (%s): build Skadi, Spirit Vessel or Shiva's." % who),
            threat=len(heal))
    if support:
        support_flags(m, norms or {}, add, dur_min)
    return out


# Конкретные действия на правило: модель выбирает из них и адаптирует под катку.
# "*" — для любого героя, "<hero_id>" — добавка для героя (67 Spectre, 8 Jugg, 104 LC, 44 PA).
PLAYBOOK = {
    "R-CS10": {"*": ["Добивай каждого дальнобойного крипа или денай его", "Держи волну у своей вышки: бей крипов только на добивание",
                     "Покупай Quelling Blade в стартовый закуп", "Сапоги и расходники привозит курьер, на базу не ходи"]},
    "R-CS20": {"*": ["Ритм по 30 секунд: волна → ближний лагерь → следующая волна, не жди волну стоя",
                     "Проси сапорта стакать большой лагерь в x:53–x:55 и стакай сам, когда проходишь мимо",
                     "Не гонись за убийством, если оно уводит с маршрута дольше чем на 20 секунд",
                     "Если трёх и больше врагов не видно на карте — фарми ближе к своей вышке"],
               "67": ["Не иди к драке пешком: фарми дальнюю сторону карты и заходи ультой Haunt"],
               "8": ["Чисти лагеря Blade Fury, пока ждёшь волну"]},
    "R-CS30": {"*": ["Маршрут по кругу: линия → лагерь → лагерь → линия у своих вышек",
                     "Вражеский лес и волны у вражеских вышек — только при обзоре и когда враги видны на карте"],
               "67": ["После Radiance тяни два лагеря вместе и забирай древних", "Отправь иллюзии Manta фармить соседний лагерь"],
               "8": ["После Battle Fury забирай древних и по два лагеря за заход"],
               "44": ["После Battle Fury чисти лагеря и древних между волнами"]},
    "R-CORE": {"*": ["До ключевого предмета не покупай ничего лишнего, кроме сапог и Magic Wand",
                     "Сначала собери самый дорогой компонент ключевого предмета"],
               "67": ["Собери Radiance к 18-й: сначала Sacred Relic, после Treads ничего лишнего"],
               "8": ["Battle Fury к 14-й: после Treads сразу компоненты, без лишних предметов"],
               "104": ["Blink к 15-й: копи на него с линии, без лишних покупок"]},
    "R-CSTOTAL": {"*": ["Ритм по 30 секунд: волна → ближний лагерь → следующая волна, не жди волну стоя",
                        "Не гонись за убийством, если оно уводит с маршрута дольше чем на 20 секунд",
                        "Маршрут по кругу: линия → лагерь → лагерь → линия у своих вышек"],
                  "67": ["После Radiance тяни два лагеря вместе и забирай древних"],
                  "8": ["После Battle Fury забирай древних и по два лагеря за заход"],
                  "44": ["После Battle Fury чисти лагеря и древних между волнами"]},
    "R-BOOTS": {"*": ["Сапоги к 6–7-й минуте, доставка курьером"]},
    "R-DEATHS": {"*": ["Заходи в драку после того, как враг потратил контроль",
                       "Если трёх и больше врагов не видно на карте — фарми ближе к своей вышке",
                       "Перед заходом проверь, у кого из врагов есть стан или немота"],
                 "67": ["Haunt — только когда у врага прожаты станы или у тебя есть BKB"],
                 "104": ["Duel — только по цели без сейва: проверь Linken's, Ghost, Glimmer, Eul's"],
                 "44": ["Прыгай Phantom Strike последней: дождись, пока враг потратит контроль"]},
    "R-GPM": {"*": ["Сверяй крипы каждые 5 минут и не стой без дела между волнами"]},
    "R-EVASION": {"*": ["Собери Monkey King Bar следующим предметом"]},
    "R-INVIS": {"*": ["Держи Dust в слоте всю игру", "Купи Gem к 35-й минуте"]},
    "R-CONTROL": {"*": ["Собери BKB следующим предметом"], "67": ["Собери BKB сразу после Manta"]},
    "R-HEAL": {"*": ["Собери Skadi или Spirit Vessel против лечения"]},
    "R-PHYS": {"*": ["Собери Butterfly или Assault Cuirass против физического урона"]},
    "R-LINKEN": {"*": ["Собери Linken's Sphere против одиночного контроля"]},
    "R-KP": {"*": ["После линии держись рядом с корами: на драку приходи первым, а не к её концу",
                   "Смоук и ганк в соседнюю линию, когда своя линия стоит у вышки",
                   "Перед дракой проверь, что у тебя есть мана на свой контроль"]},
    "R-WARDS": {"*": ["Покупай варды каждый раз, когда они есть в лавке, и держи пару в слоте",
                      "Ставь обзор на выходах из леса врага перед своими ходами по карте",
                      "Сентри — у своих вардов и у мест, где враг ставит свои"]},
    "R-STACKS": {"*": ["Стакай большой лагерь в x:53–x:55, пока линия спокойна",
                       "Два стака подряд с одного лагеря — и отдай его кору"]},
    "R-DEATHS:sup": {"*": ["Ставь варды, когда видишь врагов на карте, а не в одиночку в их лесу",
                           "Держись за спиной своих коров: первым в драку не входи",
                           "Купи Force Staff или Glimmer Cape, чтобы спасаться самому и спасать союзников"]},
}

# Английские советы: тот же набор правил, героев и порядок подсказок, что в PLAYBOOK (тест следит за формой).
PLAYBOOK_EN = {
    "R-CS10": {"*": ["Last hit every ranged creep or deny it", "Hold the wave near your tower: only hit creeps to last hit",
                     "Buy a Quelling Blade in your starting items", "Let the courier bring boots and consumables, don't walk to base"]},
    "R-CS20": {"*": ["Keep a 30-second rhythm: wave → nearby camp → next wave, don't stand and wait for the wave",
                     "Ask your support to stack the big camp at x:53–x:55 and stack it yourself when you pass by",
                     "Don't chase a kill if it pulls you off your route for more than 20 seconds",
                     "If three or more enemies are missing from the map, farm closer to your tower"],
               "67": ["Don't walk to the fight: farm the far side of the map and join with Haunt"],
               "8": ["Clear camps with Blade Fury while you wait for the wave"]},
    "R-CS30": {"*": ["Farm in a loop: lane → camp → camp → lane near your towers",
                     "Enemy jungle and waves at enemy towers only with vision and when the enemies are visible on the map"],
               "67": ["After Radiance, pull two camps together and take the ancients", "Send Manta illusions to farm the next camp"],
               "8": ["After Battle Fury, take ancients and two camps per trip"],
               "44": ["After Battle Fury, clear camps and ancients between waves"]},
    "R-CORE": {"*": ["Until your core item, buy nothing extra besides boots and Magic Wand",
                     "Build the most expensive component of your core item first"],
               "67": ["Get Radiance by minute 18: Sacred Relic first, nothing extra after Treads"],
               "8": ["Battle Fury by minute 14: components right after Treads, no extra items"],
               "104": ["Blink by minute 15: save up for it from the lane, no extra purchases"]},
    "R-CSTOTAL": {"*": ["Keep a 30-second rhythm: wave → nearby camp → next wave, don't stand and wait for the wave",
                        "Don't chase a kill if it pulls you off your route for more than 20 seconds",
                        "Farm in a loop: lane → camp → camp → lane near your towers"],
                  "67": ["After Radiance, pull two camps together and take the ancients"],
                  "8": ["After Battle Fury, take ancients and two camps per trip"],
                  "44": ["After Battle Fury, clear camps and ancients between waves"]},
    "R-BOOTS": {"*": ["Boots by minute 6–7, delivered by the courier"]},
    "R-DEATHS": {"*": ["Jump in after the enemy has used their control",
                       "If three or more enemies are missing from the map, farm closer to your tower",
                       "Before you go in, check which enemies have a stun or silence"],
                 "67": ["Haunt only when the enemy's stuns are down or you have BKB"],
                 "104": ["Duel only on a target without a save: check Linken's, Ghost, Glimmer, Eul's"],
                 "44": ["Phantom Strike last: wait until the enemy has spent their control"]},
    "R-GPM": {"*": ["Check your last hits every 5 minutes and don't idle between waves"]},
    "R-EVASION": {"*": ["Build Monkey King Bar as your next item"]},
    "R-INVIS": {"*": ["Keep Dust in your slot all game", "Buy Gem by minute 35"]},
    "R-CONTROL": {"*": ["Build BKB as your next item"], "67": ["Build BKB right after Manta"]},
    "R-HEAL": {"*": ["Build Skadi or Spirit Vessel against the healing"]},
    "R-PHYS": {"*": ["Build Butterfly or Assault Cuirass against physical damage"]},
    "R-LINKEN": {"*": ["Build Linken's Sphere against single-target control"]},
    "R-KP": {"*": ["After the lane stay close to your cores: arrive at a fight first, not at its end",
                   "Smoke and gank a nearby lane when your own lane sits at the tower",
                   "Before a fight make sure you have mana for your disable"]},
    "R-WARDS": {"*": ["Buy wards every time they are in stock and keep a couple in your slots",
                      "Ward the exits of the enemy jungle before you move around the map",
                      "Sentries go next to your observers and where the enemy places theirs"]},
    "R-STACKS": {"*": ["Stack the big camp at x:53–x:55 while the lane is quiet",
                       "Stack the same camp twice in a row, then leave it to your core"]},
    "R-DEATHS:sup": {"*": ["Place wards while you can see enemies on the map, not alone in their jungle",
                           "Stay behind your cores: don't be the first one into a fight",
                           "Buy Force Staff or Glimmer Cape to save yourself and your allies"]},
}


def playbook(rule_id, hero_id, lang="ru", pos=None):
    """Советы по правилу; на позициях 4–5 — вариант правила для поддержки (ключ «<id>:sup»), если он есть."""
    book = PLAYBOOK_EN if lang == "en" else PLAYBOOK
    p = (pos in (4, 5) and book.get(rule_id + ":sup")) or book.get(rule_id) or {}
    return p.get("*", []) + p.get(str(hero_id), [])
