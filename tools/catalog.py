"""Каталог героев: ориентиры профи и тайминги предметов по всем героям OpenDota в версионированной папке.

python tools/catalog.py build [--root DIR] [--min-games 200] [--heroes 1,2,3]
"""
import argparse
import calendar
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tracker"))
import catalog_pack  # noqa: E402
import collect  # noqa: E402
import od  # noqa: E402

AUTHORED = os.path.join(ROOT, "catalog", "authored")
CHUNK = 20
KEEP = 4
TRIES = 6
PAUSE = 30
BOOTS = catalog_pack.BOOTS
URL_MAX = 9000       # запрос explorer длиннее (после кодирования) режем по героям: сервер не принимает длинных адресов
PATCH_PAD = 3 * 86400
# Формат каталога: поднимать при каждой смене правил сборки (что и как считается). Сервер пересобирает каталог,
# как только current.json старее формата кода (server/pipeline.CATALOG_FORMAT держится равным, тест).
# 1 — окно 365 дней (08.12); 2 — патчи, варианты сборки, ядро по свежему патчу, гейт текстов (09.12).
FORMAT = 2
MAX_PATCHES = 3      # окно роли — до трёх патчей (текущий, предыдущий, перед ним); дальше роль в пакет не идёт
CUR_MIN = 20         # игр на текущем патче, с которых ядро и вариант по умолчанию выбираются по его доле
PROGRESS = "_progress"   # сделанные запросы сборки: после 429 следующий запуск продолжает с них
PROGRESS_TTL = 36 * 3600
RETRY_TEXT = ("timeout", "connection slots", "OpenDota не отвечает")
ROLES = (1, 2, 3)
sleep = time.sleep  # в тестах подменяется


def default_root():
    base = os.environ.get("DT_DATA")
    return os.path.join(base, "_catalog") if base else os.path.join(ROOT, ".cache", "_catalog")


def retry(fn):
    """Вызывает fn; на таймауты и занятые слоты explorer ждёт 30 с, всего 6 попыток."""
    for attempt in range(TRIES):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            text = str(exc).lower()
            if attempt == TRIES - 1 or not any(t.lower() in text for t in RETRY_TEXT):
                raise
            sleep(PAUSE)


def load_authored(directory=AUTHORED):
    out = {}
    if os.path.isdir(directory):
        for name in sorted(os.listdir(directory)):
            if name.endswith(".json"):
                with open(os.path.join(directory, name), encoding="utf-8") as f:
                    data = json.load(f)
                out[int(data["hero_id"])] = data
    return out


def authored_digest(directory=AUTHORED):
    """Отпечаток папки авторских частей (имена и байты файлов). Пишется в current.json; сервер сверяет его со своим
    (server/pipeline.authored_digest — тот же расчёт, тест) и пересобирает каталог, как только тексты изменились."""
    h = hashlib.sha256()
    if os.path.isdir(directory):
        for name in sorted(os.listdir(directory)):
            if name.endswith(".json"):
                with open(os.path.join(directory, name), "rb") as f:
                    h.update(name.encode("utf-8") + b"\0" + f.read() + b"\0")
    return h.hexdigest()[:16]


def released(auth):
    """Авторская часть, которую можно отдавать игрокам: без review (старые пакеты) или со статусом approved — целиком;
    waits_for_human — ничего: герой идёт как auto по данным, пока человек не вычитал тексты."""
    return None if (auth.get("review") or {}).get("status") == "waits_for_human" else auth


def timing_keys(I, authored):
    keys = {k for k, v in I.items() if (v.get("cost") or 0) >= 2000 and v.get("components")}
    keys.update(BOOTS)
    for a in authored.values():
        keys.update(a.get("key_items") or [])
        keys.update(k for k in (a.get("core"), a.get("boots")) if k)
    return sorted(k for k in keys if k in I)


def rounded(value, digits=None):
    return round(float(value), digits) if value is not None else None


def role_block(r, trow, I):
    """Эталон роли из строки explorer (формат update_bench) плюс сапоги, core и key_items; None без точек lh."""
    n = int(r["n"])
    h = {"lane_role": r["lane_role"], "n": n,
         "lh": {str(mm): [rounded(r["l%d_%d" % (mm, q)]) for q in (50, 75, 90)] for mm in (10, 20, 30)},
         "gpm": [rounded(r["g50"]), rounded(r["g75"])],
         "deaths": {"win": rounded(r["dw"], 1), "loss": rounded(r["dl"], 1)},
         "timing": {}, "share": {}}
    if all(None in q[:2] for q in h["lh"].values()):
        return None
    cur = {}
    for t in trow:
        if t["hero_id"] == r["hero_id"] and t["lane_role"] == r["lane_role"] and t["med"] is not None:
            h["timing"][t["it"]] = round(float(t["med"]) / 60, 1)
            h["share"][t["it"]] = round(int(t["n"]) / n, 2)
            if t.get("ncur") is not None:
                cur[t["it"]] = int(t["ncur"])
    # на свежем патче (≥ CUR_MIN игр роли) ядро и ключевые предметы — по доле на нём, тайминги — по всему окну
    n_cur = int(r["ncur"]) if r.get("ncur") is not None else 0
    pick = {k: round(c / n_cur, 2) for k, c in cur.items()} if n_cur >= CUR_MIN else None
    h["core"], h["boots"], h["key_items"] = pick_keys(h["timing"], h["share"], I, pick_share=pick)
    h["_pick"] = pick  # для settle_core; в пакет не попадает
    return h


def pick_keys(timing, share, I, keep=None, pick_share=None):
    """(core, boots, key_items) по таймингам и долям матчей группы: доля ≥ 0,25, не сапоги, не компонент другого
    ключевого предмета, по минуте, не больше 6; сапоги группы (доля ≥ 0,10) первыми. keep — предмет, который
    нельзя убрать как компонент (ядро варианта). pick_share — доли для отбора (на свежем патче), иначе share."""
    share = share if pick_share is None else {k: pick_share.get(k, 0) for k in share}
    key = [k for k in share if k in I and (I[k].get("cost") or 0) >= 2000 and share[k] >= 0.25 and k not in BOOTS]
    # компонент другого ключевого предмета (Yasha при Manta) — не цель сам по себе
    parts = {c for k in key for c in (I[k].get("components") or [])} - {keep}
    key = [k for k in key if k not in parts]
    key.sort(key=lambda k: (timing[k], k))
    key = key[:6]
    core = key[0] if key else None
    boots = [k for k in BOOTS if k != "boots" and share.get(k, 0) >= 0.10]
    boots = max(boots, key=lambda k: share[k]) if boots else None
    if boots and boots not in key:
        key = ([boots] + key)[:6]
    return core, boots, key


def build_variants(blk, brows, I):
    """Варианты сборки роли по строкам builds_sql этой роли ([{core, it, n, med}]); см. builds-contract.md, раздел 1."""
    by_core = {}
    for b in brows:
        by_core.setdefault(b["core"], {})[b["it"]] = b
    out = []
    for core, items in by_core.items():
        own = items.get(core)
        if own is None or int(own["n"]) < catalog_pack.CAND_MIN or int(own["n"]) / blk["n"] < catalog_pack.CAND_SHARE:
            continue
        n = int(own["n"])
        timing = {k: round(float(b["med"]) / 60, 1) for k, b in items.items() if b["med"] is not None}
        share = {k: round(int(b["n"]) / n, 2) for k, b in items.items() if b["med"] is not None}
        n_cur = int(own["ncur"]) if own.get("ncur") is not None else 0
        pick = ({k: round(int(b["ncur"]) / n_cur, 2) for k, b in items.items() if b["med"] is not None and b.get("ncur") is not None}
                if n_cur >= CUR_MIN else None)
        _core, _boots, key = pick_keys(timing, share, I, keep=core, pick_share=pick)
        key = with_core(key, core, timing)
        v = {"core": core, "n": n, "share": round(n / blk["n"], 2),
             "timing": {k: timing[k] for k in key if k in timing}, "key_items": key}
        if own.get("ncur") is not None:
            v["n_cur"] = int(own["ncur"])  # сколько из этих игр сыграно на текущем патче
        out.append(v)
    out.sort(key=lambda v: (-v["n"], v["core"]))
    out = out[:catalog_pack.MAX_BUILDS]
    return out


def with_core(key, core, timing):
    """key_items, в которых обязательно есть core (он мог выпасть как компонент позднего предмета), по минуте."""
    return key if core in key else sorted(set(key[:5]) | {core}, key=lambda k: (timing.get(k, 0), k))


def settle_core(blk, variants, I):
    """Ядро роли и вариант по умолчанию — одно и то же: самое частое ядро матча (первый купленный кандидат) на текущем
    патче, если роль сыграна на нём не меньше CUR_MIN раз, иначе по всему окну. Нет вариантов — ядро по ключевым предметам.
    Правило компонента действует только на key_items: ядро роли остаётся в них, даже если оно компонент позднего предмета."""
    pick = blk.pop("_pick", None)
    if not variants:
        return
    fresh = blk.get("n_cur", 0) >= CUR_MIN and all("n_cur" in v for v in variants)
    best = max(variants, key=lambda v: (v["n_cur"] if fresh else 0, v["n"]))
    for v in variants:
        v.pop("default", None)
    best["default"] = True
    _core, blk["boots"], key = pick_keys(blk["timing"], blk["share"], I, keep=best["core"], pick_share=pick)
    blk["core"], blk["key_items"] = best["core"], with_core(key, best["core"], blk["timing"])


def pick_role_rows(rows_by_window, min_games, authored):
    """Какая строка explorer и какое окно патчей кормят каждую роль: [(роль, индекс окна, строка)].
    Окно 0 — текущий патч, 1 — текущий и предыдущий, 2 — ещё и перед ним. Роль берёт первое окно, где у неё
    хватает игр (и l10_50 ≥ 30); не хватило ни в одном — роль не попадает в пакет. Авторская роль попадает всегда."""
    out = {}
    for role in ROLES:
        for w, rows in enumerate(rows_by_window):
            r = next((c for c in rows if c["lane_role"] == role), None)
            if r is not None and int(r["n"]) >= min_games:
                if r["l10_50"] is not None and float(r["l10_50"]) >= 30:
                    out[role] = (w, r)
                break
    if authored:
        want = authored["lane_role"]
        picks = [(w, next((c for c in rows if c["lane_role"] == want), None)) for w, rows in enumerate(rows_by_window)]
        found = next(((w, r) for w, r in picks if r is not None and int(r["n"]) >= min_games), None)
        found = found or next(((w, r) for w, r in reversed(picks) if r is not None), None)
        if found is None:  # тот же выбор строки, что в update_bench: роль героя с наибольшим числом игр
            for w in reversed(range(len(rows_by_window))):
                if rows_by_window[w]:
                    r = max(rows_by_window[w], key=lambda c: c["n"])
                    found = (w, r)
                    break
        if found is not None and found[1]["lane_role"] not in out:
            out[found[1]["lane_role"]] = found
    return [(role, w, r) for role, (w, r) in sorted(out.items())]


def hero_pack(hid, H, windows, I, min_games, authored, version, built):
    """Пакет героя или None. windows — окна патчей от узкого к широкому (до MAX_PATCHES штук, вложенные);
    окно — {"patches": [...], "rows": [...], "trow": [...], "brow": [...]} со строками explorer только этого героя."""
    picked = pick_role_rows([w["rows"] for w in windows], min_games, authored)
    roles = {}
    for role, w, r in picked:
        win = windows[w]
        block = role_block(r, win["trow"], I)
        if block:
            block["patches"] = list(win["patches"])
            if r.get("ncur") is not None:
                block["n_cur"] = int(r["ncur"])
            block["builds"] = build_variants(block, [b for b in win["brow"] if b["lane_role"] == r["lane_role"]], I)
            settle_core(block, block["builds"], I)
            block.pop("_pick", None)
            roles[str(r["lane_role"])] = block
    if not roles:
        return None
    used = {p for b in roles.values() for p in b["patches"]}
    patches = [p for p in windows[-1]["patches"] if p in used]
    main = max(roles.values(), key=lambda b: (b["n"], -b["lane_role"]))["lane_role"]
    note = "турнирные матчи патча %s" % patches[0] + (" (+%s: мало игр)" % ", ".join(patches[1:]) if patches[1:] else "")
    return {"hero_id": hid, "key": H[hid]["key"], "name": H[hid]["name"],
            "level": "authored" if authored else "auto", "roles": roles, "main_role": main,
            "authored": authored, "patches": patches,
            "sources": {"bench": "opendota explorer, " + note, "built": built, "catalog": version}}


TEXT_MAX = 160
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


def role_numbers(roles):
    """Числа генерируемой части пакета (игры, крипы, GPM, тайминги, смерти): только их можно писать в текстах."""
    out = set()

    def walk(x):
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            out.update({float(x), float(round(x))})
        elif isinstance(x, dict):
            for k, v in x.items():
                if k not in ("share",):
                    walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
    for role in (roles or {}).values():
        walk({k: v for k, v in role.items() if k in ("n", "lh", "gpm", "deaths", "timing")})
    return out


def check_authored(auth, items=None, numbers=frozenset(), where="авторская часть"):
    """Проверка авторской части героя: этапы (минуты растут, предметы известны), тексты на двух языках, без чисел вне
    генерируемой части и не длиннее TEXT_MAX, у каждого совета есть источник из authored.sources. Любая ошибка — ValueError."""
    def bad(msg):
        raise ValueError("%s: %s" % (where, msg))

    def text(value, label, need=True):
        if not isinstance(value, str) or not value.strip():
            if need:
                bad("нет текста %s" % label)
            return
        if len(value) > TEXT_MAX:
            bad("текст %s длиннее %d символов" % (label, TEXT_MAX))
        for tok in NUM_RE.findall(value):
            if float(tok.replace(",", ".")) not in numbers:
                bad("число %s в тексте %s не из генерируемой части" % (tok, label))

    def stages(lst, label):
        last = 0
        for i, st in enumerate(lst or []):
            until = st.get("until")
            if until is None:
                if i != len(lst) - 1:
                    bad("%s: этап без конца не последний" % label)
            elif until <= last:
                bad("%s: минуты этапов не растут" % label)
            else:
                last = until
            for field in ("mode", "goal"):
                text(st.get(field), "%s[%d].%s" % (label, i, field))
                text(st.get(field + "_en"), "%s[%d].%s_en" % (label, i, field))
            for spec in st.get("items") or []:
                for k in spec.split("|"):
                    if items is not None and k not in items:
                        bad("%s: неизвестный предмет %s" % (label, k))
    stages(auth.get("stages"), "stages")
    for core, b in (auth.get("builds") or {}).items():
        if items is not None and core not in items:
            bad("builds: неизвестное ядро %s" % core)
        stages(b.get("stages"), "builds.%s.stages" % core)
        for k in b.get("key_items") or []:
            if items is not None and k not in items:
                bad("builds.%s: неизвестный предмет %s" % (core, k))
    sources = auth.get("sources") or {}
    for sid, src in sources.items():
        if not str(src.get("url", "")).startswith("https://"):
            bad("источник %s без https-ссылки" % sid)
    for i, tip in enumerate(auth.get("tips") or []):
        text(tip.get("ru"), "tips[%d].ru" % i)
        text(tip.get("en"), "tips[%d].en" % i)
        if not tip.get("src") or any(sid not in sources for sid in tip["src"]):
            bad("у совета %d нет источника из sources" % i)
    for st in list(auth.get("stages") or []) + [x for b in (auth.get("builds") or {}).values() for x in b.get("stages") or []]:
        if any(sid not in sources for sid in st.get("src") or []):
            bad("у этапа источник вне sources")


def check(version_dir, items=None, authored=None):
    """Проверка версии перед переключением; любая ошибка — исключение."""
    if items is None:
        items = collect.constants()[1]
    if authored is None:
        authored = load_authored()
    with open(os.path.join(version_dir, "index.json"), encoding="utf-8") as f:
        index = json.load(f)
    if not index.get("heroes"):
        raise ValueError("в индексе нет героев")
    for hid in authored:
        if str(hid) not in index["heroes"]:
            raise ValueError("нет авторского героя %s" % hid)
    for hid in index["heroes"]:
        with open(os.path.join(version_dir, "heroes", "%s.json" % hid), encoding="utf-8") as f:
            pack = json.load(f)
        if not pack.get("roles"):
            raise ValueError("героя %s нет ролей" % hid)
        sources = [(b, "роль " + r) for r, b in pack["roles"].items()]
        if pack.get("authored"):
            sources.append((pack["authored"], "авторская часть"))
            check_authored(pack["authored"], items, role_numbers(pack["roles"]), "герой %s, авторская часть" % hid)
        for block, where in sources:
            if "lh" in block:
                for mm in ("10", "20", "30"):
                    q = block["lh"].get(mm)
                    if not isinstance(q, list) or len(q) != 3:
                        raise ValueError("герой %s, %s: lh %s не из трёх чисел" % (hid, where, mm))
            names = [block.get("core"), block.get("boots")] + list(block.get("key_items") or [])
            for k in names:
                if k is not None and k not in items:
                    raise ValueError("герой %s, %s: неизвестный предмет %s" % (hid, where, k))
            builds = [] if where == "авторская часть" else block.get("builds") or []  # у авторской builds — словарь
            if sum(bool(v.get("default")) for v in builds) > 1:
                raise ValueError("герой %s, %s: больше одного варианта по умолчанию" % (hid, where))
            for v in builds:
                for k in [v.get("core")] + list(v.get("key_items") or []) + list(v.get("timing") or {}):
                    if k not in items:
                        raise ValueError("герой %s, %s: неизвестный предмет %s в варианте сборки" % (hid, where, k))


def versions(root):
    out = []
    if os.path.isdir(root):
        for name in os.listdir(root):
            m = re.fullmatch(r"v(\d+)", name)
            if m and os.path.isdir(os.path.join(root, name)):
                out.append(int(m.group(1)))
    return sorted(out)


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def patch_windows(now=None):
    """Окна патчей для ориентиров: ([текущий], [текущий, предыдущий], [… и перед ним]) и дата отсечки по времени
    для SQL — выход самого старого из них минус трое суток.
    Список патчей — constants/patch OpenDota (имя, дата выхода); текущий — последний уже вышедший.
    match_patch в explorer знает патчи без буквы («7.42», а не «7.42a»)."""
    now = now or time.time()
    stamp = lambda p: calendar.timegm(time.strptime(p["date"][:19], "%Y-%m-%dT%H:%M:%S"))
    out = sorted((p for p in od.get("constants/patch", ttl=86400) if stamp(p) <= now), key=stamp)
    if not out:
        raise ValueError("OpenDota не назвал ни одного вышедшего патча")
    names = [p["name"] for p in reversed(out)][:MAX_PATCHES]  # от нового к старому
    return [names[:k] for k in range(1, len(names) + 1)], stamp(out[-len(names)]) - PATCH_PAD


class Progress:
    """Ответы explorer, уже полученные этой сборкой, лежат в <root>/_progress по хешу запроса: после 429 или сбоя
    следующий запуск берёт их оттуда и продолжает с первого неполученного запроса."""

    def __init__(self, root):
        self.dir = os.path.join(root, PROGRESS)

    def get(self, sql):
        try:
            with open(self.path(sql), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        return data["rows"] if time.time() - data.get("t", 0) < PROGRESS_TTL else None

    def put(self, sql, rows):
        os.makedirs(self.dir, exist_ok=True)
        od.atomic_write_json(self.path(sql), {"t": time.time(), "rows": rows})

    @property
    def saved(self):
        return len(os.listdir(self.dir)) if os.path.isdir(self.dir) else 0

    def path(self, sql):
        return os.path.join(self.dir, hashlib.md5(sql.encode("utf-8")).hexdigest() + ".json")

    def clear(self):
        shutil.rmtree(self.dir, ignore_errors=True)


progress = None  # Progress текущей сборки; без неё (тесты функций) запросы идут напрямую


def query(sql):
    """Строки explorer: из прогресса сборки, иначе запрос (с повторами) и запись в прогресс."""
    rows = progress.get(sql) if progress else None
    if rows is None:
        rows = retry(lambda: od.explorer(sql))
        if progress:
            progress.put(sql, rows)
    return rows


def explorer_split(make_sql, ids):
    """Строки explorer по героям ids; запрос, не влезающий в URL_MAX, режется пополам по героям."""
    sql = make_sql(ids)
    if len(urllib.parse.quote(sql)) > URL_MAX and len(ids) > 1:
        half = len(ids) // 2
        return explorer_split(make_sql, ids[:half]) + explorer_split(make_sql, ids[half:])
    return query(sql)


def build(root, min_games=200, only=None, authored_dir=AUTHORED, now=None):
    """Собирает новую версию каталога; возвращает её имя. Сбой оставляет прежний current.json.
    Лимит OpenDota (429) обрывает сборку понятной ошибкой OpenDotaLimit; сделанные запросы остаются в
    <root>/_progress, и следующий запуск продолжает с места обрыва."""
    global progress
    progress = Progress(root)
    try:
        return _build(root, min_games, only, authored_dir, now)
    except od.OpenDotaLimit as exc:
        raise od.OpenDotaLimit("каталог не собран до конца: %s Получено запросов explorer: %d, они сохранены "
                               "в %s — следующий запуск продолжит с них" % (exc, progress.saved, progress.dir)) from exc
    finally:
        progress = None


def _build(root, min_games, only, authored_dir, now):
    H, I, _by_id = collect.constants()
    ids = sorted(only) if only else sorted(H)
    unknown = [h for h in ids if h not in H]
    if unknown:
        raise ValueError("неизвестные герои: %s" % unknown)
    authored = {h: r for h, a in load_authored(authored_dir).items() if h in ids for r in [released(a)] if r}
    keys = timing_keys(I, authored)
    patch_sets, since = patch_windows(now)
    data = {hid: [{"patches": ps, "rows": [], "trow": [], "brow": []} for ps in patch_sets] for hid in ids}
    for i in range(0, len(ids), CHUNK):
        chunk = ids[i:i + CHUNK]
        csv = lambda hs: ",".join(str(h) for h in hs)
        for w, ps in enumerate(patch_sets):
            for r in explorer_split(lambda hs: collect.bench_sql(csv(hs), since, ps), chunk):
                data[r["hero_id"]][w]["rows"].append(r)
        plan = {hid: pick_role_rows([win["rows"] for win in data[hid]], min_games, authored.get(hid)) for hid in chunk}
        for w, ps in enumerate(patch_sets):
            need = [hid for hid in chunk if any(x[1] == w for x in plan[hid])]
            if not need:
                continue
            for t in explorer_split(lambda hs: collect.timing_sql(csv(hs), keys, since, ps), need):
                data[t["hero_id"]][w]["trow"].append(t)
            pool = {}
            for hid in need:
                for role, wi, r in plan[hid]:
                    block = role_block(r, data[hid][w]["trow"], I) if wi == w else None
                    if block:
                        pool[(hid, role)] = catalog_pack.candidate_pool(block["n"], block["share"], I)
            if not pool:
                continue
            hs = sorted({hid for hid, _ in pool})
            for b in explorer_split(lambda hh: collect.builds_sql(
                    csv(hh), keys, since, ps, {k: v for k, v in pool.items() if k[0] in hh}), hs):
                data[b["hero_id"]][w]["brow"].append(b)
    nums = versions(root)
    version = "v%d" % ((nums[-1] if nums else 0) + 1)
    built = int(time.time())
    tmp = os.path.join(root, version + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        index = {"version": version, "built": built, "min_games": min_games, "heroes": {}}
        for hid in ids:
            pack = hero_pack(hid, H, data[hid], I, min_games, authored.get(hid), version, built)
            if pack is None:
                continue
            write_json(os.path.join(tmp, "heroes", "%d.json" % hid), pack)
            index["heroes"][str(hid)] = {"name": pack["name"], "level": pack["level"],
                                         "roles": sorted(int(r) for r in pack["roles"]), "main_role": pack["main_role"],
                                         "patches": pack["patches"]}
        write_json(os.path.join(tmp, "index.json"), index)
        check(tmp, I, authored)
        os.replace(tmp, os.path.join(root, version))
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    od.atomic_write_json(os.path.join(root, "current.json"), {"version": version, "built": built, "format": FORMAT,
                                                                 "authored": authored_digest(authored_dir)})
    for n in versions(root)[:-KEEP]:
        shutil.rmtree(os.path.join(root, "v%d" % n), ignore_errors=True)
    if progress:
        progress.clear()
    return version


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--root", default=default_root())
    b.add_argument("--min-games", type=int, default=200)
    b.add_argument("--heroes", help="id через запятую (для отладки)")
    args = ap.parse_args(argv)
    only = [int(x) for x in args.heroes.split(",") if x] if args.heroes else None
    try:
        version = build(args.root, args.min_games, only)
    except od.OpenDotaLimit as exc:  # без трассировки: сервер кладёт хвост stderr в ошибку задачи
        sys.exit(str(exc))
    print("каталог %s готов: %s" % (version, args.root))


if __name__ == "__main__":
    main()
