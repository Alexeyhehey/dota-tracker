"""Поиск Dota 2 и установка своего cfg для Game State Integration.

python tracker/gsi_setup.py --check | --install [--port N] | --uninstall | --print

Пишем только свой файл с маркером; localconfig.vdf, video.txt и чужие cfg только читаем. Старый файл разработки
gamestate_integration_tracker.cfg (порт 3010) убираем лишь по нажатию игрока — переименованием в .disabled.
Токен в --print не показывается. Только стандартная библиотека."""
import glob
import os
import re
import secrets
import socket
import sys

MARKER = "// managed-by:dota-tracker"
CFG_NAME = "gamestate_integration_dota_tracker_client.cfg"
CFG_SUBDIR = os.path.join("cfg", "gamestate_integration")
DOTA_APP_ID = "570"
STEAM_ROOT_ENV = "TRACKER_STEAM_ROOT"
# (куст, ключ, значение) — по порядку; первый найденный путь выигрывает, остальные тоже идут в поиск библиотек
REGISTRY_KEYS = (("HKCU", r"Software\Valve\Steam", "SteamPath"),
                 ("HKLM", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"))
_TOKEN = re.compile(r'\s+|//[^\n]*|"((?:[^"\\]|\\.)*)"|([{}])')
_ESCAPE = {"n": "\n", "t": "\t"}


def winreg_read(hive, key, name):
    """Читает строку из реестра; нет значения или не Windows — None."""
    try:
        import winreg
        root = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}[hive]
        with winreg.OpenKey(root, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except (ImportError, OSError):
        return None


def steam_roots(read_registry=winreg_read):
    """Корни Steam: TRACKER_STEAM_ROOT (если задана — только она) или реестр."""
    forced = os.environ.get(STEAM_ROOT_ENV)
    if forced:
        return [forced]
    roots = []
    for hive, key, name in REGISTRY_KEYS:
        value = read_registry(hive, key, name)
        if value and os.path.normpath(value) not in roots:
            roots.append(os.path.normpath(value))
    return roots


STEAM_PERF_TOP = (1, 2)  # углы монитора производительности Steam: 1 — левый верхний, 2 — правый верхний (3, 4 — низ)
STEAM_PERF_WIDE = 3      # с этой подробности полоса монитора широкая и заходит на портреты героев


def steam_perf_monitor(account=None, roots=None):
    """Монитор производительности Steam: {"corner", "level", "hotkey"} или None (выключен, не нашли).

    Steam рисует его ВНУТРИ кадра игры (оверлей встраивается в Dota), поэтому никакая съёмка окна его не убирает:
    если он сверху, он закрывает портреты врагов. Настройка — userdata/<account>/config/localconfig.vdf;
    без account берём самый свежий файл (обычно текущий пользователь)."""
    roots = steam_roots() if roots is None else roots
    who = str(account) if account and str(account).isdigit() else "*"
    files = [f for r in roots for f in glob.glob(os.path.join(r, "userdata", who, "config", "localconfig.vdf"))]
    if not files:
        return None
    try:
        path = max(files, key=os.path.getmtime)
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None

    def value(name):
        m = re.search(r'"%s"\s+"([^"]*)"' % name, text)
        return m.group(1) if m else ""

    try:
        corner, level = int(value("InGameOverlayShowFPSCorner") or 0), int(value("InGameOverlayShowFPSDetailLevel") or 0)
    except ValueError:
        return None
    if not corner:
        return None
    hotkey = value("InGameOverlayShowFPSHotKey")
    return {"corner": corner, "level": level, "hotkey": hotkey[4:] if hotkey.startswith("KEY_") else hotkey}


def steam_perf_over_heroes(perf):
    """True — монитор Steam сверху и широкий: закроет полосу героев."""
    return bool(perf) and perf["corner"] in STEAM_PERF_TOP and perf["level"] >= STEAM_PERF_WIDE


def _userdata_file(roots, account, *parts):
    """Самый свежий userdata/<account>/<parts> во всех корнях Steam; без account — любого пользователя."""
    who = str(account) if account and str(account).isdigit() else "*"
    files = [f for r in roots for f in glob.glob(os.path.join(r, "userdata", who, *parts))]
    if not files and who != "*":
        return _userdata_file(roots, None, *parts)  # аккаунт сайта не тот, что в Steam на этом ПК — берём свежий
    try:
        return max(files, key=os.path.getmtime) if files else None
    except OSError:
        return None


def _ci(node, *keys):
    """Путь по вложенным dict без учёта регистра ключей (Steam пишет то Software, то software)."""
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = next((v for k, v in node.items() if k.lower() == key.lower()), None)
    return node


def launch_options(account=None, roots=None):
    """Параметры запуска Dota из localconfig.vdf: строка ("" — пусто) или None (файла или записи Dota нет)."""
    roots = steam_roots() if roots is None else roots
    path = _userdata_file(roots, account, "config", "localconfig.vdf")
    if path is None:
        return None
    try:
        data = _read_kv(path)
    except (OSError, ValueError):
        return None
    apps = _ci(data, "UserLocalConfigStore", "Software", "Valve", "Steam", "apps")
    dota = _ci(apps, DOTA_APP_ID)
    if not isinstance(dota, dict):
        return None
    value = _ci(dota, "LaunchOptions")
    return value if isinstance(value, str) else ""


def has_gsi_flag(options):
    return bool(options) and re.search(r"(?:^|\s)-gamestateintegration(?:\s|$)", options, re.I) is not None


def video_mode(account=None, roots=None):
    """Режим окна Dota из userdata/<account>/570/local/cfg/video.txt: "borderless" (окно без рамки), "fullscreen",
    "windowed" (окно с рамкой) или None — файла нет (Dota на этом ПК ещё не запускалась)."""
    roots = steam_roots() if roots is None else roots
    path = _userdata_file(roots, account, DOTA_APP_ID, "local", "cfg", "video.txt")
    if path is None:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(256 * 1024)
    except OSError:
        return None

    def value(name):
        m = re.search(r'"setting\.%s"\s+"([^"]*)"' % name, text)
        return m.group(1).strip() if m else None

    fullscreen, borderless = value("fullscreen"), value("nowindowborder")
    if fullscreen is None:
        return None
    if fullscreen == "1":
        return "fullscreen"
    return "borderless" if borderless == "1" else "windowed"


LEGACY_NAME = "gamestate_integration_tracker.cfg"


def legacy_cfgs(dirs):
    """Старые файлы связи разработки: gamestate_integration_tracker.cfg с маркером трекера или портом 3010."""
    found = []
    for d in dirs:
        p = os.path.join(d, CFG_SUBDIR, LEGACY_NAME)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read(64 * 1024)
        except OSError:
            continue
        if "managed-by" in text or re.search(r"127\.0\.0\.1:3010(?![0-9])", text):
            found.append(p)
    return found


def disable_legacy(path):
    """Убрать старый файл по просьбе игрока: переименовать в .disabled (Dota читает только *.cfg). Новое имя."""
    if os.path.basename(path) != LEGACY_NAME:
        raise ValueError("это не старый файл связи: %s" % path)
    target, n = path + ".disabled", 1
    while os.path.exists(target):
        n += 1
        target = "%s.disabled%d" % (path, n)
    os.replace(path, target)
    return target


def parse_kv(text):
    """Минимальный разбор KeyValues (vdf/acf) во вложенные dict; кривой файл — ValueError."""
    stack, key, pos = [{}], None, 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise ValueError("KeyValues: неожиданный символ в позиции %d" % pos)
        pos = m.end()
        if m.group(1) is not None:
            s = re.sub(r"\\(.)", lambda e: _ESCAPE.get(e.group(1), e.group(1)), m.group(1))
            if key is None:
                key = s
            else:
                stack[-1][key], key = s, None
        elif m.group(2) == "{":
            if key is None:
                raise ValueError("KeyValues: '{' без ключа")
            child = stack[-1][key] = {}
            stack.append(child)
            key = None
        elif m.group(2) == "}":
            if key is not None or len(stack) == 1:
                raise ValueError("KeyValues: лишняя '}'")
            stack.pop()
    if key is not None or len(stack) != 1:
        raise ValueError("KeyValues: файл оборван")
    return stack[0]


def _read_kv(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse_kv(f.read())


def libraries(root):
    """Папки библиотек Steam: сам корень и пути из libraryfolders.vdf (новый и старый формат)."""
    libs = [root]
    vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
    if os.path.isfile(vdf):
        data = _read_kv(vdf).get("libraryfolders") or {}
        for k, entry in data.items():
            path = entry.get("path") if isinstance(entry, dict) else entry if k.isdigit() else None
            if path:
                libs.append(path)
    return libs


def dota_dirs(roots):
    """Папки game\\dota всех установок Dota 2 во всех библиотеках; нет Dota — пустой список."""
    found, seen = [], set()
    for root in roots:
        for lib in libraries(root):
            manifest = os.path.join(lib, "steamapps", "appmanifest_%s.acf" % DOTA_APP_ID)
            if not os.path.isfile(manifest):
                continue
            name = _read_kv(manifest).get("AppState", {}).get("installdir")
            d = os.path.normpath(os.path.join(lib, "steamapps", "common", name or "dota 2 beta", "game", "dota"))
            if d.lower() not in seen and os.path.isdir(d):
                seen.add(d.lower())
                found.append(d)
    return found


def cfg_path(dota_dir):
    return os.path.join(dota_dir, CFG_SUBDIR, CFG_NAME)


def cfg_text(port, token):
    """Тот же формат, что у gsi/gamestate_integration_tracker.cfg, плюс блок auth."""
    return (MARKER + '\n"dota-tracker"\n{\n'
            '  "uri"        "http://127.0.0.1:%d/"\n  "timeout"    "5.0"\n  "buffer"     "0.1"\n'
            '  "throttle"   "0.25"\n  "heartbeat"  "30.0"\n  "auth" { "token" "%s" }\n'
            '  "data" { "provider" "1" "map" "1" "player" "1" "hero" "1" "items" "1" "draft" "1" "buildings" "1" "events" "1" }\n}\n'
            % (port, token))


def is_ours(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.readline().strip() == MARKER
    except OSError:
        return False


def install(dirs, port, token):
    """Атомарно пишет свой cfg в каждую папку Dota; чужой файл с тем же именем — FileExistsError."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", token or ""):
        raise ValueError("токен: только буквы, цифры, '-' и '_'")
    targets = [cfg_path(d) for d in dirs]
    for p in targets:
        if os.path.exists(p) and not is_ours(p):
            err = FileExistsError("%s уже есть и не наш (нет строки %s); не перезаписываю" % (p, MARKER))
            err.path = p  # окно клиента показывает свой текст на языке игрока и подставляет путь
            raise err
    for p in targets:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(cfg_text(port, token))
        os.replace(tmp, p)
    return targets


def uninstall(dirs):
    """Удаляет только свои cfg (с маркером); возвращает удалённые пути."""
    removed = []
    for d in dirs:
        p = cfg_path(d)
        if os.path.isfile(p) and is_ours(p):
            os.remove(p)
            removed.append(p)
    return removed


def new_token():
    return secrets.token_urlsafe(32)


def free_port(preferred=3010, last=3030):
    """Первый порт из диапазона, который можно занять на 127.0.0.1."""
    for port in range(preferred, last + 1):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise OSError("нет свободного порта %d-%d" % (preferred, last))


def state(dirs):
    """По папке: 'наш' / 'чужой' (файл без маркера) / 'нет'."""
    return {d: ("нет" if not os.path.exists(cfg_path(d)) else "наш" if is_ours(cfg_path(d)) else "чужой")
            for d in dirs}


def main(argv):
    args = list(argv)
    port = None
    if "--port" in args:
        i = args.index("--port")
        port = int(args[i + 1])
        del args[i:i + 2]
    cmd = args[0] if len(args) == 1 else None
    if cmd not in ("--check", "--install", "--uninstall", "--print"):
        print(__doc__)
        return 2
    dirs = dota_dirs(steam_roots())
    if cmd in ("--check", "--print"):
        for d, st in state(dirs).items():
            print("%s: %s" % (d, st))
        if not dirs:
            print("Dota 2 не найдена")
        return 0 if dirs else 1
    if cmd == "--uninstall":
        for p in uninstall(dirs):
            print("удалён", p)
        return 0
    if not dirs:
        print("Dota 2 не найдена")
        return 1
    for p in install(dirs, port or free_port(), new_token()):
        print("записан", p)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
