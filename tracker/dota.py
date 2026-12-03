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
            mm["games_needed"] or "∞", time.strftime("%d.%m %H:%M", time.localtime(d["updated"]))))
        for hid, h in d["heroes"].items():
            if hero and hid != str(hero) or not h["games"]:
                continue
            a = h["avg"]["last10"]
            ok = sum(1 for g in h["goals"] if g["ok"])
            print("  %s: %d игр, %d%% (посл.10: %d/%d) | посл.10: GPM %s, LH10 %s, LH20 %s, смертей %s | целей %d/%d" % (
                hn(hid), h["games"], round(100 * h["wins"] / h["games"]), h["last10"][0], h["last10"][1],
                a["gpm"], a["lh10"], a["lh20"], a["d"], ok, len(h["goals"])))
        shown = 0
        for m in d["matches"]:
            if m.get("lite") or (hero and m["hero"] != int(hero)):
                continue
            fl = ",".join(f["id"] for f in m.get("flags", []) if f["sev"] in ("bad", "warn"))
            b = (ai["matches"].get(str(m["id"]), {}).get("B") or {}).get("out") or {}
            act = "; ".join(g["actionRu"] for g in b.get("goals", []))
            print("  %s %s %s %d/%d/%d GPM %s LH10/20 %s/%s [%s] %s" % (
                time.strftime("%d.%m", time.localtime(m["t"])), hn(m["hero"]), "W" if m["win"] else "L",
                m["k"], m["d"], m["a"], m["gpm"], *((m.get("lh5") or [])[1:4:2] + [None, None])[:2], fl, act[:160]))
            shown += 1
            if shown >= 5:
                break


def match(mid):
    for p in J("index.json")["players"]:
        m = next((x for x in J("p%d.json" % p["account_id"])["matches"] if x["id"] == int(mid)), None)
        if not m:
            continue
        print("%s %s %d/%d/%d GPM %s" % (m["id"], "W" if m["win"] else "L", m["k"], m["d"], m["a"], m["gpm"]))
        for f in m.get("flags", []):
            print("  [%s] %s %s" % (f["sev"], f["id"], f["text"]))
        for arm, r in (J("ai.json", {"matches": {}})["matches"].get(str(mid)) or {}).items():
            print("  %s (%s, score %s): %s" % (arm, r["prompt"], r["score"], json.dumps(r["out"], ensure_ascii=False)))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "brief"
    if cmd == "brief":
        brief(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "match":
        match(sys.argv[2])
    elif cmd == "refresh":
        sys.path.insert(0, os.path.join(ROOT, "tracker"))
        import collect
        collect.main()
        import ai
        sys.argv = ["ai.py", "--limit", "5"]
        ai.main()
        brief()
