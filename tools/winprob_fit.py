"""Шанс победы: сбор выборки с OpenDota и подгонка двух моделей. Пишет docs/data/winprob.json.

python tools/winprob_fit.py fetch [страниц драфтов] [страниц игр]   выборка в .cache/winprob/ (страница — один запрос)
python tools/winprob_fit.py fit                                    подгонка и проверка на отложенных матчах

Модель драфта: логистическая регрессия, вес у каждого героя (свой +1, чужой -1) и смещение стороны; рейтинговые матчи.
Модель в игре: шанс драфта + разница счёта убийств с поправкой на минуту; профессиональные матчи (у них есть
время каждого убийства). Обе модели берут только то, что игрок и так видит на экране."""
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
MAX_MIN = 60


def get(path):
    for delay in (2, 10, 30, 60):
        try:
            with urllib.request.urlopen(urllib.request.Request(API + path, headers={"User-Agent": "winprob-fit"}),
                                        timeout=30) as r:
                time.sleep(11)  # запрос к explorer стоит 10 обычных; лимит без ключа — 60 в минуту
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


def fetch(pages, game_pages):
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
    last = min(map(int, games)) if games else 10 ** 12
    for _ in range(game_pages):  # страница — 800 профессиональных матчей (по 10 строк игроков) одним запросом
        sql = ("SELECT pm.match_id, pm.player_slot, pm.hero_id, pm.kills_log, m.radiant_win, m.duration "
               "FROM player_matches pm JOIN matches m ON m.match_id = pm.match_id WHERE m.match_id < %d "
               "AND pm.kills_log IS NOT NULL ORDER BY pm.match_id DESC LIMIT 8000" % last)
        rows = {}
        for r in get("explorer?sql=" + urllib.parse.quote(sql))["rows"]:
            rows.setdefault(r["match_id"], []).append(r)
        for mid, players in rows.items():
            last = min(last, mid)
            if len(players) != 10 or players[0]["radiant_win"] is None or players[0]["duration"] < 600:
                continue  # в том числе матч, разрезанный границей страницы
            rad = [p for p in players if p["player_slot"] < 128]
            kills = sorted((k["time"], 1 if p["player_slot"] < 128 else -1) for p in players for k in p["kills_log"])
            games[str(mid)] = {"r": [p["hero_id"] for p in rad],
                               "d": [p["hero_id"] for p in players if p["player_slot"] >= 128],
                               "win": int(players[0]["radiant_win"]), "dur": players[0]["duration"], "kills": kills}
        save(os.path.join(CACHE, "games.json"), games)
        print("игры: %d матчей" % len(games), flush=True)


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

    # В игре: только счёт и минута. Веса героев из рейтинговых матчей на профессиональных не работают, поэтому
    # драфт здесь не признак: оверлей прибавляет логит драфта как есть (допущение), и на горне шанс не прыгает.
    live = []
    for mid, g in games.items():
        kd = k = 0
        for minute in range(1, min(MAX_MIN, g["dur"] // 60) + 1):
            while k < len(g["kills"]) and g["kills"][k][0] <= minute * 60:
                kd += g["kills"][k][1]
                k += 1
            live.append((int(mid), [(0, 1.0), (1, float(kd)), (2, kd * minute / MAX_MIN)], g["win"]))
    ltrain = [(x, y) for mid, x, y in live if mid % 5]
    ltest = [(x, y) for mid, x, y in live if mid % 5 == 0]
    wl = fit_logistic(ltrain, 3, 0.0)
    live_score = score(ltest, wl)
    live_base = score(ltest, [wl[0], 0.0, 0.0])
    print("в игре: %s; без счёта на тех же строках: %s" % (live_score, live_base), flush=True)
    wl = fit_logistic([(x, y) for _m, x, y in live], 3, 0.0)
    save(OUT, {
        "updated": int(time.time()),
        "source": "OpenDota explorer: рейтинговые матчи (драфт) и профессиональные матчи (счёт по минутам)",
        "draft": {"bias": round(wd[0], 4), "heroes": {str(h): round(wd[index[h]], 4) for h in heroes},
                  "matches": len(rows), "l2": l2, "test": draft_score, "test_base": base},
        "live": {"bias": 0.0, "draft": 1.0, "kills": round(wl[1], 4), "kills_time": round(wl[2], 4),
                 "max_min": MAX_MIN, "matches": len(games), "test": live_score, "test_base": live_base}})
    print("записан", OUT)


if __name__ == "__main__":
    if sys.argv[1:2] == ["fetch"]:
        fetch(int(sys.argv[2]) if len(sys.argv) > 2 else 4, int(sys.argv[3]) if len(sys.argv) > 3 else 3)
    elif sys.argv[1:2] == ["fit"]:
        fit()
    else:
        sys.exit(__doc__)
