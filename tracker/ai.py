"""Разбор каток бесплатной моделью с A/B промптов и проверкой ответа кодом (без модели-судьи).

python tracker/ai.py [--limit N] [--match ID] [--force]
Ключи берутся из окружения: GROQ_API_KEY, GEMINI_API_KEY. Нет ключей — тихо выходит.
Результат: docs/data/ai.json (сайт показывает A и B рядом, Алекс голосует).
Без ключей тоже полезен: пишет docs/data/ai_inputs.json — промпты и факты каток без разбора, чтобы сайт мог
разобрать катку ключом пользователя прямо в браузере (ключ остаётся в браузере, в репозиторий не попадает).
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rules  # noqa: E402
from collect import DATA, ROOT, avg, load, save  # noqa: E402

PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "GEMINI_API_KEY"),
}
LIMITS = {"summaryRu": 220, "actionRu": 140, "whyRu": 200}
BLAME = ("ужасн", "отвратит", "позор", "нуб", "глуп", "плохо играл", "бездар", "криворук")
CRITICAL = ("json", "schema", "rule_ids", "numbers", "length", "priority", "result")
VAGUE = ("осторожн", "увеличить фарм", "увеличь фарм", "улучши", "улучшить", "старайся", "постарайся", "ускоряя фарм",
         "более активно", "эффективнее", "лучше фармить", "внимательнее", "больше фарма", "сократить количество смертей")
ANCHORS = ("волн", "лагер", "стак", "вышк", "курьер", "денай", "добива", "карт", "ульт", "драк", "контрол", "слот",
           "минут", "x:")
MAX_INVALID_ATTEMPTS = 3
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
METRICS = {"deaths": r"смерт[а-яё]*", "kills": r"(?:убийств|килл)[а-яё]*",
           "assists": r"(?:ассист|помощ)[а-яё]*", "gpm": "gpm", "last_hits": r"крип[а-яё]*"}


# Английская версия: язык разбора — язык игрока (users.lang -> config.json "lang"). Ключи JSON остаются *Ru (их читает сайт),
# по-английски пишутся значения. Русские слова в проверках выше не трогаем: старые разборы и их хэши остаются прежними.
EN = {
    "blame": ("terrible", "awful", "disgrace", "noob", "stupid", "played badly", "bad player", "useless", "trash"),
    "vague": ("be careful", "play safer", "improve farm", "improve your farm", "farm more", "try harder", "be more active",
              "more efficiently", "pay more attention", "reduce deaths", "improve your"),
    "anchors": ("wave", "camp", "stack", "tower", "courier", "deny", "last hit", "map", "ult", "fight", "control", "slot",
                "minute", "min ", "x:"),
    "metrics": {"deaths": r"deaths?", "kills": r"kills?", "assists": r"assists?", "gpm": "gpm",
                "last_hits": r"(?:last hits?|creeps?|cs)"},
    "win": r"\bwin\b|\bwon\b|\bvictory\b", "loss": r"\bloss\b|\blost\b|\bdefeat\b",
    "results": {True: "win", False: "loss", None: "unknown"},
    "calm": ("Exception to rules 4 and 6: there are no warnings in this match, the player asked for the review. "
             "Give exactly one goal for the first ruleId from allowed_rule_ids, abstain: false. "
             "Put no numeric targets in actionRu: only the action and the moment - a minute, a camp, a wave or an item. "
             "Put numbers only in whyRu and only those that are verbatim in the facts: do not compute differences, sums "
             "or percentages - give both numbers as they are. "
             "Keep it short: summaryRu up to 160 characters, actionRu up to 110, whyRu up to 150."),
}


def open_authorized(req, timeout):
    redirect = urllib.request.HTTPRedirectHandler()
    redirect.redirect_request = lambda *args: None
    return urllib.request.build_opener(redirect).open(req, timeout=timeout)


def call(model_spec, system, user, timeout=120):
    prov, model = model_spec.split(":", 1)
    url, env = PROVIDERS[prov]
    key = os.environ.get(env)
    if not key:
        raise RuntimeError("нет ключа " + env)
    body = {"model": model, "temperature": 0.2, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if "gpt-oss" in model:
        body["reasoning_effort"] = "low"
    for attempt in range(4):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                                              "User-Agent": "dota-tracker"})
        try:
            with open_authorized(req, timeout) as r:
                d = json.load(r)
            return d["choices"][0]["message"]["content"], d.get("model", model)
        except urllib.error.HTTPError as e:
            with e:
                if e.code != 429 and e.code < 500:
                    detail = e.read()[:200].decode("utf-8", "replace")
                    raise RuntimeError("%s %s: %s" % (prov, e.code, detail)) from None
                wait = float(e.headers.get("retry-after") or 0) or 15 * (attempt + 1)
            time.sleep(min(wait, 90))
    raise RuntimeError(prov + ": лимит не отпустил")


# Спокойная катка (нет bad/warn), разбор по кнопке «Разобрать всё равно». Промпты эксперимента не трогаем:
# просьба едет в фактах и явно отменяет правила 4 и 6. На живых прогонах 08.12 модели чаще всего валились
# на придуманных числовых целях («держи 70 крипов к 10-й»), поэтому в действии чисел нет вовсе.
CALM_SKIP = {"R-NODATA"}  # «данных нет» — не о чем ставить цель
CALM_REQUEST = ("Исключение из правил 4 и 6: предупреждений в этой катке нет, разбор запросил сам игрок. "
                "Дай ровно одну цель по первому ruleId из allowed_rule_ids, abstain: false. "
                "В actionRu не ставь числовых целей: только действие и момент — минута, лагерь, волна или предмет. "
                "Число пиши только в whyRu и только то, что дословно есть в фактах: разницы, суммы и проценты "
                "не вычисляй — пиши оба числа как есть. "
                "Коротко: summaryRu до 160 символов, actionRu до 110, whyRu до 150.")


ROLE_POS = {1: "pos1", 2: "pos2", 3: "pos3", 4: "pos4", 5: "pos5"}


def facts_for(m, hcfg, bench_h, hero_series, H, I, with_playbook=False, lang="ru", hero_pos=None, build=None):
    hn = lambda h: H.get(str(h), [str(h)])[0]
    inn = lambda k: I.get(k, [k])[0]
    core = build["core"] if build and build.get("core") else hcfg["core"]  # ядро сборки игрока, а не роли
    prev = [s for s in hero_series if s["t"] < m["t"]][-10:]
    base = {}
    deaths = avg(s.get("d") for s in prev)
    if deaths is not None:
        base["deaths_last10"] = deaths
    pos = next((x for x in (m.get("pos"), hero_pos, hcfg.get("lane_role")) if x in ROLE_POS), None)
    support = pos in (4, 5)
    f = {"match_id": m["id"], "hero": hn(m["hero"]), "role": ROLE_POS.get(pos, "pos?"),
         "result": (EN["results"] if lang == "en" else {True: "победа", False: "поражение", None: "неизвестен"}).get(
             m.get("win"), "unknown" if lang == "en" else "неизвестен"),
         "minutes": round(m["dur"] / 60) if m.get("dur") is not None else None,
         "kills": m["k"], "deaths": m["d"], "assists": m["a"], "gpm": m["gpm"], "last_hits": m["lh"],
         "replay_parsed": bool(m.get("parsed"))}
    for mm in (10, 20, 30):
        v = rules.lh_at(m, mm)
        if v is not None:
            f["lh%d" % mm] = v
    if m.get("buys"):
        f["buys_minute"] = {inn(k): v for k, v in m["buys"].items()}
    f["final_items"] = [inn(k) for k in m.get("items") or []]
    f["enemies"] = [{"hero": hn(e), "items": [inn(k) for k in (m.get("eni") or {}).get(str(e), [])]}
                    for e in m.get("en") or []]
    if base:
        f["baseline"] = base
    for key, field in (("kill_participation_pct", "kp"), ("observers_placed", "obs"), ("sentries_placed", "sen"),
                       ("camps_stacked", "stk")):
        if m.get(field) is not None:
            f[key] = m[field]
    if bench_h and not support:  # эталон кор-роли к поддержке не подходит
        minute = build.get("timing") if build else bench_h["timing"].get(core)
        f["pro"] = {"lh10": bench_h["lh"]["10"][:2], "lh20": bench_h["lh"]["20"][:2], "lh30": bench_h["lh"]["30"][:2],
                    "core_item": inn(core), "core_minute": minute,
                    "deaths_win": bench_h["deaths"]["win"], "deaths_loss": bench_h["deaths"]["loss"]}
        if build and build.get("catalog") is False and build.get("timing_from") != "role":  # мало игр профи: «минута профи» тут своя, как и в цели
            f["pro"]["core_minute_is_own"] = True
    f["flags"] = [{"id": x["id"], "sev": x["sev"], "text": (x.get("text_en") if lang == "en" else None) or x["text"],
                   "ev": x.get("ev", {})}
                  for x in m.get("flags") or []]
    f["allowed_rule_ids"] = sorted({x["id"] for x in f["flags"] if x["sev"] in ("bad", "warn")})
    if not f["allowed_rule_ids"]:  # спокойная катка, разбор по просьбе: опираемся на справочные отметки
        f["allowed_rule_ids"] = sorted({x["id"] for x in f["flags"] if x["sev"] == "info" and x["id"] not in CALM_SKIP})
        if f["allowed_rule_ids"]:
            f["request"] = EN["calm"] if lang == "en" else CALM_REQUEST
    if with_playbook:
        f["playbook"] = {r: rules.playbook(r, m["hero"], lang, pos) for r in f["allowed_rule_ids"]
                         if rules.playbook(r, m["hero"], lang, pos)}
    return f


def numbers_in(obj, acc):
    if isinstance(obj, bool):
        return acc
    if isinstance(obj, (int, float)):
        acc.update((round(obj, 1), round(obj)))
    elif isinstance(obj, str):
        for n in NUM_RE.findall(obj):
            acc.add(round(float(n.replace(",", ".")), 1))
    elif isinstance(obj, dict):
        for v in obj.values():
            numbers_in(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            numbers_in(v, acc)
    return acc


def valid_numbers(texts, facts, lang="ru"):
    known = numbers_in(facts, {5, 10, 15, 20, 25, 30})
    if any(round(float(n.replace(",", ".")), 1) not in known for t in texts for n in NUM_RE.findall(t)):
        return False
    evidence = {f["id"]: f.get("ev", {}) for f in facts["flags"]}
    gpm = evidence.get("R-GPM", {})
    gold = evidence.get("R-GOLDSRC", {})
    pro = facts.get("pro", {})
    creep_keys = ("lh10", "lh20", "lh30")
    creeps = evidence.get("R-CSTOTAL", {})
    values = {"gpm": [gpm.get("baseline"), gold.get("kill_gpm"), gold.get("farm_gpm")],
              "deaths": [facts.get("baseline", {}).get("deaths_last10"), pro.get("deaths_win"), pro.get("deaths_loss")],
              "last_hits": [*(facts.get(k) for k in creep_keys), *(n for k in creep_keys for n in pro.get(k, [])),
                            evidence.get("R-CARRY", {}).get("enemy_lh"), creeps.get("pro_p50"), creeps.get("pro_p75")]}
    # У явно названной метрики проверяем и число рядом с её названием.
    for key, word in (EN["metrics"] if lang == "en" else METRICS).items():
        before = rf"({NUM_RE.pattern})\s+{word}(?![a-zа-яё])"
        after = rf"(?<![a-zа-яё]){word}\s*[:=]?\s*({NUM_RE.pattern})"
        valid = numbers_in([facts.get(key), *values.get(key, [])], set())
        if any(round(float(n.replace(",", ".")), 1) not in valid
               for t in texts for p in (before, after) for n in re.findall(p, t.lower())):
            return False
    return True


def validate(raw, facts, lang="ru"):
    """Проверки кодом. Возвращает (checks, out)."""
    c = {k: 0 for k in ("json", "schema", "rule_ids", "numbers", "length", "tone", "priority", "no_copy",
                        "concrete", "no_vague", "result", "why_number")}
    try:
        out = json.loads(raw)
        assert isinstance(out, dict)
        c["json"] = 1
    except Exception:  # noqa: BLE001
        return c, None
    goals = out.get("goals")
    allowed = set(facts["allowed_rule_ids"])
    ok_schema = isinstance(out.get("summaryRu"), str) and isinstance(goals, list) and isinstance(out.get("abstain"), bool)
    if ok_schema:
        ok_schema = all(isinstance(g, dict) and all(isinstance(g.get(k), str) and g.get(k) for k in ("ruleId", "actionRu", "whyRu"))
                        for g in goals)
        ok_schema = ok_schema and (goals == [] if out["abstain"] else 1 <= len(goals) <= 2)
        ok_schema = ok_schema and (out["abstain"] or bool(allowed)) and (not allowed or not out["abstain"])
    c["schema"] = int(bool(ok_schema))
    if not ok_schema:
        return c, out
    ids = [g["ruleId"] for g in goals]
    c["rule_ids"] = int(all(i in allowed for i in ids) and len(ids) == len(set(ids)))
    texts = [out["summaryRu"]] + [g[k] for g in goals for k in ("actionRu", "whyRu")]
    c["numbers"] = int(valid_numbers(texts, facts, lang))
    c["length"] = int(len(out["summaryRu"]) <= LIMITS["summaryRu"] and
                      all(len(g["actionRu"]) <= LIMITS["actionRu"] and len(g["whyRu"]) <= LIMITS["whyRu"] for g in goals))
    joined = " ".join(texts).lower()
    letters = [ch for ch in joined if ch.isalpha()]
    cyr = sum(1 for ch in letters if "а" <= ch <= "я" or ch == "ё")
    if lang == "en":  # английский ответ: почти без кириллицы
        c["tone"] = int(not any(b in joined for b in EN["blame"]) and bool(letters) and cyr / len(letters) < 0.1)
    else:
        c["tone"] = int(not any(b in joined for b in BLAME) and bool(letters) and cyr / len(letters) > 0.6)
    bad = {f["id"] for f in facts["flags"] if f["sev"] == "bad"}
    c["priority"] = int(not bad or bool(ids and ids[0] in bad))
    flag_texts = {x["text"].lower() for x in facts["flags"]}
    c["no_copy"] = int(all(g["actionRu"].lower() not in flag_texts for g in goals))
    names = {x.lower() for x in facts.get("final_items", [])} | {x.lower() for x in facts.get("buys_minute", {})}
    names |= {facts["hero"].lower()} | {e["hero"].lower() for e in facts.get("enemies", [])}
    names |= {"bkb", "dust", "gem", "monkey king bar", "radiance", "manta", "battle fury", "blink", "skadi", "haunt", "duel"}
    anchors = EN["anchors"] if lang == "en" else ANCHORS
    concrete = lambda t: bool(NUM_RE.search(t)) or any(a in t for a in anchors) or any(n in t for n in names if len(n) > 2)
    c["concrete"] = int(all(concrete(g["actionRu"].lower()) for g in goals))
    c["no_vague"] = int(not any(v in g["actionRu"].lower() for g in goals for v in (EN["vague"] if lang == "en" else VAGUE)))
    summary = out["summaryRu"].lower()
    win = re.search(EN["win"] if lang == "en" else r"побед|выигр", summary)
    loss = re.search(EN["loss"] if lang == "en" else r"поражени|проигр", summary)
    right, wrong = {"победа": (win, loss), "поражение": (loss, win), "win": (win, loss), "loss": (loss, win)}.get(
        facts["result"], (None, win or loss))
    c["result"] = int(not wrong or bool(right and right.start() < wrong.start()))
    c["why_number"] = int(all(NUM_RE.search(g["whyRu"]) for g in goals))
    return c, out


def run_arm(arm, exp, facts, prompts, lang="ru"):
    if not arm.get("playbook"):
        facts = {k: v for k, v in facts.items() if k != "playbook"}
    spec = arm["model"]
    system = prompts[arm["prompt"]]
    user = json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
    t0 = time.time()
    try:
        raw, model = call(spec, system, user)
    except Exception as e:  # noqa: BLE001
        if not exp.get("fallback"):
            raise
        print("  основная модель не ответила (%s), запасная" % e)
        spec = exp["fallback"]
        raw, model = call(spec, system, user)
    checks, out = validate(raw, facts, lang)
    score = round(sum(checks.values()) / len(checks), 3)
    ok = all(checks[k] for k in CRITICAL)
    return {"ok": ok, "score": score, "checks": checks, "out": out if ok else None,
            "raw": None if ok else raw[:600], "model": model, "spec": spec, "prompt": arm["prompt"],
            "ms": int((time.time() - t0) * 1000)}


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def model_of(arm):
    return (arm["spec"], arm["model"]) if arm and arm.get("ok") and arm.get("spec") and arm.get("model") else None


def pair_id(result):
    model = model_of(result.get("A"))
    return result.get("_pair") if model and model == model_of(result.get("B")) else None


def analyze_match(match, exp, facts, prompts, published, pending, *, force=False, lang="ru"):
    """Дополняет варианты одного входа. Старую полную пару заменяет только готовая новая."""
    tag = {"exp": exp["id"], "rv": match.get("rv"), "parsed": bool(match.get("parsed"))}
    version = digest([tag, exp["arms"], exp.get("fallback"), prompts, facts])
    arms = exp["arms"]
    result = {}
    for name in arms:
        for candidate in (pending.get(name), published.get(name)):
            if candidate and candidate.get("input") == version:
                result[name] = candidate
                break
    attempted = False
    for name, arm in arms.items():
        previous = result.get(name, {})
        other = model_of(result.get("B" if name == "A" else "A"))
        if name == "B" and other and model_of(previous) not in (None, other):
            previous = {}
        attempts = previous.get("invalid_attempts", 0)
        if not force and (previous.get("ok") or attempts >= MAX_INVALID_ATTEMPTS):
            continue
        try:
            if other and (name == "B" or not previous.get("ok")):
                reply = run_arm({**arm, "model": other[0]}, {**exp, "fallback": None}, facts, prompts, lang)
                if reply["ok"] and model_of(reply) != other:
                    reply = {"ok": False}
            else:
                reply = run_arm(arm, exp, facts, prompts, lang)
        except Exception as exc:  # провайдер может быть временно недоступен
            print("  %s %s: ошибка %s" % (match["id"], name, exc))
            if attempted:
                return published or result, result, False, True
            return published, pending, False, True
        time.sleep(4)
        attempted = True
        if reply["ok"] or not previous.get("ok"):
            result[name] = {**reply, **tag, "input": version,
                            "invalid_attempts": 0 if reply["ok"] else (1 if force else attempts + 1)}

    model = model_of(result.get("A"))
    if model and model == model_of(result.get("B")):
        pair = digest([version, {name: {k: result[name][k] for k in ("spec", "model", "out", "score")}
                                 for name in arms}])[:20]
        return {**result, "_pair": pair}, {}, attempted, False
    return (published if pair_id(published) else result), result, attempted, False


INPUTS_MAX = 15  # сколько последних каток без разбора отдавать сайту


def write_inputs(cfg, exp, prompts, const, bench, ai):
    """Факты последних каток без готового разбора — для разбора ключом пользователя на сайте.
    Спокойные катки (без предупреждений) тоже входят: их разбирают по кнопке «Разобрать всё равно»."""
    out = {}
    for p in cfg["players"]:
        pdata = load(os.path.join(DATA, "p%d.json" % p["account_id"]), {})
        for m in sorted(pdata.get("matches", []), key=lambda x: x.get("t", 0), reverse=True):
            hid = str(m["hero"])
            if len(out) >= INPUTS_MAX:
                break
            if m.get("lite") or hid not in cfg["heroes"]:
                continue
            if not any(f["sev"] in ("bad", "warn", "info") for f in m.get("flags") or []):
                continue  # разбирать не на что опереться
            if pair_id(ai["matches"].get(str(m["id"])) or {}):  # одному готовому варианту пару доделает браузер
                continue
            try:
                out[str(m["id"])] = facts_for(m, cfg["heroes"][hid], bench.get(hid), pdata["heroes"][hid]["series"],
                                              const.get("heroes", {}), const.get("items", {}), with_playbook=True,
                                              hero_pos=pdata["heroes"][hid].get("pos"),
                                              build=pdata["heroes"][hid].get("build"))
            except (KeyError, TypeError, ValueError):
                continue
    data = {"exp": exp["id"], "fallback": exp.get("fallback"), "limits": LIMITS,
            "arms": {k: {"prompt": v["prompt"], "model": v["model"], "playbook": bool(v.get("playbook"))}
                     for k, v in exp["arms"].items()},
            "prompts": prompts, "matches": out}
    save(os.path.join(DATA, "ai_inputs.json"), data)
    return len(out)



EN_FALLBACK = ("Answer in English. Keep every number exactly as given in the facts; the JSON keys stay as specified "
               "below even if their names end in Ru.\n\n")


def english_prompt(name, russian):
    """Английский промпт варианта; нет файла .en.md (новый вариант в experiment.json) — русский с английской
    инструкцией, чтобы английские игроки не теряли разбор из-за одного забытого перевода."""
    try:
        with open(os.path.join(ROOT, "prompts", name + ".en.md"), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return EN_FALLBACK + russian

def main():
    args = sys.argv[1:]
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 8
    only = int(args[args.index("--match") + 1]) if "--match" in args else None
    force = "--force" in args
    strict = "--fail-on-provider-error" in args  # очередь сервера повторит разбор; публикация трекера не падает
    cfg = load(os.environ.get("DOTA_CONFIG") or os.path.join(ROOT, "config.json"), None)
    exp = load(os.path.join(ROOT, "prompts", "experiment.json"), None)
    prompts = {a["prompt"]: open(os.path.join(ROOT, "prompts", a["prompt"] + ".md"), encoding="utf-8").read()
               for a in exp["arms"].values()}
    # язык разбора — язык игрока из его config.json (write_config кладёт users.lang); сайту для разбора в браузере
    # (ai_inputs.json) по-прежнему отдаются русские промпты и факты: английскую инструкцию он добавляет сам
    lang = cfg.get("lang") if cfg.get("lang") in ("ru", "en") else "ru"
    ask = prompts if lang == "ru" else {name: english_prompt(name, text) for name, text in prompts.items()}
    const = load(os.path.join(DATA, "const.json"), {})
    bench = load(os.path.join(DATA, "bench.json"), {}).get("heroes", {})
    path = os.path.join(DATA, "ai.json")
    ai = load(path, {"matches": {}})
    if not any(os.environ.get(env) for _, env in PROVIDERS.values()):
        print("ai: ключей моделей нет — разбор на сайте, каток для него: %d"
              % write_inputs(cfg, exp, prompts, const, bench, ai))
        return
    pending = ai.setdefault("pending", {})
    done = provider_errors = 0
    for p in cfg["players"]:
        pdata = load(os.path.join(DATA, "p%d.json" % p["account_id"]), {})
        for m in pdata.get("matches", []):
            hid = str(m["hero"])
            if m.get("lite") or hid not in cfg["heroes"] or (only and m["id"] != only):
                continue
            cur = ai["matches"].get(str(m["id"]), {})
            key = str(m["id"])
            calm = not any(f["sev"] in ("bad", "warn") for f in m.get("flags") or [])
            if calm and any((cur.get(k) or {}).get("ok") for k in exp["arms"]) and not (only and force):
                continue  # спокойная катка, уже разобранная по просьбе: разбор не стираем
            if calm and not (only and force and any(f["sev"] == "info" for f in m.get("flags") or [])):
                ai["matches"][key] = {"_skip": {"exp": exp["id"], "rv": m.get("rv"), "parsed": bool(m.get("parsed"))}}
                pending.pop(key, None)
                continue
            if done >= limit:
                break
            try:
                facts = facts_for(m, cfg["heroes"][hid], bench.get(hid), pdata["heroes"][hid]["series"],
                                  const.get("heroes", {}), const.get("items", {}), with_playbook=True, lang=lang,
                                  hero_pos=pdata["heroes"][hid].get("pos"), build=pdata["heroes"][hid].get("build"))
            except (KeyError, TypeError, ValueError) as exc:
                print("  %s: неполные данные для разбора: %s" % (m["id"], exc))
                continue
            visible, waiting, attempted, provider_error = analyze_match(
                m, exp, facts, ask, cur, pending.get(key, {}), force=force, lang=lang)
            if waiting:
                pending[key] = waiting
            else:
                pending.pop(key, None)
            if visible:
                ai["matches"][key] = visible
            if provider_error:
                provider_errors += 1
                if provider_errors == 3:
                    break
            elif attempted:
                done += 1
                save(path, finish(ai, exp))
        if provider_errors == 3:
            print("ai: 3 ошибки провайдера, останавливаю разбор")
            break
    save(path, finish(ai, exp))
    write_inputs(cfg, exp, prompts, const, bench, ai)
    print("ai: разобрано %d" % done)
    if strict and provider_errors:
        sys.exit("ai: ошибок провайдера: %d, разбор нужно повторить" % provider_errors)


def finish(ai, exp):
    cohorts = {}
    for mid, res in ai["matches"].items():
        arms = {name: res.get(name, {}) for name in exp["arms"]}
        if not pair_id(res) or not all(
                r.get("exp") == exp["id"] and r.get("ok") for r in arms.values()):
            continue
        inputs = {(r.get("input"), r.get("rv"), r.get("parsed")) for r in arms.values()}
        if len(inputs) != 1:
            continue
        _, rv, parsed = next(iter(inputs))
        spec, model = model_of(res["A"])
        cohort = cohorts.setdefault((rv, parsed, spec, model), {
            "rv": rv, "parsed": parsed, "model": model, "spec": spec, "matches": [], "totals": {}})
        cohort["matches"].append(mid)
        for name, r in arms.items():
            t = cohort["totals"].setdefault(name, {"n": 0, "score": 0.0, "ok": 0, "abstain": 0})
            if (r.get("out") or {}).get("abstain"):
                t["abstain"] += 1
            else:
                t["n"] += 1
                t["score"] += r["score"]
                t["ok"] += r["ok"]
    for cohort in cohorts.values():
        for t in cohort["totals"].values():
            t["score"] = round(t["score"] / t["n"], 3) if t["n"] else None
    ranked = sorted(cohorts.values(), key=lambda c: (
        c["rv"] == rules.RULES_VERSION, c["parsed"], len(c["matches"]), c["spec"]), reverse=True)
    active = ranked[0] if ranked else {}
    ai.update({"updated": int(time.time()),
               "experiment": {"id": exp["id"], "about": exp.get("about"),
                              "arms": {k: {"prompt": v["prompt"], "model": v["model"], "playbook": bool(v.get("playbook"))}
                                       for k, v in exp["arms"].items()}},
               "cohorts": ranked, "totals": active.get("totals", {})})
    return ai


if __name__ == "__main__":
    main()
