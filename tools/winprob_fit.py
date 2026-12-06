"""Шанс победы: сбор выборки с OpenDota и подгонка двух моделей. Пишет docs/data/winprob.json.

python tools/winprob_fit.py fetch [страниц публичных матчей] [разобранных матчей]   выборка в .cache/winprob/
python tools/winprob_fit.py fit                                                    подгонка и проверка на отложенных матчах

Модель драфта: логистическая регрессия, вес у каждого героя (свой +1, чужой -1) и смещение стороны.
Модель в игре: шанс драфта + разница счёта убийств с поправкой на минуту. Только то, что игрок и так видит на экране."""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".cache", "winprob")
OUT = os.path.join(ROOT, "docs", "data", "winprob.json")
API = "https://api.opendota.com/api/"
MODES = {1, 2, 3, 4, 5, 22}  # обычные режимы 5 на 5 с выбором героев
MAX_MIN = 60


def get(path):
    for delay in (2, 10, 30, 60):
        try:
            with urllib.request.urlopen(urllib.request.Request(API + path, headers={"User-Agent": "winprob-fit"}),
                                        timeout=30) as r:
                time.sleep(0.4)  # вместе с временем ответа — меньше лимита OpenDota без ключа (60 в минуту)
                return json.load(r)
        except (urllib.error.URLError, OSError, ValueError) as e:
            print("повтор через %d с: %s" % (delay, e), flush=True)
            time.sleep(delay)
    raise OSError("OpenDota не отвечает: " + path)


def load(name, default):
    try:
        with open(os.path.join(CACHE, name), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(path + ".tmp", path)


def fetch(pages, parsed):
    drafts = load("drafts.json", {})
    last = min(map(int, drafts)) if drafts else 10 ** 12
    for _ in range(pages):  # страница — 20 000 рейтинговых матчей All Pick одним запросом к explorer
        sql = ("SELECT match_id, radiant_win, radiant_team, dire_team, avg_rank_tier FROM public_matches "
               "WHERE match_id < %d AND game_mode = 22 AND lobby_type = 7 AND duration >= 600 "
               "ORDER BY match_id DESC LIMIT 20000" % last)
        for m in get("explorer?sql=" + urllib.parse.quote(sql))["rows"]:
            last = min(last, m["match_id"])
            if len(m["radiant_team"]) == 5 and len(m["dire_team"]) == 5:
                drafts[str(m["match_id"])] = [m["radiant_team"], m["dire_team"], int(m["radiant_win"]),
                                              m["avg_rank_tier"]]
        save(os.path.join(CACHE, "drafts.json"), drafts)
        print("драфты: %d матчей" % len(drafts), flush=True)
    games = load("games.json", {})
    last = min(map(int, games)) if games else None
    while len(games) < parsed:
        ids = [m["match_id"] for m in get("parsedMatches" + ("?less_than_match_id=%d" % last if last else ""))]
        for mid in ids:
            last = mid if last is None else min(last, mid)
            if len(games) >= parsed:
                break
            m = get("matches/%d" % mid)
            players = m.get("players") or []
            if (len(players) != 10 or m.get("game_mode") not in MODES or (m.get("duration") or 0) < 600
                    or m.get("radiant_win") is None or any(p.get("kills_log") is None for p in players)):
                continue
            kills = sorted((k["time"], 1 if p["isRadiant"] else -1) for p in players for k in p["kills_log"])
            games[str(mid)] = {"r": [p["hero_id"] for p in players if p["isRadiant"]],
                               "d": [p["hero_id"] for p in players if not p["isRadiant"]],
                               "win": int(m["radiant_win"]), "dur": m["duration"], "kills": kills,
                               "gold": m.get("radiant_gold_adv"), "xp": m.get("radiant_xp_adv")}
            if len(games) % 20 == 0:
                save(os.path.join(CACHE, "games.json"), games)
                print("игры: %d матчей" % len(games), flush=True)
    save(os.path.join(CACHE, "games.json"), games)


def sigmoid(z):
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


def solve(a, b):
    """Решение a·x = b методом Гаусса (a симметричная положительно определённая)."""
    n = len(b)
    a = [row[:] + [b[i]] for i, row in enumerate(a)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(a[r][i]))
        a[i], a[p] = a[p], a[i]
        for r in range(i + 1, n):
            f = a[r][i] / a[i][i]
            if f:
                for c in range(i, n + 1):
                    a[r][c] -= f * a[i][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (a[i][n] - sum(a[i][c] * x[c] for c in range(i + 1, n))) / a[i][i]
    return x


def fit_logistic(rows, n, l2, free=(0,)):
    """rows — [(разреженные признаки [(номер, значение)], исход 0/1)]; l2 не штрафует признаки из free."""
    w = [0.0] * n
    for _ in range(12):
        g = [-(0 if i in free else l2) * w[i] for i in range(n)]
        h = [[(0 if i in free else l2) if i == j else 0.0 for j in range(n)] for i in range(n)]
        for x, y in rows:
            p = sigmoid(sum(w[i] * v for i, v in x))
            s = max(p * (1 - p), 1e-6)
            for i, v in x:
                g[i] += (y - p) * v
                for j, u in x:
                    h[i][j] += s * v * u
        step = solve(h, g)
        w = [wi + si for wi, si in zip(w, step)]
        if max(map(abs, step)) < 1e-4:
            break
    return w


def score(rows, w):
    """Логлосс, точность и калибровка по пяти корзинам предсказанного шанса."""
    loss = hit = 0
    bins = [[0, 0.0, 0] for _ in range(5)]
    for x, y in rows:
        p = sigmoid(sum(w[i] * v for i, v in x))
        loss -= math.log(p if y else 1 - p)
        hit += (p >= 0.5) == bool(y)
        b = bins[min(4, int(p * 5))]
        b[0] += 1
        b[1] += p
        b[2] += y
    return {"n": len(rows), "logloss": round(loss / len(rows), 4), "accuracy": round(hit / len(rows), 4),
            "calibration": [[b[0], round(b[1] / b[0], 3), round(b[2] / b[0], 3)] for b in bins if b[0]]}


def draft_rows(drafts, index):
    out = []
    for mid, (rad, dire, win, _rank) in drafts.items():
        x = [(0, 1.0)] + [(index[h], 1.0) for h in rad if h in index] + [(index[h], -1.0) for h in dire if h in index]
        out.append((int(mid), x, win))
    return out


def fit():
    drafts, games = load("drafts.json", {}), load("games.json", {})
    heroes = sorted({h for rad, dire, _w, _r in drafts.values() for h in rad + dire})
    index = {h: i + 1 for i, h in enumerate(heroes)}
    rows = draft_rows(drafts, index)
    train = [(x, y) for mid, x, y in rows if mid % 5]
    test = [(x, y) for mid, x, y in rows if mid % 5 == 0]
    best = None
    for l2 in (10, 100, 1000):
        w = fit_logistic(train, len(index) + 1, l2)
        s = score(test, w)
        print("драфт l2=%d: %s" % (l2, s), flush=True)
        if best is None or s["logloss"] < best[1]["logloss"]:
            best = (l2, s, w)
    l2, draft_score, _ = best
    wd = fit_logistic([(x, y) for _m, x, y in rows], len(index) + 1, l2)
    base = score(test, [math.log(sum(y for _x, y in train) / (len(train) - sum(y for _x, y in train)))] + [0.0] * len(index))

    def draft_logit(rad, dire):
        return wd[0] + sum(wd[index[h]] for h in rad if h in index) - sum(wd[index[h]] for h in dire if h in index)

    live = []
    for mid, g in games.items():
        d = draft_logit(g["r"], g["d"])
        kd = k = 0
        for minute in range(1, min(MAX_MIN, g["dur"] // 60) + 1):
            while k < len(g["kills"]) and g["kills"][k][0] <= minute * 60:
                kd += g["kills"][k][1]
                k += 1
            live.append((int(mid), [(0, 1.0), (1, d), (2, float(kd)), (3, kd * minute / MAX_MIN)], g["win"]))
    ltrain = [(x, y) for mid, x, y in live if mid % 5]
    ltest = [(x, y) for mid, x, y in live if mid % 5 == 0]
    wl = fit_logistic(ltrain, 4, 0.0)
    live_score = score(ltest, wl)
    prior = score(ltest, [wl[0], 1.0, 0.0, 0.0])
    print("в игре:", live_score, "\nтолько драфт на тех же строках:", prior, flush=True)
    wl = fit_logistic([(x, y) for _m, x, y in live], 4, 0.0)
    save(OUT, {
        "updated": int(time.time()), "source": "OpenDota: publicMatches и разобранные матчи",
        "draft": {"bias": round(wd[0], 4), "heroes": {str(h): round(wd[index[h]], 4) for h in heroes},
                  "matches": len(rows), "l2": l2, "test": draft_score, "test_base": base},
        "live": {"bias": round(wl[0], 4), "draft": round(wl[1], 4), "kills": round(wl[2], 4),
                 "kills_time": round(wl[3], 4), "max_min": MAX_MIN, "matches": len(games), "test": live_score,
                 "test_draft_only": prior}})
    print("записан", OUT)


if __name__ == "__main__":
    if sys.argv[1:2] == ["fetch"]:
        fetch(int(sys.argv[2]) if len(sys.argv) > 2 else 150, int(sys.argv[3]) if len(sys.argv) > 3 else 300)
    elif sys.argv[1:2] == ["fit"]:
        fit()
    else:
        sys.exit(__doc__)
