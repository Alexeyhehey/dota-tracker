"""Портативный клиент: профиль, привязка Steam и установка подписанных стабильных версий."""
import json
import queue
import threading
import time
import urllib.parse
import webbrowser
from hashlib import sha256
from pathlib import Path

if __package__:
    from . import account, gsi_setup, launcher, settings, updater
    from .version import VERSION
else:
    import account
    import gsi_setup
    import launcher
    import settings
    import updater
    from version import VERSION

HEALTHY_AFTER = 60
CHECK_EVERY = 6 * 3600
FIRST_CHECK = 30


def read_config(root):
    cfg = json.loads((root / "client.json").read_text(encoding="utf-8"))
    server = account.check_base(cfg["server"])
    manifest = urllib.parse.urlsplit(cfg["manifest"])
    if (not manifest.hostname or manifest.username is not None or manifest.fragment or manifest.query
            or not manifest.path.endswith(".json")
            or not (manifest.scheme == "https" or (manifest.scheme == "http" and manifest.hostname == "127.0.0.1"))):
        raise ValueError("Нужен HTTPS-адрес манифеста стабильных обновлений")
    keys = {name: bytes.fromhex(key) for name, key in cfg["release_keys"].items()}
    if not keys or any(not name or len(key) != 32 for name, key in keys.items()):
        raise ValueError("Нужен публичный ключ Ed25519")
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

    def check_updates(self, manual=False):
        if self.checking or self.pending:
            return
        state = launcher.load_state(self.root)
        if state.get("current") != VERSION:
            if manual:
                self.messages.put(("update", "Новая версия проверяется после запуска. Подожди минуту."))
            return
        self.checking = True
        self.next_check = self.clock() + CHECK_EVERY

        def work():
            try:
                version = self.check(self.root, self.manifest, channel="stable", keys=self.keys, current=VERSION)
                self.messages.put(("download", (version, manual)))
            except (OSError, ValueError):
                self.messages.put(("download", (None, manual)))

        threading.Thread(target=work, daemon=True, name="stable-update").start()

    def tick(self, idle):
        now = self.clock()
        if not self.healthy and now - self.started >= HEALTHY_AFTER:
            launcher.accept_healthy(self.root, VERSION)
            self.healthy = True
        if now >= self.next_check and not self.pending and not self.checking:
            self.check_updates()
        if self.pending and self.healthy and idle:
            self.exit_code = launcher.RESTART


class Panel:
    def __init__(self, root, client, idle, *, gsi_status=None):
        import tkinter as tk
        from tkinter import ttk

        self.root, self.client, self.idle = root, client, idle
        self.gsi_status = gsi_status
        self.profile = None
        self.busy = False
        self.close_requested = False
        self.window = tk.Toplevel(root)
        self.window.title("DotaImprove")
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(self.window, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="DotaImprove", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(frame, text=f"Версия {VERSION} · стабильный канал").pack(anchor="w", pady=(0, 12))
        steam = ttk.LabelFrame(frame, text="Steam", padding=(12, 8))
        steam.pack(fill="x", pady=(0, 8))
        self.steam_label = ttk.Label(steam, text="Проверяем привязку Steam…", wraplength=390)
        self.steam_label.pack(anchor="w")
        row = ttk.Frame(steam)
        row.pack(anchor="w", pady=(6, 0))
        self.link = ttk.Button(row, text="Войти через Steam", command=self.sign_in)
        self.link.pack(side="left")
        self.dashboard = ttk.Button(row, text="Мои матчи", command=self.open_dashboard, state="disabled")
        self.dashboard.pack(side="left", padx=(6, 0))
        self.unlink = ttk.Button(row, text="Отвязать", command=self.sign_out, state="disabled")
        self.unlink.pack(side="left", padx=(6, 0))
        dota = ttk.LabelFrame(frame, text="Связь с Dota 2", padding=(12, 8))
        dota.pack(fill="x", pady=(0, 8))
        self.gsi_label = ttk.Label(dota, text="Ждём данные игры", wraplength=390)
        self.gsi_label.pack(anchor="w")
        ttk.Button(dota, text="Настроить Dota", command=self.setup_dota).pack(anchor="w", pady=(6, 0))
        self.dota_label = ttk.Label(dota, text="В параметрах запуска Dota нужен -gamestateintegration.",
                                    wraplength=390)
        self.dota_label.pack(anchor="w", pady=(4, 0))

        overlay = ttk.LabelFrame(frame, text="Оверлей", padding=(12, 8))
        overlay.pack(fill="x", pady=(0, 8))
        self.capture = tk.BooleanVar(master=self.window, value=client.settings["capture"])
        ttk.Checkbutton(overlay, text="Распознавать пики врагов до горна", variable=self.capture).pack(anchor="w")
        ttk.Label(overlay, text="Считывается верхняя полоса экрана до горна.", wraplength=390).pack(anchor="w")
        self.winprob = tk.BooleanVar(master=self.window, value=client.settings["winprob"])
        ttk.Checkbutton(overlay, text="Показывать шанс победы", variable=self.winprob).pack(anchor="w", pady=(4, 0))

        options = ttk.Frame(overlay)
        options.pack(anchor="w", pady=(6, 6))
        self.font = tk.StringVar(master=self.window, value=str(client.settings["font"]))
        self.opacity = tk.StringVar(master=self.window, value=f'{client.settings["alpha"] * 100:g}')
        ttk.Label(options, text="Размер текста").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(options, from_=8, to=40, textvariable=self.font, width=4).grid(row=0, column=1, padx=(4, 12))
        ttk.Label(options, text="Непрозрачность, %").grid(row=0, column=2, sticky="w")
        ttk.Spinbox(options, from_=20, to=100, textvariable=self.opacity, width=5).grid(row=0, column=3, padx=(4, 0))
        ttk.Button(overlay, text="Сохранить настройки", command=self.save_overlay).pack(anchor="w")
        self.overlay_label = ttk.Label(overlay, text="Вступят в силу после перезапуска DotaImprove.", wraplength=390)
        self.overlay_label.pack(anchor="w", pady=(4, 0))

        self.check = ttk.Button(frame, text="Проверить обновления", command=self.check_now)
        self.check.pack(anchor="w")
        self.update_label = ttk.Label(frame, text="", wraplength=390)
        self.update_label.pack(anchor="w", pady=(4, 0))
        self.run_account("profile")
        root.after(250, self.tick)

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
        self.enable_account()
        client = self.client

        def show(code, url):
            client.messages.put(("steam-code", (code, url)))

        def work():
            profile = self.profile
            message = ""
            try:
                if action == "unlink":
                    account.unlink(client.server, client.token_path)
                    profile = None
                elif action == "link" and not account.link(client.server, client.token_path, "DotaImprove", show):
                    message = "Вход не завершён. Запроси новый код и повтори."
                else:
                    profile = account.profile(client.server, client.token_path)
            except account.Unlinked:
                profile = None
            except (OSError, ValueError):
                message = "Сервер входа недоступен. Попробуй ещё раз."
            client.messages.put(("steam-result", (profile, message)))

        threading.Thread(target=work, daemon=True, name="steam-link").start()

    def enable_account(self):
        self.link.configure(state="disabled" if self.busy or self.profile else "normal")
        self.unlink.configure(state="normal" if self.profile and not self.busy else "disabled")
        self.dashboard.configure(state="normal" if self.profile else "disabled")

    def sign_in(self):
        self.steam_label.configure(text="Запрашиваем код устройства…")
        self.run_account("link")

    def sign_out(self):
        self.run_account("unlink")

    def open_dashboard(self):
        account_id = self.profile["account_id"]
        webbrowser.open(f"{self.client.server}/u/{account_id}/")

    def setup_dota(self):
        try:
            dirs = gsi_setup.dota_dirs(gsi_setup.steam_roots())
            if not dirs:
                self.dota_label.configure(text="Dota 2 не найдена в библиотеках Steam.")
                return
            gsi_setup.install(dirs, self.client.settings["gsi_port"], self.client.gsi_token)
            self.dota_label.configure(text="Настройки записаны. Добавь -gamestateintegration и перезапусти Dota.")
        except (OSError, ValueError) as exc:
            self.dota_label.configure(text=f"Не удалось настроить GSI. {exc}")

    def save_overlay(self):
        try:
            changed = {"capture": self.capture.get(), "winprob": self.winprob.get(),
                       "font": int(self.font.get()), "alpha": float(self.opacity.get().replace(",", ".")) / 100}
            if any(not settings.SPEC[k][1](v) for k, v in changed.items()):
                raise ValueError("settings")
        except ValueError:
            self.overlay_label.configure(text="Размер текста от 8 до 40, непрозрачность от 20 до 100 %.")
            return
        try:
            self.client.settings = settings.save(str(self.client.profile / "settings.json"),
                                                 {**self.client.settings, **changed})
        except OSError:
            self.overlay_label.configure(text="Не удалось сохранить настройки. Попробуй ещё раз.")
            return
        self.overlay_label.configure(text="Сохранено. Перезапусти DotaImprove между матчами.")

    def check_now(self):
        self.update_label.configure(text="Проверяем стабильный канал…")
        self.client.check_updates(manual=True)

    def poll(self):
        while not self.client.messages.empty():
            kind, data = self.client.messages.get_nowait()
            if kind == "steam-code":
                code, url = data
                self.steam_label.configure(text=f"Код {code}. Сверь его в браузере и подтверди привязку.")
                webbrowser.open(url + "?" + urllib.parse.urlencode({"code": code}))
            elif kind == "steam-result":
                self.profile, message = data
                self.busy = False
                name = (self.profile.get("name") or self.profile["account_id"]) if self.profile else None
                self.steam_label.configure(text=message or (f"Steam привязан · {name}" if name else "Steam не привязан"))
                self.enable_account()
            elif kind == "download":
                version, manual = data
                self.client.checking = False
                self.client.pending = version
                if version:
                    self.update_label.configure(text=f"Версия {version} готова. Установится между матчами.")
                elif manual:
                    self.update_label.configure(text="Обновление не получено. Можно продолжать на текущей версии.")
            elif kind == "update":
                self.update_label.configure(text=data)

    def tick(self):
        self.poll()
        if self.close_requested and not self.client.checking:
            self.root.destroy()
            return
        if self.gsi_status is not None:
            self.gsi_label.configure(text=self.gsi_status() or "Ждём данные игры")
        self.client.tick(self.idle() and not self.busy)
        if self.client.exit_code:
            self.root.destroy()
            return
        self.check.configure(state="disabled" if self.client.checking or self.client.pending else "normal")
        self.root.after(1000, self.tick)
