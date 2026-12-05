"""Разбор каток бесплатной моделью с A/B промптов и проверкой ответа кодом (без модели-судьи).

python tracker/ai.py [--limit N] [--match ID] [--force]
Ключи берутся из окружения: GROQ_API_KEY, GEMINI_API_KEY. Нет ключей — тихо выходит.
Результат: docs/data/ai.json (сайт показывает A и B рядом, Алекс голосует).
"""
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
LIMITS = {"summaryRu": 220, "actionRu": 140, "whyRu": 220}
BLAME = ("ужасн", "отвратит", "позор", "нуб", "глуп", "плохо играл", "бездар", "криворук")
CRITICAL = ("json", "schema", "rule_ids", "numbers")
VAGUE = ("осторожн", "увеличить фарм", "увеличь фарм", "улучши", "улучшить", "старайся", "постарайся", "ускоряя фарм",
         "более активно", "эффективнее", "лучше фармить", "внимательнее", "больше фарма", "сократить количество смертей")
ANCHORS = ("волн", "лагер", "стак", "вышк", "курьер", "денай", "добива", "карт", "ульт", "драк", "контрол", "слот",
           "минут", "x:")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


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
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = json.load(r)
            return d["choices"][0]["message"]["content"], d.get("model", model)
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                wait = float(e.headers.get("retry-after") or 0) or 15 * (attempt + 1)
                time.sleep(min(wait, 90))
                continue
            raise RuntimeError("%s %s: %s" % (prov, e.code, e.read()[:200].decode("utf-8", "replace"))) from None
    raise RuntimeError(prov + ": лимит не отпустил")


def facts_for(m, hcfg, bench_h, hero_series, H, I, with_playbook=False):
    hn = lambda h: H.get(str(h), [str(h)])[0]
    inn = lambda k: I.get(k, [k])[0]
    core = hcfg["core"]
    prev = [s for s in hero_series if s["t"] < m["t"]][-10:]
    base = {}
    gpm = avg(s.get("gpm") for s in prev)
    deaths = avg(s.get("d") for s in prev)
    if gpm is not None:
        base["gpm_last10"] = round(gpm)
    if deaths is not None:
        base["deaths_last10"] = deaths
    f = {"match_id": m["id"], "hero": hn(m["hero"]), "role": "pos1" if hcfg["lane_role"] == 1 else "pos3",
         "result": {True: "победа", False: "поражение"}.get(m.get("win"), "неизвестен"),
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
    if bench_h:
        f["pro"] = {"lh10": bench_h["lh"]["10"][:2], "lh20": bench_h["lh"]["20"][:2], "lh30": bench_h["lh"]["30"][:2],
                    "core_item": inn(core), "core_minute": bench_h["timing"].get(core),
                    "deaths_win": bench_h["deaths"]["win"], "deaths_loss": bench_h["deaths"]["loss"]}
    f["flags"] = [{"id": x["id"], "sev": x["sev"], "text": x["text"]} for x in m.get("flags") or []]
    f["allowed_rule_ids"] = sorted({x["id"] for x in m.get("flags") or [] if x["sev"] in ("bad", "warn")})
    if with_playbook:
        f["playbook"] = {r: rules.playbook(r, m["hero"]) for r in f["allowed_rule_ids"] if rules.playbook(r, m["hero"])}
    return f


def numbers_in(obj, acc):
    if isinstance(obj, bool):
        return acc
    if isinstance(obj, (int, float)):
        acc.add(round(float(obj), 1))
        acc.add(float(round(obj)))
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


def validate(raw, facts):
    """Проверки кодом. Возвращает (checks, out). Критичные: json, schema, rule_ids, numbers."""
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
    known = numbers_in(facts, set()) | {5.0, 10.0, 15.0, 20.0, 25.0, 30.0}
    texts = [out["summaryRu"]] + [g[k] for g in goals for k in ("actionRu", "whyRu")]
    used = {round(float(n.replace(",", ".")), 1) for t in texts for n in NUM_RE.findall(t)}
    c["numbers"] = int(used <= known)
    c["length"] = int(len(out["summaryRu"]) <= LIMITS["summaryRu"] and
                      all(len(g["actionRu"]) <= LIMITS["actionRu"] and len(g["whyRu"]) <= LIMITS["whyRu"] for g in goals))
    joined = " ".join(texts).lower()
    letters = [ch for ch in joined if ch.isalpha()]
    cyr = sum(1 for ch in letters if "а" <= ch <= "я" or ch == "ё")
    c["tone"] = int(not any(b in joined for b in BLAME) and letters and cyr / len(letters) > 0.6)
    bad = {x["id"] for x in facts["flags"] if x["sev"] == "bad"}
    c["priority"] = int(not bad or (ids and ids[0] in bad) or out["abstain"])
    flag_texts = {x["text"].lower() for x in facts["flags"]}
    c["no_copy"] = int(all(g["actionRu"].lower() not in flag_texts for g in goals))
    names = {x.lower() for x in facts.get("final_items", [])} | {x.lower() for x in facts.get("buys_minute", {})}
    names |= {facts["hero"].lower()} | {e["hero"].lower() for e in facts.get("enemies", [])}
    names |= {"bkb", "dust", "gem", "monkey king bar", "radiance", "manta", "battle fury", "blink", "skadi", "haunt", "duel"}
    concrete = lambda t: bool(NUM_RE.search(t)) or any(a in t for a in ANCHORS) or any(n in t for n in names if len(n) > 2)
    c["concrete"] = int(all(concrete(g["actionRu"].lower()) for g in goals))
    c["no_vague"] = int(not any(v in g["actionRu"].lower() for g in goals for v in VAGUE))
    wrong = {"победа": ("поражени",), "поражение": ("побед",)}.get(facts["result"], ("поражени", "побед"))
    c["result"] = int(not any(word in out["summaryRu"].lower() for word in wrong))
    c["why_number"] = int(all(NUM_RE.search(g["whyRu"]) for g in goals))
    return c, out


def run_arm(arm, exp, facts, prompts):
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
    checks, out = validate(raw, facts)
    score = round(sum(checks.values()) / len(checks), 3)
    ok = all(checks[k] for k in CRITICAL)
    return {"ok": ok, "score": score, "checks": checks, "out": out if ok else None,
            "raw": None if ok else raw[:600], "model": model, "spec": spec, "prompt": arm["prompt"],
            "ms": int((time.time() - t0) * 1000)}


def main():
    if not any(os.environ.get(env) for _, env in PROVIDERS.values()):
        print("ai: ключей моделей нет — пропускаю")
        return
    args = sys.argv[1:]
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 8
    only = int(args[args.index("--match") + 1]) if "--match" in args else None
    force = "--force" in args
    cfg = load(os.path.join(ROOT, "config.json"), None)
    exp = load(os.path.join(ROOT, "prompts", "experiment.json"), None)
    prompts = {a["prompt"]: open(os.path.join(ROOT, "prompts", a["prompt"] + ".md"), encoding="utf-8").read()
               for a in exp["arms"].values()}
    const = load(os.path.join(DATA, "const.json"), {})
    bench = load(os.path.join(DATA, "bench.json"), {}).get("heroes", {})
    path = os.path.join(DATA, "ai.json")
    ai = load(path, {"matches": {}})
    done = 0
    for p in cfg["players"]:
        pdata = load(os.path.join(DATA, "p%d.json" % p["account_id"]), {})
        for m in pdata.get("matches", []):
            hid = str(m["hero"])
            if m.get("lite") or hid not in cfg["heroes"] or (only and m["id"] != only):
                continue
            cur = ai["matches"].get(str(m["id"]), {})
            tag = {"exp": exp["id"], "rv": m.get("rv"), "parsed": bool(m.get("parsed"))}
            if not any(f["sev"] in ("bad", "warn") for f in m.get("flags") or []):
                # исправлять нечего — модель не зовём, голосовать не за что
                if cur.get("_skip") != tag:
                    ai["matches"][str(m["id"])] = {"_skip": tag}
                continue
            fresh = all(cur.get(a, {}).get("exp") == exp["id"] and cur.get(a, {}).get("rv") == m.get("rv")
                        and cur.get(a, {}).get("parsed") == bool(m.get("parsed")) for a in exp["arms"])
            if fresh and not force:
                continue
            if done >= limit:
                break
            try:
                facts = facts_for(m, cfg["heroes"][hid], bench.get(hid), pdata["heroes"][hid]["series"],
                                  const.get("heroes", {}), const.get("items", {}), with_playbook=True)
            except (KeyError, TypeError, ValueError) as exc:
                print("  %s: неполные данные для разбора: %s" % (m["id"], exc))
                continue
            res = {}
            for name, arm in exp["arms"].items():
                try:
                    r = run_arm(arm, exp, facts, prompts)
                except Exception as e:  # noqa: BLE001
                    print("  %s %s: ошибка %s" % (m["id"], name, e))
                    continue
                r.update({"exp": exp["id"], "rv": m.get("rv"), "parsed": bool(m.get("parsed"))})
                res[name] = r
                time.sleep(4)
            if res:
                ai["matches"][str(m["id"])] = res
                done += 1
                print("%s: %s" % (m["id"], " ".join("%s=%.2f%s" % (k, v["score"], "" if v["ok"] else "!")
                                                    for k, v in res.items())))
                save(path, finish(ai, exp))
    save(path, finish(ai, exp))
    print("ai: разобрано %d" % done)


def finish(ai, exp):
    totals = {}
    for res in ai["matches"].values():
        for name, r in res.items():
            if name.startswith("_") or r.get("exp") != exp["id"]:
                continue
            t = totals.setdefault(name, {"n": 0, "score": 0.0, "ok": 0, "abstain": 0})
            if (r.get("out") or {}).get("abstain"):  # воздержание не тянет среднюю оценку вверх
                t["abstain"] += 1
                continue
            t["n"] += 1
            t["score"] += r["score"]
            t["ok"] += r["ok"]
    for t in totals.values():
        t["score"] = round(t["score"] / t["n"], 3) if t["n"] else None
    ai.update({"updated": int(time.time()),
               "experiment": {"id": exp["id"], "about": exp.get("about"),
                              "arms": {k: {"prompt": v["prompt"], "model": v["model"], "playbook": bool(v.get("playbook"))}
                                       for k, v in exp["arms"].items()}},
               "totals": totals})
    return ai


if __name__ == "__main__":
    main()
