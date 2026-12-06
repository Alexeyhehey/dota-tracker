"""Сериализация локальных обновлений и публикация данных поверх свежего upstream."""
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path


MODEL_KEYS = ("GROQ_API_KEY", "GEMINI_API_KEY")
AI_PATHS = ["docs/data/ai.json", "docs/data/ai_inputs.json"]


class Busy(RuntimeError):
    pass


@contextmanager
def update_lock(root):
    path = Path(root) / ".cache" / "update.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as file:
        file.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            acquire()
        except (BlockingIOError, PermissionError) as exc:
            raise Busy("обновление уже запущено") from exc
        except OSError as exc:
            if os.name == "nt" and exc.errno == 13:
                raise Busy("обновление уже запущено") from exc
            raise
        yield  # закрытие дескриптора снимает блокировку, в том числе при аварии процесса


def child_env():
    return {**{k: v for k, v in os.environ.items() if k not in MODEL_KEYS}, "PYTHONIOENCODING": "utf-8"}


def run(cwd, args, timeout=120, *, env=None):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=0x08000000 if os.name == "nt" else 0, timeout=timeout,
                          env=child_env() if env is None else env)


def checked(result, name):
    if result.returncode:
        out = ((result.stdout or "") + (result.stderr or "")).strip()
        raise RuntimeError("%s: %s" % (name, out[-500:] or "код %d" % result.returncode))
    return result.stdout.strip()


def summary(stdout, stderr):
    return " | ".join(" ".join(part.split())[:400] for part in (stdout, stderr) if part and part.strip())


def git(cwd, *args):
    return run(cwd, ["git", *args])


def sync_local(root, branch, head):
    try:
        with update_lock(root):
            if checked(git(root, "symbolic-ref", "--short", "HEAD"), "текущая ветка") != branch:
                raise RuntimeError("ветка изменилась")
            if checked(git(root, "status", "--porcelain"), "git status"):
                raise RuntimeError("есть рабочие изменения")
            checked(git(root, "merge", "--ff-only", head), "git merge --ff-only")
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        return "локальная копия не обновлена (%s)" % exc
    return "локальная копия обновлена"


def publish(root, paths, message, generate):
    """Собрать данные в отдельном checkout. Если upstream продвинулся, собрать их заново."""
    branch = checked(git(root, "symbolic-ref", "--short", "HEAD"), "текущая ветка")
    remote = checked(git(root, "config", "--get", f"branch.{branch}.remote"), "remote")
    ref = checked(git(root, "config", "--get", f"branch.{branch}.merge"), "upstream")
    if remote == "." or not ref.startswith("refs/heads/"):
        raise RuntimeError("для публикации нужна ветка с настроенным удалённым upstream")
    for _ in range(3):
        with tempfile.TemporaryDirectory(prefix="dota-publish-") as tmp:
            checkout = Path(tmp) / "checkout"
            checked(git(root, "worktree", "add", "--detach", str(checkout), "HEAD"), "git worktree add")
            notices = []
            try:
                # У каждой временной копии свой FETCH_HEAD; сеть и генерация идут без update.lock.
                checked(git(checkout, "fetch", remote, ref), "git fetch")
                base = checked(git(checkout, "rev-parse", "FETCH_HEAD"), "ревизия upstream")
                checked(git(checkout, "reset", "--hard", base), "checkout upstream")
                result = generate(checkout)
                checked(git(checkout, "add", "--", *paths), "git add")
                diff = git(checkout, "diff", "--cached", "--quiet", "--", *paths)
                head = base
                push = None
                if diff.returncode == 1:
                    checked(git(checkout, "commit", "--only", "-m", message, "--", *paths), "git commit")
                    head = checked(git(checkout, "rev-parse", "HEAD"), "ревизия данных")
                    push = git(checkout, "push", remote, f"HEAD:{ref}")
                if diff.returncode not in (0, 1):
                    checked(diff, "git diff")
                if push is None or push.returncode:
                    tip = checked(git(root, "ls-remote", "--exit-code", remote, ref), "проверка upstream").split()[0]
                    if tip != head:
                        if push is not None and tip == base:
                            checked(push, "git push")
                        continue
                notices.extend(["данные опубликованы" if push is not None else "данные уже опубликованы",
                                sync_local(root, branch, head)])
                return result, notices
            finally:
                cleanup = git(root, "worktree", "remove", "--force", str(checkout))
                if cleanup.returncode and notices:
                    notices.append("git worktree remove: " + summary(cleanup.stdout, cleanup.stderr))
                else:
                    checked(cleanup, "git worktree remove")
    raise RuntimeError("upstream изменился во время трёх попыток публикации")
