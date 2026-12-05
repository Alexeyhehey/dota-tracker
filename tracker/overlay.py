"""Текстовый оверлей поверх Dota 2 в стиле Dota Plus: крипы против профи, тайминг ключевого предмета, советы.

Безопасность (VAC): оверлей — отдельное окно Windows поверх игры. Он НЕ читает память Dota, НЕ встраивается в её
процесс, НЕ меняет файлы игры и НЕ нажимает клавиши. Данные приходят только из официального Game State
Integration (Valve сама шлёт JSON на 127.0.0.1) и из файлов трекера. Окно прозрачно для мыши и не забирает фокус.
Чтобы окно было видно поверх игры, Dota должна идти в режиме «Окно без рамки» (borderless).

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

GOOD, BAD, WARN, TEXT, MUTED = "good", "bad", "warn", "text", "muted"
COLORS = {GOOD: "#7bd88f", BAD: "#ff6b6b", WARN: "#ffcc66", TEXT: "#e6e6e6", MUTED: "#8a93a0"}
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
        """Кадр для окна: {"visible": bool, "lines": [(текст, цвет)]}."""
        with self.lock:
            now = self.clock()
            st = self.state
            if st is None or now - self.seen_at > STALE_SEC:
                return {"visible": False, "lines": []}
            map_data = st.get("map") or {}
            game_state = map_data.get("game_state")
            if game_state == POST_GAME:
                if now - (self.post_game_at or now) > POST_GAME_SEC:
                    return {"visible": False, "lines": []}
            elif game_state not in SHOW_STATES:
                return {"visible": False, "lines": []}

            hero_raw = (st.get("hero") or {}).get("name", "").removeprefix("npc_dota_hero_")
            hero_id = HERO_IDS.get(hero_raw)
            player = st.get("player") or {}
            lh = int(player.get("last_hits") or 0)
            deaths = int(player.get("deaths") or 0)
            alive = (st.get("hero") or {}).get("alive", True) is not False
            minute = float(map_data.get("clock_time") or 0) / 60
            lines = []
            title = HERO_RU.get(hero_id) or hero_raw.replace("_", " ").title() or "Dota"
            lines.append(("%s · %s" % (title, mmss(minute) if minute > 0 else "до горна"), MUTED))

            if game_state == POST_GAME:
                res = self.coach.checkpoint_results
                done = " · ".join("%d′ %d/%d" % (m, res[m]["last_hits"], res[m]["target"])
                                  for m in CHECKPOINTS if m in res)
                lines.append(("Игра окончена. Крипы: %s" % (done or "контрольных точек не было"), TEXT))
                return {"visible": True, "lines": lines}

            hero_bench = (self.bench.get("heroes") or {}).get(str(hero_id)) or {}
            lh_bench = hero_bench.get("lh") or {}
            levels = self.coach.levels.get(hero_id) or {}
            if hero_id and lh_bench and minute > 0:
                level = goal_level(levels, minute)
                pace = pro_lh_at(lh_bench, minute, level)
                diff = lh - round(pace)
                lines.append(("Крипы %d · темп цели %d (%+d)" % (lh, round(pace), diff),
                              GOOD if diff >= 0 else WARN if diff >= -8 else BAD))
                nxt = next((m for m in CHECKPOINTS if m > minute), None)
                if nxt:
                    target = round(pro_lh_at(lh_bench, nxt, goal_level(levels, nxt)))
                    lines.append(("К %d:00 нужно %d (ещё %d) — %s" % (
                        nxt, target, max(0, target - lh), GOAL_LEVELS[goal_level(levels, nxt)]), MUTED))
            elif minute > 0:
                lines.append(("Крипы %d · %.1f в минуту" % (lh, lh / minute), TEXT))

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
                    lines.append(("%s ✓ %s (профи %s)" % (name, mmss(self.core_done_at), mmss(timing)),
                                  GOOD if late <= 1 else WARN))
                elif minute > 0:
                    left = timing - minute
                    if left >= 0:
                        lines.append(("%s: профи к %s, осталось %s" % (name, mmss(timing), mmss(left)), TEXT))
                    else:
                        lines.append(("%s опаздывает на %s" % (name, mmss(-left)), BAD))

            if deaths:
                limit = (self.config.get("goals") or {}).get("deaths_max", 4)
                lines.append(("Смертей %d из лимита %d" % (deaths, limit),
                              GOOD if deaths < limit else WARN if deaths == limit else BAD))

            self.toasts = [(t, x) for t, x in self.toasts if now - t <= TOAST_SEC]
            if self.toasts:
                lines.append(("» " + self.toasts[-1][1], WARN))

            goal = self.last_goals.get(hero_id)
            if goal and minute < 3:
                lines.append(("Цель с прошлой катки: " + goal, TEXT))
            else:
                tips = tips_for(hero_id, minute, core_missing, alive)
                if tips:
                    lines.append(("Совет: " + tips[int(now // TIP_SEC) % len(tips)], MUTED))
            return {"visible": True, "lines": lines}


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


class OverlayWindow:
    def __init__(self, model, x=24, y=None, font_size=12, alpha=0.86):
        import tkinter as tk
        self.tk = tk
        self.model = model
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", alpha)
        self.root.configure(bg="#11151b")
        self.font = ("Segoe UI", font_size)
        self.frame = tk.Frame(self.root, bg="#11151b", padx=12, pady=8,
                              highlightthickness=1, highlightbackground="#2a313b")
        self.frame.pack()
        self.labels = []
        self.x = x
        self.y = y if y is not None else int(self.root.winfo_screenheight() * 0.30)
        self.root.geometry("+%d+%d" % (self.x, self.y))
        self.visible = False
        self.root.update_idletasks()
        make_click_through(self.root)
        self.tick = 0

    def render(self):
        f = self.model.frame()
        if f["visible"] != self.visible:
            self.visible = f["visible"]
            if self.visible:
                self.root.deiconify()
                make_click_through(self.root)
            else:
                self.root.withdraw()
        if self.visible:
            while len(self.labels) < len(f["lines"]):
                lab = self.tk.Label(self.frame, bg="#11151b", font=self.font, anchor="w", justify="left",
                                    wraplength=380)
                lab.pack(fill="x")
                self.labels.append(lab)
            for i, lab in enumerate(self.labels):
                if i < len(f["lines"]):
                    text, color = f["lines"][i]
                    lab.configure(text=text, fg=COLORS.get(color, COLORS[TEXT]),
                                  font=(self.font[0], self.font[1] + (0 if i else -1)))
                    if not lab.winfo_ismapped():
                        lab.pack(fill="x")
                elif lab.winfo_ismapped():
                    lab.pack_forget()
            self.tick += 1
            if self.tick % 8 == 0:  # раз в 2 с поднимаем окно: игра в borderless иногда перекрывает его
                self.root.attributes("-topmost", True)
                self.root.lift()
        self.root.after(250, self.render)

    def run(self):
        self.root.after(250, self.render)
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
    ap.add_argument("--font", type=int, default=None, help="размер шрифта")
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
    win = OverlayWindow(model, x=x, y=y, font_size=font)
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
    win.run()


if __name__ == "__main__":
    main()
