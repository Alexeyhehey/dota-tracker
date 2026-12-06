"""Короткие ответы для агентов и для Алекса — читает готовые JSON, API не дёргает.

python tracker/dota.py brief [hero_id]   сводка: MMR, герои, последние катки с флагами
python tracker/dota.py match <id>        флаги и разбор A/B одной катки
python tracker/dota.py refresh           обновить данные (collect) и разбор (ai, до 5 каток)
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "docs", "data")
J = lambda n, d=None: json.load(open(os.path.join(DATA, n), encoding="utf-8")) if os.path.exists(os.path.join(DATA, n)) else d


def brief(hero=None):
    const, ai = J("const.json", {}), J("ai.json", {"matches": {}})
    hn = lambda h: const.get("heroes", {}).get(str(h), [str(h)])[0]
    for p in J("index.json")["players"]:
        d = J("p%d.json" % p["account_id"])
        mm = d["overview"]["mmr"]
        print("%s: MMR≈%s (якорь %s, %+d/%+d с якоря), медаль %s, винрейт 30 рейт. %s, до %s ≈%s игр | обновлено %s" % (
            d["name"], mm["est"], mm["anchor"], mm["w"], -mm["l"], mm["medal"], mm["wr30"], mm["target"],
            mm["games_needed"] if mm["games_needed"] is not None else "∞", time.strftime("%d.%m %H:%M", time.localtime(d["updated"]))))
        for hid, h in d["heroes"].items():
            if hero and hid != str(hero) or not h["games"]:
                continue
            a = h["avg"]["last10"]
            ok = sum(1 for g in h["goals"] if g["ok"])
            print("  %s: %d игр, %d%% (посл.10: %d/%d) | посл.10: GPM %s, LH10 %s, LH20 %s, смертей %s | целей %d/%d" % (
                hn(hid), h["games"], round(100 * h["wins"] / (h.get("decided", h["games"]) or 1)), h["last10"][0], h["last10"][1],
                a["gpm"], a["lh10"], a["lh20"], a["d"], ok, len(h["goals"])))
        shown = 0
        for m in d["matches"]:
            if m.get("lite") or (hero and m["hero"] != int(hero)):
                continue
            fl = ",".join(f["id"] for f in m.get("flags", []) if f["sev"] in ("bad", "warn"))
            b = (ai["matches"].get(str(m["id"]), {}).get("B") or {}).get("out") or {}
            act = "; ".join(g["actionRu"] for g in b.get("goals", []))
            print("  %s %s %s %s/%s/%s GPM %s LH10/20 %s/%s [%s] %s" % (
                time.strftime("%d.%m", time.localtime(m["t"])), hn(m["hero"]), "?" if m.get("win") is None else "W" if m["win"] else "L",
                *(m.get(stat) if m.get(stat) is not None else "—" for stat in ("k", "d", "a")), m["gpm"], *((m.get("lh5") or [])[1:4:2] + [None, None])[:2], fl, act[:160]))
            shown += 1
            if shown >= 5:
                break


def hero(hid, top=6):
    """Цели, предметы и матчапы одного героя — то, что нужно перед каткой."""
    const = J("const.json", {})
    hn = lambda h: const.get("heroes", {}).get(str(h), [str(h)])[0]
    inm = lambda k: const.get("items", {}).get(k, [k])[0]
    for p in J("index.json")["players"]:
        h = J("p%d.json" % p["account_id"])["heroes"].get(str(hid))
        if not h or not h["games"]:
            print("%s: на %s игр нет" % (p["name"], hn(hid)))
            continue
        print("%s — %s: %d игр, %d%%" % (p["name"], hn(hid), h["games"], round(100 * h["wins"] / (h.get("decided", h["games"]) or 1))))
        for g in h["goals"]:
            note = g.get("target_note") or "цель"
            ref = ", %s %s" % (g["norm_note"], g["norm"]) if g.get("norm") is not None and g.get("norm_note") else ""
            print("  %s %s: сейчас %s, цель %s (%s)%s" % ("✓" if g["ok"] else "✗", g["label"], g["value"], g["target"], note, ref))
            if g.get("step_note"):
                print("      " + g["step_note"])
        print("  предметы (игр, %побед, ср. минута): " + "; ".join(
            "%s %d/%d%% %sм" % (inm(k), n, round(100 * w / n), t) for k, n, w, t in h["items"][:top]))
        mu = sorted(h["matchups"], key=lambda x: (x[2] / x[1], -x[1]))
        print("  тяжёлые враги: " + "; ".join("%s %d/%d" % (hn(e), w, n) for e, n, w in mu[:top]))


def match(mid):
    found = False
    for p in J("index.json")["players"]:
        m = next((x for x in J("p%d.json" % p["account_id"])["matches"] if x["id"] == int(mid)), None)
        if not m:
            continue
        found = True
        print("%s %s %s/%s/%s GPM %s" % (m["id"], "?" if m.get("win") is None else "W" if m["win"] else "L", *(m.get(stat) if m.get(stat) is not None else "—" for stat in ("k", "d", "a")), m["gpm"]))
        for f in m.get("flags", []):
            print("  [%s] %s %s" % (f["sev"], f["id"], f["text"]))
        for arm, r in (J("ai.json", {"matches": {}})["matches"].get(str(mid)) or {}).items():
            if arm == "_skip":
                print("  разбор моделью не нужен: правила не нашли ошибок")
                continue
            if arm.startswith("_"):
                continue
            print("  %s (%s, score %s): %s" % (arm, r["prompt"], r["score"], json.dumps(r["out"], ensure_ascii=False)))
    if not found:
        print("катки %s нет в трекере (только Spectre/Jugg/LC/PA; свежую подтянет refresh)" % mid)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "brief"
    if cmd == "brief":
        brief(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "hero":
        hero(sys.argv[2])
    elif cmd == "match":
        match(sys.argv[2])
    elif cmd == "refresh":
        sys.path.insert(0, os.path.join(ROOT, "tracker"))
        import local_ai
        import publish

        try:
            with publish.update_lock(ROOT):
                result = publish.run(ROOT, [sys.executable, "tracker/collect.py"], None)
                print(publish.checked(result, "collect"))
                print(local_ai.generate(ROOT, "5", None))
                brief()
        except RuntimeError as exc:
            raise SystemExit(str(exc)) from None
