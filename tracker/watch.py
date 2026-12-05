"""Наблюдатель новых каток: заказывает разбор, обновляет данные и публикует их.
Запускается планировщиком каждые 10 минут через pythonw, без окон. Лог: .cache/watch.log"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import od  # noqa: E402

ROOT = od.ROOT
CONFIG = os.path.join(ROOT, "config.json")
STATE = os.path.join(ROOT, ".cache", "watch.json")
LOG = os.path.join(ROOT, ".cache", "watch.log")
POLL_TIMEOUT_MIN = 45
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def run(cmd, timeout):
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", creationflags=NO_WINDOW, timeout=timeout)


def git(*args):
    return run(["git"] + list(args), 120)


def checked(result, name):
    if result.returncode:
        out = ((result.stdout or "") + (result.stderr or "")).strip()
        raise RuntimeError("%s: %s" % (name, out[-500:] or "код %d" % result.returncode))
    return result


def load_state():
    if not os.path.exists(STATE):
        return {"last": 0, "pending": {}}, True
    with open(STATE, encoding="utf-8") as f:
        state = json.load(f)
    state.setdefault("last", 0)
    state.setdefault("pending", {})
    return state, False


def save_state(state):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, STATE)


def discover(cfg, state, first_run):
    old_last = state["last"]
    last = old_last
    new = []
    errors = []
    for player in cfg["players"]:
        aid = player["account_id"]
        try:
            rows = od.get("players/%d/recentMatches" % aid)
        except Exception as e:  # noqa: BLE001
            errors.append("recentMatches %d: %s" % (aid, e))
            continue
        for row in rows:
            mid = row["match_id"]
            last = max(last, mid)
            if first_run or mid <= old_last or str(mid) in state["pending"]:
                continue
            if str(row["hero_id"]) not in cfg["heroes"]:
                continue
            state["pending"][str(mid)] = None
            new.append(mid)
    state["last"] = last
    return new, errors


def request_pending(state, now):
    errors = []
    for key, ordered in state["pending"].items():
        if ordered is not None:
            continue
        try:
            od.post("request/%s" % key)
        except Exception as e:  # noqa: BLE001
            errors.append("request %s: %s" % (key, e))
        else:
            state["pending"][key] = int(now)
            save_state(state)
    return errors


def find_ready(state, now):
    ready = []
    errors = []
    for key, ordered in state["pending"].items():
        try:
            detail = od.get("matches/%s" % key)
        except Exception as e:  # noqa: BLE001
            errors.append("matches %s: %s" % (key, e))
            continue
        if detail.get("version") or (ordered is not None and now - ordered > POLL_TIMEOUT_MIN * 60):
            ready.append(int(key))
    return sorted(ready), errors


def process_ready(ids):
    ids_arg = ",".join(str(mid) for mid in ids)
    actions = []
    checked(git("pull", "--rebase", "--autostash"), "git pull")
    checked(run([sys.executable, "tracker/collect.py", "--refetch", ids_arg], 600), "collect")
    actions.append("collect " + ids_arg)
    if os.environ.get("GROQ_API_KEY") or os.environ.get("GEMINI_API_KEY"):
        checked(run([sys.executable, "tracker/ai.py", "--limit", "3"], 600), "ai")
        actions.append("ai")
    checked(git("add", "docs/data"), "git add")
    diff = git("diff", "--cached", "--quiet", "--", "docs/data")
    if diff.returncode not in (0, 1):
        checked(diff, "git diff")
    if diff.returncode == 1:
        checked(git("commit", "--only", "-m", "watch: катка " + ids_arg, "--", "docs/data"), "git commit")
        actions.append("commit " + ids_arg)
    else:
        actions.append("изменений нет")
    # При прошлом неудачном push рабочие файлы уже могут совпадать с локальным коммитом.
    push = git("push")
    if push.returncode:
        checked(git("pull", "--rebase", "--autostash"), "git pull после push")
        push = git("push")
    checked(push, "git push")
    actions.append("push")
    return actions


def write_log(new_count, waiting, actions, errors, had_ready):
    if not new_count and not had_ready and not errors:
        return
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    clean = lambda s: " ".join(str(s).split())
    line = time.strftime("%Y-%m-%d %H:%M ") + "новых %d, ждут %d; %s" % (
        new_count, waiting, clean("; ".join(actions) or "обработки не было"))
    lines = [line]
    if errors:
        lines.append("ошибки: " + clean(" | ".join(errors))[-1500:])
    with open(LOG, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if os.path.getsize(LOG) > 200_000:
        with open(LOG, encoding="utf-8") as f:
            tail = f.read()[-50_000:]
        with open(LOG, "w", encoding="utf-8") as f:
            f.write(tail)


def main():
    with open(CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)
    state, first_run = load_state()
    now = time.time()
    new, errors = discover(cfg, state, first_run)
    save_state(state)
    errors.extend(request_pending(state, now))
    ready, ready_errors = find_ready(state, now)
    errors.extend(ready_errors)
    actions = ["обнаружены " + ",".join(map(str, new))] if new else []
    if ready:
        try:
            actions.extend(process_ready(ready))
            for mid in ready:
                state["pending"].pop(str(mid), None)
            save_state(state)
        except Exception as e:  # noqa: BLE001
            errors.append("обработка %s: %s" % (",".join(map(str, ready)), e))
    write_log(len(new), len(state["pending"]), actions, errors, bool(ready))


if __name__ == "__main__":
    main()
