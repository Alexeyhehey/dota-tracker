"""Жёсткие правила разбора катки. Ноль токенов: только факты матча, эталоны профи и личная норма.

Каждый флаг: id правила, уровень (bad / warn / good / info), текст на русском и ev — факты,
на которые он опирается. Модель обязана ссылаться только на эти id и ключи ev.
Меняешь правило — поднимай RULES_VERSION, чтобы A/B сравнивал честно.
"""

RULES_VERSION = "r6"  # r2: R-CSTOTAL для неразобранных реплеев; r3: подписи «медиана профи / лучшая четверть профи»,
                      # ступенчатая цель по крипам (cs_goal); r4: R-GOLDSRC, R-CARRY, R-DISASSEMBLE (05.12)
                      # r6: фактическая роль и пропуски эталонов, оценка крипов после 30, равные тайминги
# Внутренние имена героев OpenDota (npc_dota_hero_<имя>) — они не меняются при переименованиях.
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


def fmt(x):
    return ("%.1f" % x).replace(".", ",") if isinstance(x, float) else str(x)


def kfmt(x):
    """30881 → «30.9k»."""
    return "%.1fk" % (x / 1000) if x >= 1000 else str(x)


def deaths_word(n):
    if n % 10 == 1 and n % 100 != 11:
        return "смерть"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "смерти"
    return "смертей"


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


def bench_role_note(bench, hcfg):
    if "lane_role" not in bench or bench["lane_role"] == hcfg.get("lane_role"):
        return ""
    role = {1: "лёгкая линия", 2: "мид", 3: "сложная линия", 4: "лес"}.get(bench["lane_role"], "роль неизвестна")
    return " (эталон: %s)" % role


def flags(m, hcfg, bench, baseline_gpm, hname, iname):
    """m — компактная запись матча; hcfg — настройки героя; bench — эталоны профи по герою (или None);
    baseline_gpm — медиана GPM прошлых игр на герое (или None); hname/iname — имена для текста."""
    out = []

    def add(rid, sev, text, **ev):
        out.append({"id": rid, "sev": sev, "text": text, "ev": ev})

    mine = set(m.get("items") or []) | set((m.get("buys") or {}).keys())
    enemies = m.get("en_names") or []
    enemy_items = set(i for its in (m.get("eni") or {}).values() for i in its)
    dur_min = (m.get("dur") or 0) / 60

    if not m.get("parsed"):
        add("R-NODATA", INFO, "Реплей не разобран: нет крипов по минутам и таймингов предметов.")

    role = bench_role_note(bench or {}, hcfg)
    if bench:
        for minute in (10, 20, 30):
            v = lh_at(m, minute)
            p = (bench.get("lh") or {}).get(str(minute))
            if v is None or not p or None in p[:2] or dur_min < minute:
                continue
            p50, p75 = p[0], p[1]
            if v < p50:
                add("R-CS%d" % minute, WARN, "Крипы к %d-й: %d (медиана профи %d, лучшая четверть профи %d)%s."
                    % (minute, v, p50, p75, role),
                    **{"lh%d" % minute: v, "pro_p50": p50, "pro_p75": p75})
            elif v >= p75:
                add("R-CS%d" % minute, GOOD, "Крипы к %d-й: %d — уровень лучшей четверти профи (%d)%s."
                    % (minute, v, p75, role),
                    **{"lh%d" % minute: v, "pro_p75": p75})

        lh = bench.get("lh") or {}
        anchors = ("10", "20") if dur_min <= 20 else ("20", "30")
        if (not m.get("parsed") and dur_min >= 15 and m.get("lh") is not None
                and all(lh.get(t) and None not in lh[t][:2] for t in anchors)):
            p50, p75 = round(pro_lh_at(lh, dur_min, 0)), round(pro_lh_at(lh, dur_min, 1))
            mins = round(dur_min)
            estimate = "оценка по темпу 20–30 минут: " if dur_min > 30 else ""
            header = "Крипы за всю игру: %d за %d мин" % (m["lh"], mins)
            if m["lh"] < p50:
                label = ("оценка по темпу 20–30 минут: %d по медиане профи, %d по лучшей четверти"
                         if estimate else "медиана профи %d, лучшая четверть профи %d") % (p50, p75)
                add("R-CSTOTAL", WARN, "%s (%s)%s." % (header, label, role),
                    lh=m["lh"], minutes=mins, pro_p50=p50, pro_p75=p75)
            elif m["lh"] >= p75:
                add("R-CSTOTAL", GOOD, "%s — уровень лучшей четверти профи (%s%d)%s."
                    % (header, estimate, p75, role), lh=m["lh"], minutes=mins, pro_p75=p75)

        timing = bench.get("timing") or {}
        buys = m.get("buys") or {}
        for rid, key in (("R-CORE", hcfg.get("core")), ("R-BOOTS", hcfg.get("boots"))):
            t, med = buys.get(key), timing.get(key)
            if t is None or med is None:
                continue
            if t > med + 2:
                add(rid, WARN, "%s на %s-й минуте (у профи %s)%s." % (iname(key), fmt(t), fmt(med), role),
                    item=key, minute=t, pro_median=med)
            elif t <= med:
                label = "быстрее профи" if t < med else "на уровне медианы профи"
                add(rid, GOOD, "%s на %s-й минуте — %s (%s)%s." % (iname(key), fmt(t), label, fmt(med), role),
                    item=key, minute=t, pro_median=med)

    d = m.get("d")
    dw = ((bench or {}).get("deaths") or {})
    if d is not None and d >= 7:
        known = {k: dw[k] for k in ("win", "loss") if dw.get(k) is not None}
        parts = [fmt(v) + (" в победах" if k == "win" else " в поражениях") for k, v in known.items()]
        tail = " У профи на этом герое: %s%s." % (", ".join(parts), role) if parts else ""
        add("R-DEATHS", BAD, "%d %s.%s" % (d, deaths_word(d), tail), deaths=d,
            **{"pro_" + k: v for k, v in known.items()})
    elif d is not None and d <= 3 and dur_min >= 20:
        add("R-DEATHS", GOOD, "Всего %d %s — так и выигрываются игры." % (d, deaths_word(d)), deaths=d)

    if baseline_gpm and m.get("gpm") is not None:
        diff = (m["gpm"] - baseline_gpm) / baseline_gpm
        if diff >= 0.10:
            add("R-GPM", GOOD, "GPM %d — на %d %% выше твоей нормы (%d)." % (m["gpm"], round(diff * 100), baseline_gpm),
                gpm=m["gpm"], baseline=baseline_gpm)
        elif diff <= -0.15:
            add("R-GPM", WARN, "GPM %d — на %d %% ниже твоей нормы (%d)." % (m["gpm"], round(-diff * 100), baseline_gpm),
                gpm=m["gpm"], baseline=baseline_gpm)

    ev_names = [hname(h) for h in enemies if h in EVASION_HEROES]
    if (ev_names or enemy_items & EVASION_ITEMS) and not mine & TRUE_STRIKE and dur_min > 25:
        who = ", ".join(ev_names) or "Butterfly у врага"
        add("R-EVASION", WARN, "У врага уклонение (%s), а MKB или Bloodthorn не было." % who, threat=who)

    inv_names = [hname(h) for h in enemies if h in INVIS_HEROES]
    inv_items = enemy_items & INVIS_ITEMS
    if (inv_names or inv_items) and m.get("parsed"):  # без реплея покупки Dust не видны
        if not mine & DETECTION:
            who = ", ".join(inv_names + [iname(i) for i in sorted(inv_items)])
            add("R-INVIS", WARN, "У врага невидимость (%s), а Dust или Gem не покупал." % who, threat=who)

    dis = [hname(h) for h in enemies if h in DISABLERS]
    if len(dis) >= 3 and "black_king_bar" not in mine and d is not None and d >= 6:
        add("R-CONTROL", WARN, "У врага %d героев с сильным контролем (%s), BKB не было, смертей %d."
            % (len(dis), ", ".join(dis), d), disablers=len(dis), deaths=d)

    gs = m.get("gsrc")
    if gs and dur_min >= 10:
        earned = gs["kill"] + gs["farm"] + gs["other"]
        if earned > 0:
            share = gs["kill"] / earned
            kill_gpm, farm_gpm = round(gs["kill"] / dur_min), round(gs["farm"] / dur_min)
            text = "Золото: %d %% от убийств героев (%d GPM), фарм крипов и леса — %d GPM." % (
                round(share * 100), kill_gpm, farm_gpm)
            add("R-GOLDSRC", INFO, text,
                kill_gpm=kill_gpm, farm_gpm=farm_gpm, kill_share=round(share * 100))

    ec = m.get("ec")
    if ec and ec.get("lh") is not None and m.get("lh") is not None and ec.get("nw") and m.get("nw"):
        name = hname(ec.get("key") or ec["hero"])
        text = "Лидер врагов по нетворсу, %s: %d крипов, нетворс %s — у тебя %d крипов, %s." % (
            name, ec["lh"], kfmt(ec["nw"]), m["lh"], kfmt(m["nw"]))
        a, b = lh_at(m, 10), lh_at(ec, 10)
        if a is not None and b is not None:
            text += " К 10-й минуте: %d против %d." % (a, b)
        add("R-CARRY", INFO, text, enemy=ec["hero"], enemy_lh=ec["lh"], enemy_nw=ec["nw"],
            lh=m["lh"], nw=m["nw"])

    for x in m.get("dis") or []:
        if x.get("to"):
            text = "%s (куплен на %d-й): его компонент мог войти в %s на %d-й минуте." % (
                iname(x["from"]), round(x["bought"]), iname(x["to"]), round(x["min"]))
        else:
            text = "%s (куплен на %d-й) отсутствует в итоговом инвентаре." % (iname(x["from"]), round(x["bought"]))
        add("R-DISASSEMBLE", INFO, text, item=x["from"], into=x.get("to"), minute=x.get("min"))

    heal = [h for h in enemies if h in HEALERS]
    if (set(heal) & HEALERS_STRONG or len(heal) >= 2) and not mine & ANTI_HEAL and dur_min > 30:
        add("R-HEAL", INFO, "У врага сильное лечение (%s): против него Skadi, Spirit Vessel или Shiva's."
            % ", ".join(hname(h) for h in heal), threat=len(heal))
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
}


def playbook(rule_id, hero_id):
    p = PLAYBOOK.get(rule_id) or {}
    return p.get("*", []) + p.get(str(hero_id), [])
