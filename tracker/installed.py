"""Портативный клиент: профиль, привязка Steam и установка подписанных стабильных версий."""
import json
import os
import queue
import threading
import time
import urllib.parse
import webbrowser
from hashlib import sha256
from pathlib import Path

if __package__:
    from . import account, client_me, gsi_setup, i18n, launcher, problem_report, settings, updater
    from .version import VERSION
else:
    import account
    import client_me
    import gsi_setup
    import i18n
    import launcher
    import problem_report
    import settings
    import updater
    from version import VERSION

HEALTHY_AFTER = 60
CHECK_EVERY = 6 * 3600
FIRST_CHECK = 30

# Окно клиента: те же цвета, что у сайта и оверлея. Золото — только у главной кнопки следующего шага.
BG, CARD, RAISED, LINE = "#0e1217", "#141920", "#1b212a", "#28303b"
TEXT, MUTED, DIM = "#e8ecf1", "#8f9bab", "#66717f"
GOLD, ON_GOLD, GOOD = "#e6b450", "#14110a", "#57c98c"
BAD = "#ff6b6b"   # красная строка чек-листа: её надо исправить
FILES_EVERY = 30  # раз в столько секунд вне матча перечитываем параметры запуска, режим окна и старые cfg
STEAM_PROPERTIES = "steam://gameproperties/570"
WIDTH = 480
WAITING = i18n.RU["win.waiting"]       # русский текст-образец; на экране — i18n.t("win.waiting")
CONNECTED = (i18n.RU["gsi.connected"], i18n.EN["gsi.connected"])   # так начинается строка состояния, когда пакеты GSI идут
STEPS = {"font": (8, 40, 1), "alpha": (20, 100, 5)}  # настройка: (от, до, шаг); alpha — в процентах
RESTART_NOTE = i18n.RU["win.restart_note"]


def read_config(root):
    cfg = json.loads((root / "client.json").read_text(encoding="utf-8"))
    server = account.check_base(cfg["server"])
    manifest = urllib.parse.urlsplit(cfg["manifest"])
    if (not manifest.hostname or manifest.username is not None or manifest.fragment or manifest.query
            or not manifest.path.endswith(".json")
            or not (manifest.scheme == "https" or (manifest.scheme == "http" and manifest.hostname == "127.0.0.1"))):
        raise ValueError("Нужен HTTPS-адрес манифеста стабильных обновлений")  # i18n-ok: ошибка настройки
    keys = {name: bytes.fromhex(key) for name, key in cfg["release_keys"].items()}
    if not keys or any(not name or len(key) != 32 for name, key in keys.items()):
        raise ValueError("Нужен публичный ключ Ed25519")  # i18n-ok: ошибка настройки
    return server, cfg["manifest"], keys


class Installed:
    def __init__(self, root, clock=time.monotonic, check=updater.check_once):
        self.root = Path(root)
        self.server, self.manifest, self.keys = read_config(self.root)
        self.profile = self.root / "profile"
        self.profile.mkdir(exist_ok=True)
        self.token_path = str(self.profile / ("steam-" + sha256(self.server.encode()).hexdigest()[:16] + ".bin"))
        self.settings = settings.load(str(self.profile / "settings.json"))
        if not (self.profile / "settings.json").exists():
            self.settings["gsi_port"] = 3011
            settings.save(str(self.profile / "settings.json"), self.settings)
        token_path = self.profile / "gsi.token"
        if not token_path.exists():
            token_path.write_text(gsi_setup.new_token(), encoding="ascii")
        self.gsi_token = token_path.read_text(encoding="ascii").strip()
        self.clock, self.check = clock, check
        self.started = clock()
        self.next_check = self.started + FIRST_CHECK
        self.healthy = False
        self.checking = False
        self.pending = None
        self.exit_code = 0
        self.messages = queue.SimpleQueue()
        self.stats = None   # stats.Stats, если оверлей её завёл: итог обновлений и их ошибки
        # client/me: пул, сборка и цель на игру; кэш в профиле — оверлей работает с ним и без сети
        self.me = client_me.ClientMe(self.server, self.token_path, str(self.profile / "client_me.json"))

    def check_updates(self, manual=False):
        if self.checking or self.pending:
            return
        state = launcher.load_state(self.root)
        if state.get("current") != VERSION:
            if manual:
                self.messages.put(("update", i18n.t("win.update.wait")))
            return
        self.checking = True
        self.next_check = self.clock() + CHECK_EVERY

        def work():
            try:
                version = self.check(self.root, self.manifest, channel="stable", keys=self.keys, current=VERSION)
                self.messages.put(("download", (version, manual)))
            except (OSError, ValueError) as exc:
                if self.stats is not None:
                    self.stats.error("update", exc)
                self.messages.put(("download", (None, manual)))

        threading.Thread(target=work, daemon=True, name="stable-update").start()

    def report_updates(self, before):
        """Один раз после старта: успех или откат обновления — в статистику (если она включена)."""
        if self.stats is None:
            return
        path = self.profile / "updates_reported.json"
        try:
            seen = json.loads(path.read_text(encoding="utf-8"))
            seen = seen if isinstance(seen, list) else []
        except (OSError, ValueError):
            seen = []
        events, seen = update_events(before, seen)
        for old, new, ok in events:
            self.stats.update(old, new, ok)
        try:
            path.write_text(json.dumps(seen), encoding="utf-8")
        except OSError:
            pass

    def tick(self, idle):
        now = self.clock()
        if not self.healthy and now - self.started >= HEALTHY_AFTER:
            before = launcher.load_state(self.root)
            launcher.accept_healthy(self.root, VERSION)
            self.healthy = True
            self.report_updates(before)
        if now >= self.next_check and not self.pending and not self.checking:
            self.check_updates()
        if self.pending and self.healthy and idle:
            self.exit_code = launcher.RESTART


def overlay_tip_text(tip):
    """Совет про оверлей внутри кадра: {"steam": "F1"} — точный про монитор Steam, True — общий, пусто — нет."""
    if isinstance(tip, dict) and "steam" in tip:
        return i18n.t("win.tip.steam_perf", hotkey=tip["steam"] or "F1")
    return i18n.t("win.tip.overlay") if tip else ""


def steam_perf_tip(account, saw_overlay, perf_monitor=None):
    """Какой совет показать. Монитор Steam широкий и сверху — советуем сразу, ещё до драфта; перекрытие замечено —
    точный совет, если монитор Steam сверху, иначе общий; иначе None."""
    perf = (perf_monitor or gsi_setup.steam_perf_monitor)(account)
    top = bool(perf) and perf["corner"] in gsi_setup.STEAM_PERF_TOP
    if gsi_setup.steam_perf_over_heroes(perf) or (saw_overlay and top):
        return {"steam": perf["hotkey"]}
    return True if saw_overlay else None


def update_events(before, seen):
    """Итоги обновлений для статистики: [(старая, новая, успех)] и обновлённый список уже отправленных провалов.
    Успех — эта версия была кандидатом и прожила минуту; провал — версия попала в bad (лаунчер откатил)."""
    events = []
    if before.get("pending") == VERSION and before.get("current") not in (None, VERSION):
        events.append((before["current"], VERSION, True))
    bad = [v for v in before.get("bad") or [] if isinstance(v, str)]
    for version in bad:
        if version not in seen and version != VERSION:
            events.append((VERSION, version, False))
    return events, sorted(set(seen) | set(bad))


def dota_configured(port, token, dirs=None):
    """True — в каждой папке Dota лежит наш файл связи с этим портом и ключом; False — нет или он другой;
    None — Dota в библиотеках Steam не найдена."""
    try:
        dirs = gsi_setup.dota_dirs(gsi_setup.steam_roots()) if dirs is None else dirs
        if not dirs:
            return None
        want = gsi_setup.cfg_text(port, token)
        for d in dirs:
            with open(gsi_setup.cfg_path(d), encoding="utf-8") as f:
                if f.read() != want:
                    return False
        return True
    except (OSError, ValueError):
        return False


def read_dota_files(account=None, roots=None, dirs=None):
    """Чтение для чек-листа (в фоне): параметры запуска, режим окна, старые файлы связи. Только чтение."""
    roots = gsi_setup.steam_roots() if roots is None else roots
    try:
        dirs = gsi_setup.dota_dirs(roots) if dirs is None else dirs
    except (OSError, ValueError):
        dirs = []
    options = gsi_setup.launch_options(account, roots)
    return {"flag": None if options is None else gsi_setup.has_gsi_flag(options),
            "mode": gsi_setup.video_mode(account, roots), "legacy": gsi_setup.legacy_cfgs(dirs)}


def dota_checks(dota_ok, gsi_seen, files):
    """Чек-лист «Dota настроена»: [{key, state ok|bad|wait, text, button}]. Красная строка (bad) — что сделать."""
    def row(key, state, text, button=None):
        return {"key": key, "state": state, "text": text, "button": button}

    flag, mode = files.get("flag"), files.get("mode")
    rows = [
        row("cfg", "ok" if dota_ok else "bad", i18n.t("win.chk.cfg.ok" if dota_ok else "win.chk.cfg.bad")),
        row("flag", "ok" if flag else "bad" if flag is False else "wait",
            i18n.t("win.chk.flag.ok" if flag else "win.chk.flag.bad" if flag is False else "win.chk.flag.unknown"),
            None if flag else {"key": "steamprops", "text": i18n.t("win.chk.flag.btn"), "enabled": True,
                               "primary": False}),
        row("gsi", "ok" if gsi_seen else "wait", i18n.t("win.chk.gsi.ok" if gsi_seen else "win.chk.gsi.wait")),
        row("window", {"borderless": "ok", None: "wait"}.get(mode, "bad"),
            i18n.t({"borderless": "win.chk.window.ok", "fullscreen": "win.chk.window.full",
                    "windowed": "win.chk.window.framed"}.get(mode, "win.chk.window.unknown"))),
    ]
    for path in files.get("legacy") or []:
        rows.append(row("legacy", "bad", i18n.t("win.chk.legacy", name=os.path.basename(path)),
                        {"key": "legacy", "text": i18n.t("win.chk.legacy.btn"), "enabled": True, "primary": False}))
        break  # одна строка на все найденные: кнопка убирает их разом
    return rows


def explain(exc):
    """Что игрок читает вместо текста исключения: по типу и признакам, на языке клиента. Текст самой ошибки
    (он русский или от системы) остаётся в журнале, а не в окне."""
    if isinstance(exc, FileExistsError):
        return i18n.t("err.foreign", path=getattr(exc, "path", "") or str(getattr(exc, "filename", "") or ""))
    text = str(exc)
    if isinstance(exc, ValueError) and text.startswith("KeyValues"):  # i18n-ok: признак текста ошибки
        return i18n.t("err.keyvalues")
    if isinstance(exc, ValueError) and text.startswith("токен"):  # i18n-ok: признак текста ошибки
        return i18n.t("err.token")
    if isinstance(exc, OSError) and text.startswith("нет свободного порта"):  # i18n-ok: признак текста ошибки
        return i18n.t("err.port")
    return i18n.t("err.default")


def stepped(key, value, direction):
    """Соседнее значение настройки на шаг вверх (+1) или вниз (−1), в границах STEPS."""
    low, high, step = STEPS[key]
    if key == "alpha":
        return min(high, max(low, round(value * 100) + direction * step)) / 100
    return min(high, max(low, value + direction * step))


def panel_view(st):
    """Что показывает окно — чистая функция состояния. st: profile, busy, dota_ok, gsi, notes, form, restart
    (настройки изменены после запуска), idle, checking, pending, version; matchend — строка про отправку конца матча
    (необязательна)."""
    profile, notes, form = st["profile"], st["notes"], st["form"]
    name = (profile.get("name") or profile["account_id"]) if profile else None
    connected = st["gsi"].startswith(CONNECTED)
    checks = (dota_checks(st["dota_ok"], st["gsi"] not in (i18n.t("gsi.first"), i18n.t("win.waiting")), st["files"])
              if st.get("files") is not None and st["dota_ok"] is not None else [])
    # красная строка про файл связи, флаг запуска или полноэкранный режим — Dota ещё не настроена (старый cfg — нет)
    blocking = [c for c in checks if c["state"] == "bad" and c["key"] in ("cfg", "flag", "window")]
    dota_done = connected or (st["dota_ok"] is True and not blocking)
    note = client_me.notice(st.get("me")) if profile else None
    account_rows = [] if not note else [
        {"key": "consent", "state": "bad", "text": client_me.notice_text(note),
         "button": {"key": "consent", "text": i18n.t("acc.consent.btn"), "enabled": True, "primary": False}}
        if note["kind"] == "consent" else
        {"key": "queue", "state": "wait", "text": client_me.notice_text(note), "button": None}]
    steps = [
        {"key": "steam", "title": "Steam", "done": bool(profile), "checks": account_rows,
         "text": notes.get("steam") or (
             i18n.t("win.steam.linked", name=name) + ("\n" + st["matchend"] if st.get("matchend") else "") if profile
             else i18n.t("win.steam.login")),
         "buttons": ([{"key": "dashboard", "text": i18n.t("win.steam.matches"), "enabled": True},
                      {"key": "unlink", "text": i18n.t("win.steam.unlink"), "enabled": not st["busy"]}] if profile
                     else [{"key": "link", "text": i18n.t("win.steam.signin"), "enabled": not st["busy"]}])},
        {"key": "dota", "title": "Dota 2", "done": dota_done,
         "text": notes.get("dota") or (
             i18n.t("win.dota.ok") if dota_done
             else i18n.t("win.dota.no_steam") if st["dota_ok"] is None and st.get("steam") is False
             else i18n.t("win.dota.none") if st["dota_ok"] is None
             else i18n.t("win.dota.fix") if st["dota_ok"] and blocking
             else i18n.t("win.dota.todo")),
         "buttons": [{"key": "setup", "text": i18n.t("win.dota.again" if dota_done else "win.dota.setup"),
                      "enabled": True}],
         "checks": [] if all(c["state"] == "ok" for c in checks) else checks},  # всё зелёное — короткий вид
        {"key": "game", "title": i18n.t("win.game"), "done": connected, "text": st["gsi"], "buttons": []},
    ]
    todo = [step for step in steps[:2] if not step["done"]]
    lead = next((c["button"] for c in blocking if c["button"]), None)  # золото — у действия первой красной строки
    for step in steps:
        for n, button in enumerate(step["buttons"]):
            button["primary"] = bool(todo) and step is todo[0] and n == 0 and not (step["key"] == "dota" and lead)
    for check in checks:
        if check["button"]:
            check["button"]["primary"] = bool(todo) and todo[0]["key"] == "dota" and check["button"] is lead
    for row in account_rows:
        if row["button"]:
            row["button"]["primary"] = not todo  # условия — следующий шаг, когда подключение готово
    if todo:
        summary = i18n.t("win.todo", list=", ".join(step["title"] for step in todo))
    elif connected:
        summary = i18n.t("win.connected")
    else:
        summary = i18n.t("win.ready")
    low_f, high_f, _ = STEPS["font"]
    low_a, high_a, _ = STEPS["alpha"]
    alpha = round(form["alpha"] * 100)
    rows = [
        {"kind": "toggle", "key": "capture", "title": i18n.t("win.row.capture"), "on": form["capture"],
         "text": i18n.t("win.row.capture.text")},
        {"kind": "toggle", "key": "winprob", "title": i18n.t("win.row.winprob"), "on": form["winprob"],
         "text": i18n.t("win.row.winprob.text")},
        {"kind": "toggle", "key": "usage", "title": i18n.t("win.row.usage"), "on": form.get("usage", True),
         "text": i18n.t("win.row.usage.text")},
        {"kind": "stepper", "key": "font", "title": i18n.t("win.row.font"), "value": str(form["font"]),
         "down": form["font"] > low_f, "up": form["font"] < high_f},
        {"kind": "stepper", "key": "alpha", "title": i18n.t("win.row.alpha"), "value": i18n.t("win.pct", n=alpha),
         "down": alpha > low_a, "up": alpha < high_a},
        {"kind": "lang", "key": "lang", "title": i18n.t("win.row.lang"), "value": st.get("lang") or i18n.lang()},
    ]
    restart = None
    if st["restart"]:
        ready = st["idle"] and not st["busy"] and not st["checking"]
        restart = {"key": "restart", "text": i18n.t("win.restart" if ready else "win.restart.later"), "enabled": ready,
                   "primary": False}
    report = {"attach": bool(st.get("report_log")), "note": notes.get("report") or "",
              "toggle": {"key": "report_log", "title": i18n.t("win.report.attach")},
              "button": {"key": "report", "text": i18n.t("win.report"), "enabled": True, "primary": False}}
    return {"summary": summary, "ready": not todo, "steps": steps, "rows": rows, "report": report,
            "overlay_note": notes.get("overlay") or (i18n.t("win.restart_note") if st["restart"] else "")
            or overlay_tip_text(st.get("overlay_tip")),
            "restart": restart,
            "version": i18n.t("win.version", v=st["version"], note=notes.get("update") or i18n.t("win.channel")),
            "check": {"key": "check", "text": i18n.t("win.check"), "primary": False,
                      "enabled": not st["checking"] and not st["pending"]}}


def rounded_points(x0, y0, x1, y1, r):
    """Точки скруглённого прямоугольника для create_polygon(smooth=True): углы — дуги, стороны — прямые."""
    return [x0 + r, y0, x0 + r, y0, x1 - r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y0 + r, x1, y1 - r, x1, y1 - r,
            x1, y1, x1 - r, y1, x1 - r, y1, x0 + r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y1 - r, x0, y0 + r,
            x0, y0 + r, x0, y0]


def dark_title(window):
    """Тёмная рамка окна в Windows 10/11; не вышло — остаётся обычная."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1)
        if hwnd and ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)) == 0:
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0037)  # рамку перерисовать: без сдвига, размера и активации
    except Exception:  # noqa: BLE001 — не Windows или старая сборка
        pass


def steam_found(roots=None):
    """Steam стоит на этом ПК. Путь в реестре остаётся и после удаления Steam, поэтому «есть» — только если его
    папка на месте. Ошибка чтения — считаем, что есть (не пугать игрока «Steam не найден» зря)."""
    try:
        roots = gsi_setup.steam_roots() if roots is None else roots
        return any(os.path.isdir(root) for root in roots)
    except (OSError, ValueError):
        return True


def dota_missing_note(roots):
    """Что сказать игроку, когда Dota не нашлась: без Steam — поставить Steam; Steam есть — где искать Dota."""
    return i18n.t("win.note.no_dota" if steam_found(roots) else "win.note.no_steam")


def work_area(hwnd=0):
    """Рабочая область экрана окна (без панели задач): (left, top, right, bottom) в пикселях или None."""
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]
        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        monitor = user32.MonitorFromWindow(hwnd, 2) if hwnd else None  # MONITOR_DEFAULTTONEAREST
        if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            r = info.rcWork
        else:
            r = wintypes.RECT()
            if not user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):  # SPI_GETWORKAREA
                return None
        return (r.left, r.top, r.right, r.bottom) if r.bottom > r.top else None
    except Exception:  # noqa: BLE001 — не Windows
        return None


def fit_window(content_h, frame_h, top, area):
    """Окно в рабочей области: (высота холста, нужна ли прокрутка, новый верх окна или None — не двигать).

    content_h — высота содержимого, frame_h — рамка с заголовком (снаружи холста), top — верх окна сейчас,
    area — (left, top, right, bottom) рабочей области или None (не знаем — как раньше)."""
    if not area:
        return content_h, False, None
    room = area[3] - area[1] - frame_h
    height = max(1, min(content_h, room))
    outer = height + frame_h
    new_top = None
    if top + outer > area[3] or top < area[1]:
        new_top = max(area[1], area[3] - outer)
    return height, height < content_h, new_top


class Panel:
    """Окно клиента на одном Canvas: три шага подключения, настройки панели, версия. Состояние -> panel_view ->
    draw; нажатия ловит один обработчик по списку областей self.hits. Настройки сохраняются сразу."""

    def __init__(self, root, client, idle, *, gsi_status=None, matchend=None, overlay_seen=None):
        import tkinter as tk
        from tkinter import font as tkfont

        self.tkfont = tkfont
        self.root, self.client, self.idle = root, client, idle
        self.gsi_status = gsi_status
        self.matchend = matchend   # отправитель конца матча (matchend.Reporter) или None
        self.overlay_seen = overlay_seen  # () -> True, если счётчик FPS и т. п. закрывает полосу героев в кадре игры
        self.overlay_tip = False   # совет «перенесите счётчик FPS» — один раз за запуск, дальше висит до перезапуска
        self.profile = None
        self.busy = False
        self.close_requested = False
        self.notes = {"steam": i18n.t("win.note.steam")}
        self.gsi_text = i18n.t("win.waiting")
        self.steam = steam_found()  # без Steam шаг Dota сразу говорит «поставь Steam», а не «Dota не найдена»
        self.dota_ok = dota_configured(client.settings["gsi_port"], client.gsi_token)
        self.files = None          # чек-лист: параметры запуска, режим окна, старые cfg (читается в фоне)
        self.files_at = None
        self.reading_files = False
        self.report_log = False    # галка «приложить журнал»: только для этого нажатия, не настройка
        self.form = {key: client.settings[key] for key in ("capture", "winprob", "usage", "font", "alpha")}
        self.at_start = dict(self.form)
        self.window = tk.Toplevel(root)
        self.window.title("DotaImprove")
        self.window.resizable(False, False)
        self.window.configure(bg=BG)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        # развернули с панели задач или лаунчер показал окно — подогнать высоту и место заново
        self.window.bind("<Map>", lambda e: e.widget is self.window and self.window.after(50, self.refit))
        self.k = float(root.tk.call("tk", "scaling")) / (96 / 72)  # масштаб отступов вслед за шрифтами
        self.width = round(WIDTH * self.k)
        self.canvas = tk.Canvas(self.window, width=self.width, height=10, bg=BG, bd=0, highlightthickness=0,
                                yscrollincrement=round(24 * self.k))
        # прокрутка — только если окно выше рабочей области экрана (1024×768): иначе её не видно
        self.scrollbar = tk.Scrollbar(self.window, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrolling = False
        self.canvas.pack(side="left")
        cx, cy = self.canvas.canvasx, self.canvas.canvasy
        self.canvas.bind("<Button-1>", lambda e: self.click(cx(e.x), cy(e.y)))
        self.canvas.bind("<Motion>", lambda e: self.canvas.configure(
            cursor="hand2" if self.hit(cx(e.x), cy(e.y)) else ""))
        self.window.bind("<MouseWheel>", lambda e: self.scrolling and self.canvas.yview_scroll(
            -1 if e.delta > 0 else 1, "units"))
        families = set(tkfont.families(root))
        self.sans = next((n for n in ("Segoe UI", "Inter", "Noto Sans", "DejaVu Sans") if n in families),
                         "TkDefaultFont")
        self.semi = next((n for n in ("Segoe UI Semibold", "Inter SemiBold") if n in families), None)
        self._fonts = {}
        self.hits = []      # [(x0, y0, x1, y1, действие)] — области нажатия последней отрисовки
        self.drawn = None   # panel_view последней отрисовки
        self.run_account("profile")
        self.read_files()
        self.refresh()
        self.window.update_idletasks()
        dark_title(self.window)
        root.after(300, lambda: dark_title(self.window))  # если рамка окна появилась позже первой попытки
        root.after(350, lambda: self.fit(self.content_h))  # окно уже на экране: рамка и место известны точно
        self.show_signal = launcher.ShowSignal()  # второй клик по ярлыку просит показать окно, даже скрытое
        root.after(250, self.tick)

    # --- состояние ---
    def state(self):
        return {"profile": self.profile, "busy": self.busy, "dota_ok": self.dota_ok, "gsi": self.gsi_text,
                "steam": getattr(self, "steam", None),
                "notes": self.notes, "form": self.form,
                "restart": any(self.form[k] != self.at_start[k] for k in self.form if k != "usage"),  # usage — сразу
                "idle": self.idle(), "checking": self.client.checking, "pending": self.client.pending,
                "version": VERSION, "matchend": self.matchend.status() if self.matchend else None,
                "lang": i18n.lang(), "overlay_tip": getattr(self, "overlay_tip", False),
                "files": getattr(self, "files", None), "report_log": getattr(self, "report_log", False),
                "me": getattr(getattr(self.client, "me", None), "data", None)}

    def refresh(self):
        view = panel_view(self.state())
        if view != self.drawn:
            self.draw(view)

    def show(self):
        """Показать окно по просьбе лаунчера: оно могло быть скрыто крестиком во время проверки обновлений —
        игрок передумал закрывать. deiconify делает сам Tk, иначе он считал бы окно скрытым."""
        self.close_requested = False
        self.window.deiconify()
        self.window.lift()
        self.window.focus_force()
        self.window.after(50, self.refit)  # пока окно было свёрнуто, fit его не трогал

    def close(self):
        if self.client.checking:
            self.close_requested = True
            self.window.withdraw()
        else:
            self.root.destroy()

    def run_account(self, action):
        if self.busy:
            return
        self.busy = True
        client = self.client

        def show(code, url):
            client.messages.put(("steam-code", (code, url)))

        def work():
            profile = self.profile
            message = ""
            try:
                me = getattr(client, "me", None)
                if action == "unlink":
                    account.unlink(client.server, client.token_path)
                    if me is not None:
                        me.forget()
                    profile = None
                elif action == "link" and not account.link(client.server, client.token_path, "DotaImprove", show):
                    message = i18n.t("win.note.nologin")
                else:
                    profile = me.request() if me is not None else account.profile(client.server, client.token_path)
            except account.Unlinked:
                profile = None
            except (OSError, ValueError):
                message = i18n.t("win.note.noserver")
            client.messages.put(("steam-result", (profile, message)))

        threading.Thread(target=work, daemon=True, name="steam-link").start()

    # --- действия ---
    def sign_in(self):
        self.notes["steam"] = i18n.t("win.note.code_req")
        self.run_account("link")

    def sign_out(self):
        self.run_account("unlink")

    def read_files(self):
        """Чек-лист: прочитать настройки Steam и Dota в фоне (файлы до сотен КБ), ответ — через messages."""
        if getattr(self, "reading_files", False):
            return
        self.reading_files = True
        self.files_at = time.monotonic()
        account_id = (self.profile or {}).get("account_id")
        messages = self.client.messages

        def work():
            try:
                files = read_dota_files(account_id)
            except Exception:  # noqa: BLE001 — чек-лист не должен ронять окно
                files = {"flag": None, "mode": None, "legacy": []}
            messages.put(("files", files))

        threading.Thread(target=work, daemon=True, name="dota-files").start()

    def open_site(self):
        """Условия беты принимаются на сайте (кабинет игрока)."""
        webbrowser.open(self.client.server + "/")

    def open_steam_properties(self):
        webbrowser.open(STEAM_PROPERTIES)

    def remove_legacy(self):
        """Старый cfg разработки — только по нажатию игрока: переименовать, чтобы Dota его не читала."""
        done = []
        try:
            for path in (self.files or {}).get("legacy") or []:
                done.append(gsi_setup.disable_legacy(path))
            self.notes["dota"] = i18n.t("win.chk.legacy.done", name=", ".join(done)) if done else None
        except (OSError, ValueError) as exc:
            self.notes["dota"] = i18n.t("win.chk.legacy.fail", exc=explain(exc))
        self.read_files()

    def report_problem(self):
        """Форма на GitHub; по галке — файл журнала за 15 минут (и буфер обмена, если журнал короткий)."""
        note = ""
        if self.report_log:
            try:
                path, text, events = problem_report.write_report(
                    str(self.client.profile / "reports"), VERSION,
                    str(self.client.profile / "logs" / "overlay-trace.jsonl"))
                if not events:
                    note = i18n.t("win.report.empty")
                else:
                    note = i18n.t("win.report.saved", name=os.path.basename(path))
                    if len(text) <= problem_report.CLIPBOARD_MAX:
                        try:
                            self.window.clipboard_clear()
                            self.window.clipboard_append(text)
                            note += i18n.t("win.report.copied")
                        except Exception:  # noqa: BLE001 — буфер обмена занят: файла достаточно
                            pass
                    problem_report.show_file(path)
            except OSError:
                note = i18n.t("win.report.fail")
        self.notes["report"] = note or None
        webbrowser.open(problem_report.issue_url(VERSION))

    def open_dashboard(self):
        account_id = self.profile["account_id"]
        webbrowser.open(f"{self.client.server}/u/{account_id}/")

    def setup_dota(self):
        port, token = self.client.settings["gsi_port"], self.client.gsi_token
        try:
            roots = gsi_setup.steam_roots()
            self.steam = steam_found(roots)
            dirs = gsi_setup.dota_dirs(roots)
            if not dirs:
                self.dota_ok, self.notes["dota"] = None, dota_missing_note(roots)
                return
            gsi_setup.install(dirs, port, token)
            self.dota_ok = dota_configured(port, token, dirs)
            self.notes["dota"] = i18n.t("win.note.written")
        except (OSError, ValueError) as exc:
            self.notes["dota"] = i18n.t("win.note.setup_fail", exc=explain(exc))
        self.read_files()

    def set_lang(self, lang):
        """Выбор языка в окне: действует сразу (окно и оверлей — один процесс) и запоминается в settings.json."""
        if lang not in i18n.LANGS:
            return
        i18n.set_lang(lang)
        self.notes = {key: None for key in self.notes if key != "steam"} | {"steam": self.notes.get("steam")}
        try:
            self.client.settings = settings.save(str(self.client.profile / "settings.json"),
                                                 {**self.client.settings, "lang": lang})
        except OSError:
            self.notes["overlay"] = i18n.t("win.note.save_fail")

    def toggle(self, key):
        self.form[key] = not self.form[key]
        self.save_overlay()

    def step(self, key, direction):
        self.form[key] = stepped(key, self.form[key], direction)
        self.save_overlay()

    def save_overlay(self):
        """Все настройки панели пишутся разом; недопустимое значение или сбой записи возвращают форму назад."""
        saved = {key: self.client.settings[key] for key in self.form}
        if any(not settings.SPEC[key][1](value) for key, value in self.form.items()):
            self.form.update(saved)
            self.notes["overlay"] = i18n.t("win.note.range")
            return False
        try:
            self.client.settings = settings.save(str(self.client.profile / "settings.json"),
                                                 {**self.client.settings, **self.form})
        except OSError:
            self.form.update(saved)
            self.notes["overlay"] = i18n.t("win.note.save_fail")
            return False
        self.notes["overlay"] = None
        return True

    def restart(self):
        """Перезапуск ради новых настроек — только вне матча и пока не качается обновление."""
        if self.busy or self.client.checking or not self.idle():
            return
        self.client.exit_code = launcher.RESTART
        self.root.destroy()

    def check_now(self):
        self.notes["update"] = i18n.t("win.note.checking")
        self.client.check_updates(manual=True)

    def act(self, action):
        simple = {"link": self.sign_in, "unlink": self.sign_out, "dashboard": self.open_dashboard,
                  "setup": self.setup_dota, "restart": self.restart, "check": self.check_now,
                  "steamprops": self.open_steam_properties, "legacy": self.remove_legacy,
                  "report": self.report_problem, "consent": self.open_site}
        if action in simple:
            simple[action]()
        elif action == "toggle:report_log":
            self.report_log = not self.report_log
        elif action.startswith("toggle:"):
            self.toggle(action[7:])
        elif action.startswith("lang:"):
            self.set_lang(action[5:])
        elif action[-1:] in "+-" and action[:-1] in STEPS:
            self.step(action[:-1], 1 if action.endswith("+") else -1)
        else:
            return
        if not self.client.exit_code:
            self.refresh()

    def hit(self, x, y):
        return next((action for x0, y0, x1, y1, action in self.hits if x0 <= x <= x1 and y0 <= y <= y1), None)

    def click(self, x, y):
        action = self.hit(x, y)
        if action:
            self.act(action)

    def poll(self):
        while not self.client.messages.empty():
            kind, data = self.client.messages.get_nowait()
            if kind == "steam-code":
                code, url = data
                self.notes["steam"] = i18n.t("win.note.code", code=code)
                webbrowser.open(url + "?" + urllib.parse.urlencode({"code": code}))
            elif kind == "steam-result":
                was_linked, (self.profile, message) = self.profile is not None, data
                if self.profile and self.client.settings.get("lang") == "auto":
                    i18n.set_lang(i18n.resolve("auto", self.profile.get("lang")))  # язык аккаунта с сервера
                if self.profile and not was_linked and self.matchend:
                    self.matchend.flush()  # привязали (или проверили при старте): отправить накопленное
                self.busy = False
                self.notes["steam"] = message or None
                self.files_at = None  # аккаунт мог смениться: чек-лист читает его userdata
            elif kind == "download":
                version, manual = data
                self.client.checking = False
                self.client.pending = version
                if version:
                    self.notes["update"] = i18n.t("win.note.ready", v=version)
                elif manual:
                    self.notes["update"] = i18n.t("win.note.latest")
                else:
                    self.notes.pop("update", None)
            elif kind == "update":
                self.notes["update"] = data
            elif kind == "files":
                self.files, self.reading_files = data, False

    def tick(self):
        self.poll()
        signal = getattr(self, "show_signal", None)  # заглушки окна в тестах его не заводят
        if signal is not None and signal.poll():
            self.show()
        if self.close_requested and not self.client.checking:
            self.root.destroy()
            return
        if self.gsi_status is not None:
            self.gsi_text = self.gsi_status() or i18n.t("win.waiting")
        if self.matchend and self.profile:
            self.matchend.retry()
        seen = getattr(self, "overlay_seen", None)
        if seen is not None and not self.overlay_tip:
            try:
                saw = bool(seen())
                account = self.profile and self.profile.get("account_id")
                if saw or account != getattr(self, "perf_checked", 0):  # настройку Steam читаем раз на аккаунт
                    self.perf_checked = account
                    self.overlay_tip = steam_perf_tip(account, saw) or False
            except Exception:  # noqa: BLE001 — сбой съёмки или чтения настроек Steam не должен ломать окно
                pass
        idle = self.idle()
        reader = getattr(self, "read_files", None)  # заглушки окна в тестах его не заводят
        if reader and idle and (self.files_at is None or time.monotonic() - self.files_at >= FILES_EVERY):
            reader()
        self.client.tick(idle and not self.busy)
        if self.client.exit_code:
            self.root.destroy()
            return
        self.refresh()
        self.root.after(1000, self.tick)

    # --- рисование ---
    def font(self, size, semi=False):
        if semi:
            return (self.semi, size) if self.semi else (self.sans, size, "bold")
        return (self.sans, size)

    def metrics(self, font):
        if font not in self._fonts:
            self._fonts[font] = self.tkfont.Font(root=self.root, font=font)
        return self._fonts[font]

    def line_h(self, font):
        return self.metrics(font).metrics("linespace")

    def text(self, x, y, text, font, fill, anchor="nw", width=0):
        return self.canvas.create_text(x, y, text=text, font=font, fill=fill, anchor=anchor, width=width)

    def card(self, x0, y0, x1, y1, fill, outline="", radius=10):
        item = self.canvas.create_polygon(rounded_points(x0, y0, x1, y1, round(radius * self.k)), smooth=True,
                                          fill=fill, outline=outline)
        self.canvas.tag_lower(item)
        return item

    def buttons_width(self, buttons):
        font, k = self.font(9, True), self.k
        return sum(self.metrics(font).measure(b["text"]) + round(24 * k) for b in buttons) + round(6 * k) * (len(buttons) - 1)

    def draw_buttons(self, buttons, right, cy):
        """Кнопки справа налево от right, по центру cy. Главная — золотая, выключенная — без области нажатия."""
        c, k, font = self.canvas, self.k, self.font(9, True)
        half = (self.line_h(font) + round(12 * k)) / 2
        x1 = right
        for b in reversed(buttons):
            x0 = x1 - self.metrics(font).measure(b["text"]) - round(24 * k)
            fill, ink, edge = (GOLD, ON_GOLD, GOLD) if b["primary"] else (RAISED, TEXT, LINE)
            if not b["enabled"]:
                fill, ink, edge = CARD, DIM, LINE
            c.create_polygon(rounded_points(x0, cy - half, x1, cy + half, round(7 * k)), smooth=True, fill=fill,
                             outline=edge)
            self.text((x0 + x1) / 2, cy, b["text"], font, ink, anchor="center")
            if b["enabled"]:
                self.hits.append((x0, cy - half, x1, cy + half, b["key"]))
            x1 = x0 - round(6 * k)

    def draw_mark(self, x, cy, done, number):
        """Отметка шага: зелёный круг с галочкой или пустой круг с номером."""
        c, k = self.canvas, self.k
        r = round(11 * k)
        if done:
            c.create_oval(x, cy - r, x + 2 * r, cy + r, fill=GOOD, outline=GOOD)
            c.create_line(x + r * 0.55, cy, x + r * 0.9, cy + r * 0.36, x + r * 1.48, cy - r * 0.34, fill=BG,
                          width=max(2, round(2 * k)))
        else:
            c.create_oval(x, cy - r, x + 2 * r, cy + r, outline=LINE, width=max(1, round(1.5 * k)))
            self.text(x + r, cy, str(number), self.font(9, True), MUTED, anchor="center")
        return 2 * r

    def draw_check(self, check, x, y, right):
        """Строка чек-листа: значок, текст (красный — надо исправить) и кнопка действия справа. Низ строки."""
        k, font = self.k, self.font(9)
        color = {"ok": GOOD, "bad": BAD}.get(check["state"], DIM)
        button_w = self.buttons_width([check["button"]]) + round(10 * k) if check["button"] else 0
        r, cy = round(3.5 * k), y + self.line_h(font) / 2
        self.canvas.create_oval(x + round(2 * k), cy - r, x + round(2 * k) + 2 * r, cy + r, fill=color, outline=color)
        indent = x + round(16 * k)
        bottom = self.canvas.bbox(self.text(indent, y, check["text"], font, BAD if check["state"] == "bad" else MUTED,
                                            width=right - indent - button_w))[3]
        if check["button"]:
            half = (self.line_h(self.font(9, True)) + round(12 * k)) / 2
            bottom = max(bottom, y + 2 * half)
            self.draw_buttons([check["button"]], right, (y + bottom) / 2)
        return bottom

    def draw(self, view):
        c, k, W = self.canvas, self.k, self.width
        c.delete("all")
        self.hits = []
        self.drawn = view
        pad, inner = round(20 * k), round(16 * k)
        title_f, label_f = self.font(15, True), self.font(8, True)
        name_f, text_f = self.font(10, True), self.font(9)
        y = pad
        self.text(pad, y, "DotaImprove", title_f, TEXT)
        y += self.line_h(title_f) + round(2 * k)
        y = c.bbox(self.text(pad, y, view["summary"], self.font(10), GOOD if view["ready"] else MUTED,
                             width=W - 2 * pad))[3]

        y += round(18 * k)
        self.text(pad, y, i18n.t("win.label.connect"), label_f, DIM)
        y += self.line_h(label_f) + round(6 * k)
        top = y
        for n, step in enumerate(view["steps"]):
            if n:
                c.create_line(pad + inner, y, W - pad - inner, y, fill=LINE)
            y += round(12 * k)
            head_h = self.line_h(name_f)
            x = pad + inner + self.draw_mark(pad + inner, y + head_h / 2, step["done"], n + 1) + round(12 * k)
            buttons_w = self.buttons_width(step["buttons"]) if step["buttons"] else 0
            wrap = W - pad - inner - x - (buttons_w + round(12 * k) if buttons_w else 0)
            self.text(x, y, step["title"], name_f, TEXT)
            bottom = c.bbox(self.text(x, y + head_h + round(1 * k), step["text"], text_f, MUTED, width=wrap))[3]
            if step["buttons"]:
                self.draw_buttons(step["buttons"], W - pad - inner, (y + bottom) / 2)
            for check in step.get("checks") or []:
                bottom = self.draw_check(check, x, bottom + round(6 * k), W - pad - inner)
            y = bottom + round(12 * k)
        self.card(pad, top, W - pad, y, CARD, LINE)

        y += round(18 * k)
        self.text(pad, y, i18n.t("win.label.panel"), label_f, DIM)
        y += self.line_h(label_f) + round(6 * k)
        top = y
        for n, row in enumerate(view["rows"]):
            if n:
                c.create_line(pad + inner, y, W - pad - inner, y, fill=LINE)
            y += round(11 * k)
            x, right = pad + inner, W - pad - inner
            if row["kind"] == "toggle":
                sw, sh = round(38 * k), round(20 * k)
                self.text(x, y, row["title"], name_f, TEXT)
                bottom = c.bbox(self.text(x, y + self.line_h(name_f) + round(1 * k), row["text"], text_f, MUTED,
                                          width=right - x - sw - round(16 * k)))[3]
                cy = (y + bottom) / 2
                c.create_polygon(rounded_points(right - sw, cy - sh / 2, right, cy + sh / 2, sh // 2), smooth=True,
                                 fill=GOOD if row["on"] else LINE, outline="")
                knob, gap = sh - round(6 * k), round(3 * k)
                kx = right - gap - knob if row["on"] else right - sw + gap
                c.create_oval(kx, cy - knob / 2, kx + knob, cy + knob / 2, fill=BG if row["on"] else MUTED, outline="")
                self.hits.append((x, y - round(6 * k), right, bottom + round(6 * k), "toggle:" + row["key"]))
            elif row["kind"] == "lang":
                bottom = y + max(self.line_h(name_f), round(26 * k))
                cy = (y + bottom) / 2
                self.text(x, cy, row["title"], name_f, TEXT, anchor="w")
                pill_f = self.font(9, True)
                pill_w, gap = round(44 * k), round(6 * k)
                half = (self.line_h(pill_f) + round(12 * k)) / 2
                x1 = right
                for code in reversed(i18n.LANGS):
                    on = code == row["value"]
                    c.create_polygon(rounded_points(x1 - pill_w, cy - half, x1, cy + half, round(7 * k)), smooth=True,
                                     fill=LINE if on else CARD, outline=MUTED if on else LINE)  # золото — только у главной кнопки
                    self.text(x1 - pill_w / 2, cy, code.upper(), pill_f, TEXT if on else DIM, anchor="center")
                    self.hits.append((x1 - pill_w, cy - half, x1, cy + half, "lang:" + code))
                    x1 -= pill_w + gap
                bottom = max(bottom, cy + half)
            else:
                box, value_w = round(26 * k), round(58 * k)
                bottom = y + max(self.line_h(name_f), box)
                cy = (y + bottom) / 2
                self.text(x, cy, row["title"], name_f, TEXT, anchor="w")
                for sign, glyph, x1, on in (("+", "+", right, row["up"]), ("-", "−", right - box - value_w, row["down"])):
                    c.create_polygon(rounded_points(x1 - box, cy - box / 2, x1, cy + box / 2, round(7 * k)), smooth=True,
                                     fill=RAISED if on else CARD, outline=LINE)
                    self.text(x1 - box / 2, cy - round(1 * k), glyph, self.font(11, True), TEXT if on else DIM,
                              anchor="center")
                    if on:
                        self.hits.append((x1 - box, cy - box / 2, x1, cy + box / 2, row["key"] + sign))
                self.text(right - box - value_w / 2, cy, row["value"], name_f, TEXT, anchor="center")
            y = bottom + round(11 * k)
        self.card(pad, top, W - pad, y, CARD, LINE)

        if view["overlay_note"]:
            y += round(10 * k)
            buttons = [view["restart"]] if view["restart"] else []
            wrap = W - 2 * pad - (self.buttons_width(buttons) + round(12 * k) if buttons else 0)
            note_top = y
            y = c.bbox(self.text(pad, y, view["overlay_note"], text_f, MUTED, width=wrap))[3]
            if buttons:
                half = (self.line_h(self.font(9, True)) + round(12 * k)) / 2
                y = max(y, note_top + 2 * half)
                self.draw_buttons(buttons, W - pad, (note_top + y) / 2)

        y += round(18 * k)
        c.create_line(pad, y, W - pad, y, fill=LINE)
        y += round(14 * k)
        report = view["report"]
        half = (self.line_h(self.font(9, True)) + round(12 * k)) / 2
        box = round(14 * k)
        cy = y + half
        on = report["attach"]
        c.create_rectangle(pad, cy - box / 2, pad + box, cy + box / 2, outline=MUTED if on else LINE,
                           fill=GOOD if on else CARD)
        if on:
            c.create_line(pad + box * 0.22, cy, pad + box * 0.42, cy + box * 0.22, pad + box * 0.8, cy - box * 0.25,
                          fill=BG, width=max(2, round(2 * k)))
        label = self.text(pad + box + round(8 * k), cy, report["toggle"]["title"], text_f, MUTED, anchor="w")
        x1 = c.bbox(label)[2]
        self.hits.append((pad, cy - half, x1, cy + half, "toggle:" + report["toggle"]["key"]))
        self.draw_buttons([report["button"]], W - pad, cy)
        y = cy + half
        if report["note"]:
            y = c.bbox(self.text(pad, y + round(8 * k), report["note"], text_f, MUTED, width=W - 2 * pad))[3]
        y += round(14 * k)
        buttons = [view["check"]]
        half = (self.line_h(self.font(9, True)) + round(12 * k)) / 2
        wrap = W - 2 * pad - self.buttons_width(buttons) - round(12 * k)
        note = self.text(pad, y, view["version"], text_f, MUTED, width=wrap)
        text_bottom = c.bbox(note)[3]
        bottom = max(text_bottom, y + 2 * half)
        c.move(note, 0, (bottom - text_bottom) / 2)
        self.draw_buttons(buttons, W - pad, (y + bottom) / 2)
        self.fit(round(bottom + pad))

    def refit(self):
        """Подогнать окно ещё раз, когда оно снова на экране (до первой отрисовки высоты содержимого нет)."""
        if getattr(self, "content_h", None):
            self.fit(self.content_h)

    def fit(self, content_h):
        """Высота холста — не выше рабочей области экрана; лишнее прокручивается, окно сдвигается вверх."""
        c, w = self.canvas, self.window
        self.content_h = content_h
        try:
            if w.state() != "normal":
                # свёрнутое окно Windows держит в -32000: «уехало за экран» -> geometry() по свёрнутому окну, и
                # оно разворачивалось квадратиком 16x28 (проверено на чистой Windows 11). Подгоним при показе (<Map>)
                return
        except Exception:  # noqa: BLE001 — окно закрывается
            return
        try:
            w.update_idletasks()
            hwnd = w.wm_frame()
            hwnd = int(hwnd, 16) if isinstance(hwnd, str) else int(hwnd)
            area = work_area(hwnd)
            mapped = w.winfo_ismapped()
            # рамка Windows: заголовок и края — разница внешней и внутренней высоты; до показа — оценка
            frame_h = (w.winfo_rooty() - w.winfo_y() + (w.winfo_rootx() - w.winfo_x())) if mapped else 0
            frame_h = frame_h if frame_h > 0 else round(40 * self.k)
            top = w.winfo_y()
        except Exception:  # noqa: BLE001 — не Windows / окно закрывается
            area, frame_h, top = None, 0, 0
        height, scroll, new_top = fit_window(content_h, frame_h, top, area)
        c.configure(height=height, scrollregion=(0, 0, self.width, content_h))
        if scroll and not self.scrolling:
            self.scrollbar.pack(side="right", fill="y")
        elif not scroll and self.scrolling:
            self.scrollbar.pack_forget()
            c.yview_moveto(0)
        self.scrolling = scroll
        if new_top is not None:
            w.geometry("+%d+%d" % (w.winfo_x(), new_top))
