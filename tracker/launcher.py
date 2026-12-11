"""Лаунчер-сторож: выбирает версию приложения, запускает её дочерним процессом и откатывает при падениях.
Состояние — state.json в каталоге установки (root): current, previous, pending, bad, max_seq, install_id, crashes.
Код выхода 75 приложения значит «перезапусти меня в новую версию»; 0 — пользователь закрыл окно.
Отметка здоровья — файл versions/<v>/.healthy: её создаёт само приложение (mark_healthy), когда окно живёт 60 с."""
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time

RESTART = 75
CRASH_LIMIT, CRASH_WINDOW = 3, 600  # столько падений current за столько секунд — откат на previous
MUTEX_NAME = "Local\\DotaTrackerLauncher"
WINDOW_TITLE, WINDOW_CLASS = "DotaImprove", "TkTopLevel"  # окно клиента (installed.py), класс Tk-окна верхнего уровня
FIND_FOR = 5  # столько секунд ждём окно уже запущенного клиента: он мог только начать запускаться
# Именованное событие «покажи окно»: окно клиента бывает скрыто (withdraw — закрыт крестиком, пока идёт проверка
# обновлений), и тогда поднять его может только сам Tk — ShowWindow снаружи Tk не заметил бы. Клиент ждёт событие.
SHOW_EVENT = "Local\\DotaImproveShowWindow"
MB_SETFOREGROUND, MB_TOPMOST = 0x10000, 0x40000  # сообщение лаунчера не должно прятаться под другими окнами
_mutex = None
# Запасные строки на случай, если i18n.py установленной версии не загрузился. Основные — в tracker/i18n.py.
FALLBACK = {"launch.running": "DotaImprove уже запущен, но его окно не найдено. Подождите несколько секунд и "  # i18n-ok
                              "откройте ярлык снова.",  # i18n-ok
            "launch.failed": "Не удалось запустить приложение. Подробности: {log}"}  # i18n-ok


def version_key(name):
    """Версия «1.2.3» -> (1, 2, 3); не версия -> None."""
    return tuple(map(int, name.split("."))) if re.fullmatch(r"\d+(\.\d+)*", name) else None


def versions(root):
    d = os.path.join(root, "versions")
    names = os.listdir(d) if os.path.isdir(d) else []
    return sorted((n for n in names if version_key(n) and os.path.isdir(os.path.join(d, n))), key=version_key)


def load_state(root):
    """state.json; испорченный или отсутствующий восстанавливаем по папке versions и записываем."""
    path = os.path.join(root, "state.json")
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            raise ValueError
        return state
    except (OSError, ValueError):
        found = versions(root)
        state = {"current": found[-1] if found else None, "previous": None, "pending": None, "bad": [],
                 "max_seq": 0, "install_id": secrets.token_hex(16)}
        save_state(root, state)
        return state


def save_state(root, state):
    path = os.path.join(root, "state.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def mark_healthy(root, version):
    """Вызывает приложение, когда окно поднято и прошло 60 с."""
    open(os.path.join(root, "versions", version, ".healthy"), "w").close()


def accept_healthy(root, version):
    """Закрепляет успешно запущенный кандидат, пока сторож ждёт завершения процесса."""
    mark_healthy(root, version)
    state = load_state(root)
    if state.get("pending") == version:
        state.update(previous=state["current"], current=version, pending=None, crashes=[])
        save_state(root, state)
        _cleanup(root, state)


def command(root, version, python=None):
    return [python or os.path.join(root, "runtime", "pythonw.exe"),
            os.path.join(root, "versions", version, "tracker", "overlay.py"), "--installed"]


def next_step(state, last=None, now=0):
    """Решение без процессов и диска: ("run", версия, новое состояние) | ("exit", None, …) | ("stop", None, …).
    last — итог прошлого запуска {"version", "code", "healthy"} или None в начале."""
    s = dict(state, bad=list(state.get("bad", [])))
    crashes = [t for t in s.get("crashes", []) if now - t < CRASH_WINDOW]
    if last and last["version"] == s.get("pending"):
        if last["healthy"]:  # новая версия прожила 60 с: она теперь основная
            s.update(previous=s["current"], current=s["pending"], pending=None)
            crashes = []
        elif last["code"] == 0:  # пользователь закрыл её в первую минуту: не сбой, попробуем в следующий запуск
            return "exit", None, dict(s, crashes=crashes)
        elif last["code"] != RESTART:  # упала раньше, чем стала здоровой
            s["bad"].append(s["pending"])
            s["pending"] = None
            return _launch(s, crashes)
    if last and last["version"] == s["current"] and last["code"] == 0:
        return "exit", None, dict(s, crashes=crashes)
    if last and last["version"] == s["current"] and last["code"] != RESTART:
        crashes.append(now)
        if len(crashes) >= CRASH_LIMIT:
            prev = s.get("previous")
            if not prev or prev in s["bad"]:
                return "stop", None, dict(s, crashes=crashes)
            s["bad"].append(s["current"])
            s.update(current=prev, previous=None)
            crashes = []
    return _launch(s, crashes)


def _launch(s, crashes):
    s["crashes"] = crashes
    if s.get("pending") and s["pending"] not in s["bad"]:
        return "run", s["pending"], s
    return ("run", s["current"], s) if s.get("current") else ("stop", None, s)


def run(root, spawn=None, clock=time.time, log=None, python=None, max_steps=None):
    """Цикл «решение -> запуск». Возвращает "exit" или ("stop", путь к логу)."""
    spawn = spawn or (lambda cmd: subprocess.Popen(cmd).wait())

    def note(text):
        if log:
            os.makedirs(os.path.dirname(log), exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")

    last = None
    for _ in range(max_steps or 10 ** 9):
        state = load_state(root)
        action, version, new = next_step(state, last, clock())
        if new != state:
            save_state(root, new)
            if new["current"] != state["current"]:
                _cleanup(root, new)
        if action != "run":
            note(f"{action}: current={new.get('current')} previous={new.get('previous')} bad={new['bad']}")
            return "exit" if action == "exit" else ("stop", log)
        healthy_file = os.path.join(root, "versions", version, ".healthy")
        if os.path.exists(healthy_file):
            os.remove(healthy_file)
        code = spawn(command(root, version, python))
        last = {"version": version, "code": code, "healthy": os.path.exists(healthy_file)}
        note(f"{version}: код {code}, healthy={last['healthy']}")
    return "exit"


def _cleanup(root, state):
    """После переключения удаляем версии, кроме current, previous, pending (и недокачанных *.tmp)."""
    keep = {state.get("current"), state.get("previous"), state.get("pending")}
    for name in versions(root):
        if name not in keep:
            shutil.rmtree(os.path.join(root, "versions", name), ignore_errors=True)


def logged_spawn(root, log, env):
    """Запуск версии с выводом в журнал сторожа. Журнал открывается заново на каждый запуск: дочерний процесс
    пишет с позиции, унаследованной при открытии, и общий на все запуски файл затирал бы строки сторожа."""
    def spawn(cmd):
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(os.devnull, "rb") as no_input, open(log, "ab") as output:
            return subprocess.run(cmd, env=env, cwd=root, stdin=no_input, stdout=output, stderr=output).returncode
    return spawn


def acquire_mutex():
    """True — мы единственный экземпляр. Вне Windows проверка пропускается."""
    global _mutex
    if sys.platform != "win32":
        return True
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    _mutex = kernel.CreateMutexW(None, False, MUTEX_NAME)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def pick_window(windows):
    """Окно клиента из [(hwnd, класс, заголовок, видимо)]: видимое Tk-окно «DotaImprove» (браузер с сайтом и папка
    Проводника с тем же заголовком — другие классы). Нет — None."""
    for hwnd, cls, title, visible in windows:
        if visible and cls == WINDOW_CLASS and title == WINDOW_TITLE:
            return hwnd
    return None


def top_windows():
    """[(hwnd, класс, заголовок, видимо)] окон верхнего уровня. Только user32: процессы не открываем."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        cls, title = ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls, 64)
        user32.GetWindowTextW(hwnd, title, 64)
        found.append((hwnd, cls.value, title.value, bool(user32.IsWindowVisible(hwnd))))
        return True

    user32.EnumWindows(proc(each), 0)
    return found


def _kernel():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.restype = kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    return kernel


class ShowSignal:
    """Сторона клиента: событие SHOW_EVENT с автосбросом. poll() — True, если лаунчер просил показать окно.
    Дескриптор живёт, пока жив процесс; вне Windows и при ошибке — всегда False.
    Создаёт событие только клиент (второго клиента не пускает мьютекс), лаунчер его лишь открывает. Если событие
    уже было — его завёл кто-то чужой, возможно с ручным сбросом и поднятым: тогда poll() был бы True каждую
    секунду и окно крало бы фокус у Dota. Такой сигнал выключаем."""

    def __init__(self, name=SHOW_EVENT):
        self.handle = None
        if sys.platform == "win32":
            import ctypes
            kernel = _kernel()
            handle = kernel.CreateEventW(None, False, False, name)
            if handle and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                kernel.CloseHandle(handle)
                handle = None
            self.handle = handle or None

    def poll(self):
        return bool(self.handle) and _kernel().WaitForSingleObject(self.handle, 0) == 0  # WAIT_OBJECT_0

    def close(self):
        if self.handle:
            _kernel().CloseHandle(self.handle)
            self.handle = None


def ask_to_show(name=SHOW_EVENT):
    """Сторона лаунчера: попросить запущенный клиент показать окно. False — события нет (клиент ещё
    запускается, уже закрылся или старой версии)."""
    if sys.platform != "win32":
        return False
    import ctypes
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: клиент вправе вывести окно вперёд сам
    kernel = _kernel()
    handle = kernel.OpenEventW(0x0002, False, name)  # EVENT_MODIFY_STATE
    if not handle:
        return False
    try:
        return bool(kernel.SetEvent(handle))
    finally:
        kernel.CloseHandle(handle)


def show_running(windows=None, wait=FIND_FOR, clock=time.monotonic, sleep=time.sleep, ask=None):
    """Поднять окно уже запущенного клиента, в том числе скрытое. True — окно видно и выведено вперёд;
    False — окна нет (запускается или закрывается). Вне Windows — False."""
    if sys.platform != "win32" and windows is None:
        return False
    windows = windows or top_windows
    ask = ask or ask_to_show
    asked = False
    deadline = clock() + wait
    while True:
        asked = asked or ask()  # пока клиент не завёл событие, спрашиваем снова: он мог только запускаться
        hwnd = pick_window(windows())
        if hwnd:
            break
        if clock() >= deadline:
            return False
        sleep(0.25)
    if sys.platform == "win32":
        import ctypes
        user32 = ctypes.windll.user32
        user32.ShowWindow(ctypes.c_void_p(hwnd), 9 if user32.IsIconic(ctypes.c_void_p(hwnd)) else 5)  # RESTORE / SHOW
        # Новый процесс, запущенный кликом по ярлыку, вправе вывести окно вперёд (правила SetForegroundWindow).
        user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    return True


def text(root, key, **params):
    """Строка интерфейса по-русски или по-английски. Лаунчер лежит в корне установки отдельно от tracker/, поэтому
    словарь берём из своей папки (разработка) или из tracker/ текущей версии; язык — из profile/settings.json."""
    candidates = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")]
    try:
        with open(os.path.join(root, "state.json"), encoding="utf-8") as f:
            current = json.load(f).get("current")
        if current and version_key(current):
            candidates.append(os.path.join(root, "versions", current, "tracker", "i18n.py"))
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    try:
        with open(os.path.join(root, "profile", "settings.json"), encoding="utf-8") as f:
            setting = json.load(f).get("lang", "auto")
    except (OSError, ValueError, AttributeError, TypeError):
        setting = "auto"
    for path in candidates:
        if not os.path.isfile(path):
            continue
        try:
            spec = importlib.util.spec_from_file_location("dotaimprove_launcher_i18n", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.set_lang(module.resolve(setting))
            found = module.t(key, **params)
        except Exception:  # чужая или старая версия словаря — не повод не показать сообщение
            continue
        if found != key:
            return found
    return FALLBACK[key].format(**params)


def message_box(body, icon, box=None):
    """Сообщение поверх всех окон: без MB_TOPMOST оно пряталось под окнами, а лаунчер висел, ожидая нажатия."""
    if box is None:
        if sys.platform != "win32":
            return
        import ctypes
        box = ctypes.windll.user32.MessageBoxW
    box(0, body, "DotaImprove", icon | MB_TOPMOST | MB_SETFOREGROUND)


def main(argv=None, mutex=None, show=None, alert=None):
    argv = sys.argv[1:] if argv is None else argv
    root = os.path.dirname(os.path.abspath(sys.argv[0]))
    if "--root" in argv:
        root = argv[argv.index("--root") + 1]
    profile = os.path.join(root, "profile")
    log = os.path.join(profile, "logs", "launcher.log")
    env = dict(os.environ)
    for name in ("TRACKER_CONFIG", "TRACKER_DATA_DIR", "TRACKER_CACHE_DIR", "TRACKER_LOG_DIR", "TRACKER_CATALOG_DIR",
                 "DOTA_DATA"):
        env.pop(name, None)
    env.update(TRACKER_CACHE_DIR=os.path.join(profile, "cache"), TRACKER_LOG_DIR=os.path.dirname(log))
    if "--self-test" in argv:
        installed = load_state(root).get("current")
        if not installed:
            return 1
        cmd = command(root, installed, os.path.join(root, "runtime", "python.exe"))
        return subprocess.run([*cmd, "--test"], env=env, cwd=root).returncode
    alert = alert or message_box
    if not (mutex or acquire_mutex)():
        # Клиент уже работает: игрок кликнул ярлык, чтобы его увидеть, — поднимаем окно, а не молчим.
        if not (show or show_running)():
            alert(text(root, "launch.running"), 0x40)
        return 0
    result = run(root, log=log, spawn=logged_spawn(root, log, env))
    if result != "exit":
        alert(text(root, "launch.failed", log=log), 0x10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
