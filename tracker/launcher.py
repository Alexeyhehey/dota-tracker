"""Лаунчер-сторож: выбирает версию приложения, запускает её дочерним процессом и откатывает при падениях.
Состояние — state.json в каталоге установки (root): current, previous, pending, bad, max_seq, install_id, crashes.
Код выхода 75 приложения значит «перезапусти меня в новую версию»; 0 — пользователь закрыл окно.
Отметка здоровья — файл versions/<v>/.healthy: её создаёт само приложение (mark_healthy), когда окно живёт 60 с."""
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
_mutex = None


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


def main(argv=None, mutex=None):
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
    if not (mutex or acquire_mutex)():
        return 0
    result = run(root, log=log, spawn=logged_spawn(root, log, env))
    if result != "exit" and sys.platform == "win32":
        import ctypes
        text = f"Не удалось запустить приложение. Подробности: {log}"
        ctypes.windll.user32.MessageBoxW(0, text, "DotaImprove", 0x10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
