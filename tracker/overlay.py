"""Текстовый оверлей поверх Dota 2 в стиле Dota Plus: крипы против профи, тайминг ключевого предмета, советы.

Безопасность (VAC): оверлей — отдельное окно Windows поверх игры. Он НЕ читает память Dota, НЕ встраивается в её
процесс, НЕ меняет файлы игры и НЕ нажимает клавиши. Данные приходят только из официального Game State
Integration (Valve сама шлёт JSON на 127.0.0.1) и из файлов трекера. Окно прозрачно для мыши и не забирает фокус.
Чтобы окно было видно поверх игры, Dota должна идти в режиме «Окно без рамки» (borderless).

Окно рисуется на tkinter Canvas: скруглённая панель, крупная метрика крипов с полоской до контрольной минуты, строка
ключевого предмета, смерти точками, акцентная плашка контрольной точки и совет. Модель отдаёт структурированный кадр
(dict), окно только рисует и перерисовывает его лишь когда кадр изменился.

Запуск: pythonw tracker/overlay.py        — оверлей (заменяет голосовой coach.py, порт тот же: 3010)
        python tracker/overlay.py --demo  — показать окно на симуляции 32 минут за ~30 секунд
        python tracker/overlay.py --test  — напечатать кадры симуляции в консоль, без окна
"""
import argparse
import json
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coach import (CHECKPOINTS, HERO_IDS, PORT, POST_GAME, PRE_GAME, ROOT, Coach, GSIHandler,  # noqa: E402
                   goal_level, item_names, load_json)
from rules import GOAL_LEVELS, PLAYBOOK, pro_lh_at  # noqa: E402

IN_GAME = "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"
SHOW_STATES = {PRE_GAME, IN_GAME, "DOTA_GAMERULES_STATE_STRATEGY_TIME", "DOTA_GAMERULES_STATE_HERO_SELECTION"}
STALE_SEC = 20        # нет данных GSI дольше — прячем окно
TOAST_SEC = 12        # сколько держится сообщение о контрольной точке
TIP_SEC = 45          # смена совета
POST_GAME_SEC = 30    # после конца игры окно ещё висит столько секунд

RENDER_MS = 100       # цикл опроса модели; окно перерисовывается только при изменении кадра
FADE_MS = 200         # плавное появление и исчезновение
FADE_STEP_MS = 16
RELOAD_CHECK_SEC = 60  # как часто смотреть, не обновился ли код оверлея
WATCHED_FILES = ("overlay.py", "coach.py", "rules.py")

GOOD, BAD, WARN, TEXT, MUTED = "good", "bad", "warn", "text", "muted"
COLORS = {GOOD: "#6fdc8c", BAD: "#ff6b6b", WARN: "#ffca5c", TEXT: "#eef1f5", MUTED: "#b4bcc8"}
# палитра панели: тёмный фон под игру, золотой акцент как у Dota Plus
BG, BORDER, HAIRLINE, TRACK = "#0f1318", "#2a323d", "#232a33", "#222a34"
GOLD, DIM, KEY_COLOR = "#e0b75a", "#9aa5b3", "#010203"
PANEL_WIDTH = 320     # px при масштабе шрифта 12 (значение по умолчанию)
HERO_RU = {67: "Спектр", 8: "Джаггернаут", 104: "Легион", 44: "Фантомка"}


def mmss(minutes):
    sec = max(0, int(round(minutes * 60)))
    return "%d:%02d" % (sec // 60, sec % 60)


def load_last_goal():
    """Цели из разбора последней катки на каждом герое: {hero_id: "текст"} (вариант B, иначе A)."""
    try:
        data = os.path.join(ROOT, "docs", "data")
        player = load_json(os.path.join(data, "index.json"))["players"][0]["account_id"]
        matches = load_json(os.path.join(data, "p%d.json" % player))["matches"]
        ai = load_json(os.path.join(data, "ai.json"))["matches"]
    except (OSError, ValueError, KeyError, IndexError):
        return {}
    goals = {}
    for m in sorted(matches, key=lambda m: -m.get("t", 0)):
        hid = m.get("hero")
        if hid in goals or str(m.get("id")) not in ai:
            continue
        arms = ai[str(m["id"])]
        for arm in ("B", "A"):
            out = (arms.get(arm) or {}).get("out") or {}
            if (arms.get(arm) or {}).get("ok") and out.get("goals"):
                goals[hid] = out["goals"][0].get("actionRu")
                break
    return goals


def load_item_names():
    try:
        items = load_json(os.path.join(ROOT, "docs", "data", "const.json"))["items"]
    except (OSError, ValueError, KeyError):
        return {}
    return {k: v[0] for k, v in items.items() if isinstance(v, list) and v}


def tips_for(hero_id, minute, core_missing, alive):
    """Советы из playbook правил трекера под стадию игры."""
    if not alive:
        rules = ["R-DEATHS"]
    elif minute < 10:
        rules = ["R-CS10", "R-BOOTS"] if minute < 7 else ["R-CS10"]
    elif minute < 20:
        rules = ["R-CS20"] + (["R-CORE"] if core_missing else [])
    else:
        rules = ["R-CS30", "R-DEATHS"]
    out = []
    for r in rules:
        p = PLAYBOOK.get(r) or {}
        out += p.get(str(hero_id), []) + p.get("*", [])
    return out


class OverlayModel:
    """Чистая логика оверлея: принимает состояние GSI, отдаёт кадр — список строк (текст, цвет). Без окна, тестируется."""

    def __init__(self, config=None, bench=None, levels=None, item_ru=None, last_goals=None, clock=time.monotonic):
        self.clock = clock
        self.toasts = []
        self.coach = Coach(say=self._toast, log_path=None, config=config, bench=bench, levels=levels)
        self.config = self.coach.config
        self.bench = self.coach.bench
        self.last_goals = load_last_goal() if last_goals is None else last_goals
        self.item_ru = load_item_names() if item_ru is None else item_ru
        self.lock = threading.Lock()
        self.state = None
        self.seen_at = None
        self.post_game_at = None
        self.core_done_at = None
        self.match_id = None

    def _toast(self, text):
        self.toasts.append((self.clock(), text))

    def handle(self, state):
        with self.lock:
            match_id = str((state.get("map") or {}).get("matchid") or "")
            if match_id and match_id != self.match_id:
                self.match_id = match_id
                self.core_done_at = None
                self.post_game_at = None
                self.toasts = []
            self.coach.handle(state)
            self.state = state
            self.seen_at = self.clock()
            if (state.get("map") or {}).get("game_state") == POST_GAME and self.post_game_at is None:
                self.post_game_at = self.clock()

    def frame(self):
        """Кадр для окна (dict). visible — показывать ли окно; остальные поля — структура для рисования:
        header {hero, clock}; end {results} (после игры) или cs, item, deaths, toast, note; lines — то же плоским
        текстом [(текст, цвет)] для консоли и тестов."""
        with self.lock:
            now = self.clock()
            st = self.state
            if st is None or now - self.seen_at > STALE_SEC:
                return hidden_frame()
            map_data = st.get("map") or {}
            game_state = map_data.get("game_state")
            if game_state == POST_GAME:
                if now - (self.post_game_at or now) > POST_GAME_SEC:
                    return hidden_frame()
            elif game_state not in SHOW_STATES:
                return hidden_frame()

            hero_raw = (st.get("hero") or {}).get("name", "").removeprefix("npc_dota_hero_")
            hero_id = HERO_IDS.get(hero_raw)
            player = st.get("player") or {}
            lh = int(player.get("last_hits") or 0)
            deaths = int(player.get("deaths") or 0)
            alive = (st.get("hero") or {}).get("alive", True) is not False
            minute = float(map_data.get("clock_time") or 0) / 60
            f = hidden_frame()
            f["visible"] = True
            f["header"] = {"hero": HERO_RU.get(hero_id) or hero_raw.replace("_", " ").title() or "Dota",
                           "clock": mmss(minute) if minute > 0 else "до горна"}

            if game_state == POST_GAME:
                res = self.coach.checkpoint_results
                f["end"] = {"results": [
                    {"minute": m, "last_hits": res[m]["last_hits"], "target": res[m]["target"],
                     "color": cs_color(res[m]["last_hits"] - res[m]["target"])}
                    for m in CHECKPOINTS if m in res]}
                f["lines"] = frame_lines(f)
                return f

            hero_bench = (self.bench.get("heroes") or {}).get(str(hero_id)) or {}
            lh_bench = hero_bench.get("lh") or {}
            levels = self.coach.levels.get(hero_id) or {}
            if hero_id and lh_bench and minute > 0:
                level = goal_level(levels, minute)
                pace = round(pro_lh_at(lh_bench, minute, level))
                diff = lh - pace
                cs = {"lh": lh, "pace": pace, "diff": diff, "color": cs_color(diff), "per_min": None, "next": None}
                nxt = next((m for m in CHECKPOINTS if m > minute), None)
                if nxt:
                    target = round(pro_lh_at(lh_bench, nxt, goal_level(levels, nxt)))
                    cs["next"] = {"minute": nxt, "target": target, "left": max(0, target - lh),
                                  "label": GOAL_LEVELS[goal_level(levels, nxt)],
                                  "progress": ratio(lh, target), "pace_mark": ratio(pace, target)}
                f["cs"] = cs
            elif minute > 0:
                f["cs"] = {"lh": lh, "pace": None, "diff": None, "color": TEXT, "per_min": lh / minute, "next": None}

            hero_cfg = (self.config.get("heroes") or {}).get(str(hero_id)) or {}
            core = hero_cfg.get("core")
            timing = (hero_bench.get("timing") or {}).get(core)
            items = item_names(st.get("items") or {})
            core_missing = bool(core) and core not in items and self.core_done_at is None
            if core and core in items and self.core_done_at is None:
                self.core_done_at = minute
            if core and timing is not None:
                name = self.item_ru.get(core) or core.replace("_", " ").title()
                if self.core_done_at is not None:
                    late = self.core_done_at - timing
                    f["item"] = {"name": name, "state": "done", "time": mmss(self.core_done_at),
                                 "pro": mmss(timing), "color": GOOD if late <= 1 else WARN}
                elif minute > 0:
                    left = timing - minute
                    if left >= 0:
                        f["item"] = {"name": name, "state": "wait", "time": mmss(left), "pro": mmss(timing),
                                     "color": TEXT}
                    else:
                        f["item"] = {"name": name, "state": "late", "time": mmss(-left), "pro": mmss(timing),
                                     "color": BAD}

            if deaths:
                limit = (self.config.get("goals") or {}).get("deaths_max", 4)
                f["deaths"] = {"count": deaths, "limit": limit,
                               "color": GOOD if deaths < limit else WARN if deaths == limit else BAD}

            self.toasts = [(t, x) for t, x in self.toasts if now - t <= TOAST_SEC]
            if self.toasts:
                f["toast"] = self.toasts[-1][1]

            goal = self.last_goals.get(hero_id)
            if goal and minute < 3:
                f["note"] = {"kind": "goal", "label": "Цель с прошлой катки", "text": goal}
            else:
                tips = tips_for(hero_id, minute, core_missing, alive)
                if tips:
                    f["note"] = {"kind": "tip", "label": "Совет", "text": tips[int(now // TIP_SEC) % len(tips)]}
            f["lines"] = frame_lines(f)
            return f


def hidden_frame():
    return {"visible": False, "header": None, "end": None, "cs": None, "item": None, "deaths": None,
            "toast": None, "note": None, "lines": []}


def ratio(value, total):
    """Доля 0..1 для полоски прогресса."""
    return max(0.0, min(1.0, value / total)) if total else 0.0


def cs_color(diff):
    return GOOD if diff >= 0 else WARN if diff >= -8 else BAD


def frame_lines(f):
    """Плоский текстовый вид кадра [(текст, цвет)] — для консоли (--test) и проверок."""
    h = f["header"]
    lines = [("%s · %s" % (h["hero"], h["clock"]), MUTED)]
    if f["end"]:
        done = " · ".join("%d′ %d/%d" % (r["minute"], r["last_hits"], r["target"]) for r in f["end"]["results"])
        lines.append(("Игра окончена. Крипы: %s" % (done or "контрольных точек не было"), TEXT))
        return lines
    cs = f["cs"]
    if cs and cs["pace"] is not None:
        lines.append(("Крипы %d · темп цели %d (%+d)" % (cs["lh"], cs["pace"], cs["diff"]), cs["color"]))
        nxt = cs["next"]
        if nxt:
            lines.append(("К %d:00 нужно %d (ещё %d) — %s" % (nxt["minute"], nxt["target"], nxt["left"],
                                                              nxt["label"]), MUTED))
    elif cs:
        lines.append(("Крипы %d · %.1f в минуту" % (cs["lh"], cs["per_min"]), TEXT))
    it = f["item"]
    if it:
        if it["state"] == "done":
            lines.append(("%s ✓ %s (профи %s)" % (it["name"], it["time"], it["pro"]), it["color"]))
        elif it["state"] == "wait":
            lines.append(("%s: профи к %s, осталось %s" % (it["name"], it["pro"], it["time"]), it["color"]))
        else:
            lines.append(("%s опаздывает на %s" % (it["name"], it["time"]), it["color"]))
    d = f["deaths"]
    if d:
        lines.append(("Смертей %d из лимита %d" % (d["count"], d["limit"]), d["color"]))
    if f["toast"]:
        lines.append(("» " + f["toast"], WARN))
    n = f["note"]
    if n:
        lines.append(("%s: %s" % (n["label"], n["text"]), TEXT if n["kind"] == "goal" else MUTED))
    return lines


# ---------- самообновление ----------

def watched_mtimes(directory=None):
    """mtime файлов, смена которых означает «код обновился»: {имя: mtime или None}."""
    directory = directory or os.path.dirname(os.path.abspath(__file__))
    out = {}
    for name in WATCHED_FILES:
        try:
            out[name] = os.stat(os.path.join(directory, name)).st_mtime
        except OSError:
            out[name] = None
    return out


def should_restart(baseline, current, window_hidden):
    """Перезапускать ли оверлей: код изменился И окно сейчас скрыто (игры нет). Во время игры — никогда."""
    return bool(window_hidden) and baseline != current


def restart_argv():
    """Аргументы для os.execv. В Windows execv не квотирует аргументы, поэтому пути с пробелами берём в кавычки."""
    argv = [sys.executable] + sys.argv
    if os.name == "nt":
        argv = ['"%s"' % a if " " in a and not a.startswith('"') else a for a in argv]
    return argv


def code_compiles(directory=None):
    """Не перезапускаемся в недописанный git pull'ом файл: все наблюдаемые файлы должны компилироваться."""
    directory = directory or os.path.dirname(os.path.abspath(__file__))
    try:
        for name in WATCHED_FILES:
            with open(os.path.join(directory, name), "rb") as fh:
                compile(fh.read(), name, "exec")
    except (OSError, SyntaxError, ValueError):
        return False
    return True


# ---------- окно ----------

def make_click_through(root):
    """Windows: окно не ловит мышь, не берёт фокус и не видно в Alt+Tab. Только стили своего окна, игру не трогаем."""
    if os.name != "nt":
        return
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    gwl_exstyle = -20
    style = user32.GetWindowLongW(hwnd, gwl_exstyle)
    style |= 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000  # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
    user32.SetWindowLongW(hwnd, gwl_exstyle, style)


def mix(c1, c2, t):
    """Смесь двух цветов #rrggbb: t=0 — c1, t=1 — c2 (для тонированных плашек)."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def rounded_points(x0, y0, x1, y1, r):
    """Вершины скруглённого прямоугольника для Canvas.create_polygon(..., smooth=True)."""
    return [x0 + r, y0, x0 + r, y0, x1 - r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y0 + r, x1, y1 - r, x1, y1 - r,
            x1, y1, x1 - r, y1, x1 - r, y1, x0 + r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y1 - r, x0, y0 + r,
            x0, y0 + r, x0, y0]


class OverlayWindow:
    """Окно без рамки на tkinter Canvas. Перерисовывается только при изменении кадра; показ и скрытие — плавно."""

    def __init__(self, model, x=24, y=None, font_size=12, alpha=0.88, backdrop=None, autoreload=False):
        import tkinter as tk
        from tkinter import font as tkfont
        self.tk, self.tkfont = tk, tkfont
        self.model = model
        self.alpha = alpha
        self.autoreload = autoreload
        self.server = None  # HTTP-сервер GSI: перед перезапуском закрываем, чтобы освободить порт
        self.scale = font_size / 12
        self.width = round(PANEL_WIDTH * self.scale)
        # Windows: углы прозрачны через цвет-ключ. Иначе обычный прямоугольник (backdrop — только для превью).
        self.rounded = os.name == "nt" or backdrop is not None
        canvas_bg = KEY_COLOR if os.name == "nt" else (backdrop or BG)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.0)
        if os.name == "nt":
            self.root.attributes("-transparentcolor", KEY_COLOR)
        self.root.configure(bg=canvas_bg)
        self.canvas = tk.Canvas(self.root, width=self.width, height=10, bg=canvas_bg, bd=0, highlightthickness=0)
        self.canvas.pack()
        self._init_fonts()
        self.x = x
        self.y = y if y is not None else int(self.root.winfo_screenheight() * 0.30)
        self.last = None        # последний нарисованный кадр
        self.want = False       # хотим ли показывать окно
        self.cur_alpha = 0.0
        self._fade_job = None
        self.tick = 0
        self.watch_base = watched_mtimes()
        self.next_watch = time.monotonic() + RELOAD_CHECK_SEC
        self.root.update_idletasks()
        make_click_through(self.root)

    # --- шрифты ---
    def _init_fonts(self):
        families = set(self.tkfont.families(self.root))
        first = lambda *names: next((n for n in names if n in families), None)  # noqa: E731
        self.sans = first("Segoe UI", "Inter", "Noto Sans", "DejaVu Sans") or "TkDefaultFont"
        self.semi = first("Segoe UI Semibold", "Inter SemiBold")
        self._metrics = {}

    def font(self, size, semi=False):
        px = max(6, round(size * self.scale))
        if semi:
            return (self.semi, px) if self.semi else (self.sans, px, "bold")
        return (self.sans, px)

    def line_h(self, font):
        if font not in self._metrics:
            self._metrics[font] = self.tkfont.Font(root=self.root, font=font)
        return self._metrics[font].metrics("linespace")

    def text_w(self, font, text):
        self.line_h(font)
        return self._metrics[font].measure(text)

    # --- рисование ---
    def _text(self, x, y, text, font, fill, anchor="nw", width=None):
        return self.canvas.create_text(x, y, text=text, font=font, fill=fill, anchor=anchor, width=width or 0)

    def _hair(self, y, pad):
        self.canvas.create_line(pad, y, self.width - pad, y, fill=HAIRLINE)

    def draw(self, f):
        """Полная перерисовка панели по кадру; высота окна — по содержимому."""
        c, s, W = self.canvas, self.scale, self.width
        c.delete("all")
        pad, gap = round(14 * s), round(12 * s)
        y = pad
        y = self._draw_header(f["header"], y, pad)
        if f["end"]:
            y = self._draw_end(f["end"], y + gap, pad)
        else:
            for part, draw in (("cs", self._draw_cs), ("item", self._draw_item), ("deaths", self._draw_deaths),
                               ("toast", self._draw_toast), ("note", self._draw_note)):
                if f[part]:
                    y = draw(f[part], y + gap, pad)
        height = y + pad
        r = round(12 * s) if self.rounded else 0
        c.create_polygon(rounded_points(1, 1, W - 1, height - 1, r), smooth=bool(r), fill=BG, outline=BORDER,
                         tags="panel")
        c.tag_lower("panel")
        c.configure(width=W, height=height)
        self.root.geometry("%dx%d+%d+%d" % (W, height, self.x, self.y))

    def _draw_header(self, h, y, pad):
        s, W = self.scale, self.width
        name_font, clock_font = self.font(11, semi=True), self.font(11)
        th = self.line_h(name_font)
        bar = max(2, round(3 * s))
        self.canvas.create_rectangle(pad, y + 2, pad + bar, y + th - 2, fill=GOLD, outline=GOLD)
        self._text(pad + bar + round(8 * s), y, h["hero"], name_font, GOLD)
        self._text(W - pad, y, h["clock"], clock_font, COLORS[TEXT], anchor="ne")
        y += th + round(9 * s)
        self._hair(y, pad)
        return y

    def _draw_cs(self, cs, y, pad):
        c, s, W = self.canvas, self.scale, self.width
        label_f, small_f = self.font(8, semi=True), self.font(9)
        big_f, diff_f = self.font(27, semi=True), self.font(12, semi=True)
        self._text(pad, y, "КРИПЫ", label_f, DIM)
        if cs["pace"] is not None:
            self._text(W - pad, y, "темп цели %d" % cs["pace"], small_f, COLORS[MUTED], anchor="ne")
        y += self.line_h(small_f) + round(1 * s)
        big_h = self.line_h(big_f)
        self._text(pad, y, str(cs["lh"]), big_f, COLORS[TEXT])
        color = COLORS[cs["color"]]
        if cs["pace"] is not None:
            x = pad + self.text_w(big_f, str(cs["lh"])) + round(10 * s)
            txt = ("%+d" % cs["diff"]).replace("-", "−")
            ch, cw = self.line_h(diff_f) + round(4 * s), self.text_w(diff_f, txt) + round(14 * s)
            cy = y + big_h * 0.58
            c.create_polygon(rounded_points(x, cy - ch / 2, x + cw, cy + ch / 2, ch / 2), smooth=True,
                             fill=mix(color, BG, 0.78), outline="")
            self._text(x + cw / 2, cy, txt, diff_f, color, anchor="center")
        else:
            self._text(W - pad, y + big_h - round(6 * s), "%.1f в минуту" % cs["per_min"], small_f,
                       COLORS[MUTED], anchor="se")
        y += big_h + round(4 * s)
        nxt = cs["next"]
        if nxt:
            x0, x1, th = pad, W - pad, max(3, round(5 * s))
            yb = y + round(3 * s)
            c.create_line(x0 + th / 2, yb, x1 - th / 2, yb, width=th, fill=TRACK, capstyle="round")
            fill_to = x0 + th / 2 + (x1 - x0 - th) * nxt["progress"]
            if nxt["progress"] > 0:
                c.create_line(x0 + th / 2, yb, fill_to, yb, width=th, fill=color, capstyle="round")
            mark = x0 + th / 2 + (x1 - x0 - th) * nxt["pace_mark"]
            c.create_line(mark, yb - th, mark, yb + th, width=max(1, round(1.5 * s)), fill=COLORS[TEXT])
            y += th + round(10 * s)
            self._text(pad, y, "К %d:00 · %s" % (nxt["minute"], nxt["label"]), small_f, COLORS[MUTED])
            self._text(W - pad, y, "нужно %d · ещё %d" % (nxt["target"], nxt["left"]), small_f, COLORS[TEXT],
                       anchor="ne")
            y += self.line_h(small_f)
        return y

    def _draw_item(self, it, y, pad):
        c, s, W = self.canvas, self.scale, self.width
        name_f, small_f = self.font(10, semi=True), self.font(9)
        self._hair(y - round(6 * s), pad)
        rh = self.line_h(name_f)
        color = COLORS[it["color"]]
        cx, cy, r = pad + round(5 * s), y + rh / 2, round(4 * s)
        if it["state"] == "done":  # галочка
            c.create_line(cx - r, cy, cx - r / 3, cy + r * 0.8, cx + r * 1.1, cy - r * 0.9, width=max(2, round(2 * s)),
                          fill=color, capstyle="round", joinstyle="round")
        else:
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color if it["state"] == "late" else "",
                          outline=color, width=max(1, round(1.5 * s)))
        x = pad + round(18 * s)
        self._text(x, y, it["name"], name_f, COLORS[TEXT])
        status = {"wait": "через " + it["time"], "late": "опаздывает на " + it["time"],
                  "done": "куплен в " + it["time"]}[it["state"]]
        self._text(W - pad, y, status, name_f, color, anchor="ne")
        y += rh + round(1 * s)
        self._text(x, y, "профи к " + it["pro"], small_f, COLORS[MUTED])
        return y + self.line_h(small_f)

    def _draw_deaths(self, d, y, pad):
        c, s, W = self.canvas, self.scale, self.width
        label_f, num_f = self.font(8, semi=True), self.font(10, semi=True)
        rh = self.line_h(num_f)
        cy = y + rh / 2
        self._hair(y - round(6 * s), pad)
        self._text(pad, cy, "СМЕРТИ", label_f, DIM, anchor="w")
        color = COLORS[d["color"]]
        dot, step = round(9 * s), round(15 * s)
        x = pad + round(66 * s)
        for i in range(min(max(d["limit"], d["count"]), 10)):
            if i < d["count"]:
                c.create_oval(x, cy - dot / 2, x + dot, cy + dot / 2, fill=color, outline=color)
            else:
                c.create_oval(x, cy - dot / 2, x + dot, cy + dot / 2, outline="#465060", width=max(1, round(1.5 * s)))
            x += step
        self._text(W - pad, cy, "%d / %d" % (d["count"], d["limit"]), num_f, color, anchor="e")
        return y + rh

    def _draw_toast(self, text, y, pad):
        c, s, W = self.canvas, self.scale, self.width
        font = self.font(10)
        px, py, bar = round(12 * s), round(8 * s), max(3, round(4 * s))
        tid = self._text(pad + bar + px, y + py, text, font, "#ffe3a3", width=W - 2 * pad - bar - 2 * px)
        x0, y0, x1, y1 = c.bbox(tid)
        box = (pad, y, W - pad, y1 + py)
        rect = c.create_polygon(rounded_points(*box, round(8 * s)), smooth=True, fill="#2a2210", outline="#5b4a1d")
        edge = c.create_rectangle(pad + 1, y + round(6 * s), pad + 1 + bar, box[3] - round(6 * s), fill=GOLD,
                                  outline=GOLD)
        c.tag_lower(edge, tid)
        c.tag_lower(rect, edge)
        return box[3]

    def _draw_note(self, n, y, pad):
        s, W = self.scale, self.width
        self._hair(y - round(6 * s), pad)
        label_f, text_f = self.font(8, semi=True), self.font(9)
        self._text(pad, y, n["label"].upper(), label_f, GOLD if n["kind"] == "goal" else DIM)
        y += self.line_h(label_f) + round(2 * s)
        tid = self._text(pad, y, n["text"], text_f, COLORS[TEXT] if n["kind"] == "goal" else COLORS[MUTED],
                         width=W - 2 * pad)
        return self.canvas.bbox(tid)[3]

    def _draw_end(self, end, y, pad):
        c, s, W = self.canvas, self.scale, self.width
        title_f, chip_f = self.font(13, semi=True), self.font(9, semi=True)
        self._text(pad, y, "Игра окончена", title_f, COLORS[TEXT])
        y += self.line_h(title_f) + round(8 * s)
        if not end["results"]:
            self._text(pad, y, "Контрольных точек не было", self.font(9), COLORS[MUTED])
            return y + self.line_h(self.font(9))
        self._text(pad, y, "КРИПЫ НА КОНТРОЛЬНЫХ МИНУТАХ", self.font(8, semi=True), DIM)
        y += self.line_h(self.font(8, semi=True)) + round(6 * s)
        x, ch, gap = pad, self.line_h(chip_f) + round(8 * s), round(6 * s)
        for r in end["results"]:
            txt = "%d′  %d/%d" % (r["minute"], r["last_hits"], r["target"])
            cw = self.text_w(chip_f, txt) + round(16 * s)
            if x + cw > W - pad:
                x, y = pad, y + ch + gap
            color = COLORS[r["color"]]
            c.create_polygon(rounded_points(x, y, x + cw, y + ch, ch / 2), smooth=True, fill=mix(color, BG, 0.82),
                             outline=mix(color, BG, 0.55))
            self._text(x + cw / 2, y + ch / 2, txt, chip_f, color, anchor="center")
            x += cw + gap
        return y + ch

    # --- показ, анимация, цикл ---
    def show(self, visible, animate=True):
        if visible == self.want and (animate or self.cur_alpha == (self.alpha if visible else 0.0)):
            return
        self.want = visible
        if visible:
            self.root.attributes("-alpha", self.cur_alpha)
            self.root.deiconify()
            make_click_through(self.root)
        if not animate:
            self.cur_alpha = self.alpha if visible else 0.0
            self.root.attributes("-alpha", self.cur_alpha)
            if not visible:
                self.root.withdraw()
            return
        self._fade()

    def _fade(self):
        if self._fade_job:
            self.root.after_cancel(self._fade_job)
            self._fade_job = None
        step = self.alpha * FADE_STEP_MS / FADE_MS
        target = self.alpha if self.want else 0.0
        if abs(self.cur_alpha - target) <= step:
            self.cur_alpha = target
        else:
            self.cur_alpha += step if target > self.cur_alpha else -step
        self.root.attributes("-alpha", self.cur_alpha)
        if self.cur_alpha != target:
            self._fade_job = self.root.after(FADE_STEP_MS, self._fade)
        elif not self.want:
            self.root.withdraw()

    @property
    def hidden(self):
        return not self.want and self.cur_alpha == 0.0

    def update(self, f, animate=True):
        """Один такт: кадр изменился — перерисовать, затем показать или спрятать окно."""
        if f["visible"] and f != self.last:
            self.last = f
            self.draw(f)
        self.show(f["visible"], animate)

    def render(self):
        f = self.model.frame()
        self.update(f)
        self.tick += 1
        if self.want and self.tick % 20 == 0:  # раз в ~2 с поднимаем окно: borderless-игра иногда перекрывает его
            self.root.attributes("-topmost", True)
            self.root.lift()
        if self.autoreload and time.monotonic() >= self.next_watch:
            self.next_watch = time.monotonic() + RELOAD_CHECK_SEC
            if should_restart(self.watch_base, watched_mtimes(), self.hidden) and code_compiles():
                self.restart()
        self.root.after(RENDER_MS, self.render)

    def restart(self):
        """Код обновился, игры нет: закрываем HTTP-сервер (порт 3010 свободен) и запускаем процесс заново."""
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        os.execv(sys.executable, restart_argv())

    def run(self):
        self.root.after(RENDER_MS, self.render)
        self.root.mainloop()


# ---------- запуск ----------

def demo_states(step_sec=60):
    for i in range(0, 33 * 60 // step_sec):
        minute = i * step_sec / 60
        items = {"slot0": {"name": "item_radiance"}} if minute >= 21 else {}
        yield {
            "map": {"clock_time": int(minute * 60), "matchid": "demo",
                    "game_state": PRE_GAME if minute == 0 else IN_GAME},
            "hero": {"name": "npc_dota_hero_spectre", "alive": i % 9 != 8},
            "player": {"last_hits": round(minute * 4.6), "gold": int(minute * 300), "deaths": i // 9},
            "items": items,
        }
    yield {"map": {"clock_time": 33 * 60, "matchid": "demo", "game_state": POST_GAME},
           "hero": {"name": "npc_dota_hero_spectre"}, "player": {"last_hits": 160}, "items": {}}


def main():
    ap = argparse.ArgumentParser(description="Оверлей Dota 2 по GSI (без чтения памяти игры)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--test", action="store_true", help="кадры симуляции в консоль, без окна и сервера")
    g.add_argument("--demo", action="store_true", help="окно на симуляции, без сервера")
    ap.add_argument("--x", type=int, default=None, help="отступ окна слева, пиксели")
    ap.add_argument("--y", type=int, default=None, help="отступ окна сверху, пиксели (по умолчанию 30 %% высоты экрана)")
    ap.add_argument("--font", type=int, default=None, help="масштаб оверлея: 12 — обычный, больше — крупнее")
    args = ap.parse_args()
    cfg = (load_json(os.path.join(ROOT, "config.json")).get("overlay") or {})
    x = args.x if args.x is not None else cfg.get("x", 24)
    y = args.y if args.y is not None else cfg.get("y")
    font = args.font or cfg.get("font", 12)

    if args.test:
        model = OverlayModel()
        for st in demo_states(step_sec=120):
            model.handle(st)
            print(json.dumps([t for t, _ in model.frame()["lines"]], ensure_ascii=False))
        return

    model = OverlayModel()
    win = OverlayWindow(model, x=x, y=y, font_size=font, autoreload=not args.demo)
    if args.demo:
        def feed():
            for st in demo_states():
                model.handle(st)
                time.sleep(1)
            time.sleep(5)
            win.root.after(0, win.root.destroy)
        threading.Thread(target=feed, daemon=True).start()
    else:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), GSIHandler)
        server.coach = model  # GSIHandler зовёт server.coach.handle(state)
        threading.Thread(target=server.serve_forever, name="gsi", daemon=True).start()
        win.server = server
    win.run()


if __name__ == "__main__":
    main()
