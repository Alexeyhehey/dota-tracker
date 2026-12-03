"""Разбор моделью на ПК Алекса (ключи моделей есть только здесь): pull → ai.py → commit → push.
Запускается задачей планировщика DotaTrackerAI через pythonw, без окон. Лог: .cache/local_ai.log"""
import io
import os
import subprocess
import sys
import time
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NO_WINDOW = 0x08000000
LOG = os.path.join(ROOT, ".cache", "local_ai.log")


def git(*args):
    r = subprocess.run(("git",) + args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW)
    return r.returncode, (r.stdout + r.stderr).strip()


def main():
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    buf = io.StringIO()
    lines = [time.strftime("%Y-%m-%d %H:%M ") + "pull: %s" % git("pull", "--rebase", "--autostash")[1][-200:]]
    sys.path.insert(0, os.path.join(ROOT, "tracker"))
    sys.argv = ["ai.py", "--limit", "10"]
    try:
        import ai
        with redirect_stdout(buf), redirect_stderr(buf):
            ai.main()
    except Exception as e:  # noqa: BLE001
        buf.write("ошибка ai: %s\n" % e)
    lines.append(buf.getvalue().strip()[-1500:])
    if git("diff", "--quiet", "--", "docs/data/ai.json")[0]:
        git("add", "docs/data/ai.json")
        git("commit", "-m", "ai: разбор каток")
        code, out = git("push")
        if code:
            git("pull", "--rebase", "--autostash")
            code, out = git("push")
        lines.append("push: %s %s" % (code, out[-200:]))
    with open(LOG, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if os.path.getsize(LOG) > 200_000:
        with open(LOG, encoding="utf-8") as f:
            tail = f.read()[-50_000:]
        with open(LOG, "w", encoding="utf-8") as f:
            f.write(tail)


if __name__ == "__main__":
    main()
