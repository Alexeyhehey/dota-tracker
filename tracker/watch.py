"""Наблюдатель новых каток: заказывает разбор, обновляет данные и публикует их.
Запускается планировщиком каждые 10 минут через pythonw, без окон. Лог: .cache/watch.log

Новая катка публикуется сразу, без ждущего разбора (К/С/У, добивания, GPM, предметы, нетворс), и ещё раз —
когда OpenDota её разберёт (тайминги, источники золота, разобранные предметы).

python tracker/watch.py --after-game ID  — запускает оверлей в конце катки: ждёт, пока катка появится в OpenDota
(обычно 1–3 минуты), и сразу публикует её. Так катка на сайте через ~5 минут после игры, а не через 10–60."""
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
AFTER_GAME_STEP_SEC = 30   # как часто --after-game спрашивает OpenDota
AFTER_GAME_LIMIT_MIN = 20  # дольше не ждём: дальше катку подхватит плановый запуск
LOCK = os.path.join(ROOT, ".cache", "watch.lock")
LOCK_STALE_SEC = 15 * 60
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


class Lock:
    """Один публикующий процесс за раз: плановый запуск и --after-game не должны одновременно гонять git."""

    def __init__(self, wait_sec=300, sleep=time.sleep):
        self.wait_sec = wait_sec
        self.sleep = sleep

    def __enter__(self):
        os.makedirs(os.path.dirname(LOCK), exist_ok=True)
        deadline = time.time() + self.wait_sec
        while True:
            try:
                os.close(os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(LOCK) > LOCK_STALE_SEC:
                        os.remove(LOCK)  # упавший процесс оставил замок
                        continue
                except OSError:
                    continue
                if time.time() >= deadline:
                    raise RuntimeError("занято другим запуском наблюдателя")
                self.sleep(5)

    def __exit__(self, *exc):
        try:
            os.remove(LOCK)
        except OSError:
            pass


def discover(cfg, state, first_run, now):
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
            try:
                od.post("request/%d" % mid)
            except Exception as e:  # noqa: BLE001
                errors.append("request %d: %s" % (mid, e))
                continue
            state["pending"][str(mid)] = int(now)
            new.append(mid)
    state["last"] = last
    return new, errors


def find_ready(state, now):
    ready = []
    errors = []
    for key, ordered in state["pending"].items():
        try:
            detail = od.get("matches/%s" % key)
        except Exception as e:  # noqa: BLE001
            errors.append("matches %s: %s" % (key, e))
            continue
        if detail.get("version") or now - ordered > POLL_TIMEOUT_MIN * 60:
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
        checked(git("commit", "-m", "watch: катка " + ids_arg), "git commit")
        actions.append("commit " + ids_arg)
        push = git("push")
        if push.returncode:
            checked(git("pull", "--rebase", "--autostash"), "git pull после push")
            push = git("push")
        checked(push, "git push")
        actions.append("push")
    else:
        actions.append("изменений нет")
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
    new, errors = discover(cfg, state, first_run, now)
    save_state(state)
    ready, ready_errors = find_ready(state, now)
    errors.extend(ready_errors)
    actions = ["заказаны " + ",".join(map(str, new))] if new else []
    # Новые публикуем сразу (без разбора) и оставляем ждать разбора; готовые — окончательно.
    publish = sorted(set(new) | set(ready))
    if publish:
        try:
            with Lock():
                actions.extend(process_ready(publish))
            for mid in ready:
                state["pending"].pop(str(mid), None)
            save_state(state)
        except Exception as e:  # noqa: BLE001
            errors.append("обработка %s: %s" % (",".join(map(str, publish)), e))
    write_log(len(new), len(state["pending"]), actions, errors, bool(publish))


def appeared(cfg, match_id):
    """Есть ли катка в списке матчей игрока в OpenDota — по этому списку её подхватывает collect.py."""
    for player in cfg["players"]:
        rows = od.get("players/%d/matches?significant=0&limit=5" % player["account_id"])
        if any(row.get("match_id") == match_id for row in rows):
            return True
    return False


def after_game(match_id, sleep=time.sleep):
    """Конец катки: заказать её у OpenDota, дождаться появления и сразу опубликовать. Пишет итог в лог."""
    with open(CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)
    state, _ = load_state()
    prev_last = state["last"]
    # Плановый запуск не должен публиковать её второй раз, но после разбора — должен: держим в pending.
    state["last"] = max(state["last"], match_id)
    state["pending"].setdefault(str(match_id), int(time.time()))
    save_state(state)
    errors, actions = [], []
    started = time.time()
    requested = found = False
    while True:
        try:
            if not requested:
                od.post("request/%d" % match_id)  # Steam мог ещё не отдать катку — тогда повторим
                requested = True
            found = appeared(cfg, match_id)
        except Exception as e:  # noqa: BLE001
            errors = ["OpenDota: %s" % e]
        if found or time.time() - started > AFTER_GAME_LIMIT_MIN * 60:
            break
        sleep(AFTER_GAME_STEP_SEC)
    if found:
        errors = []
        try:
            with Lock(sleep=sleep):
                actions = process_ready([match_id])
            actions.insert(0, "после игры за %d с" % (time.time() - started))
        except Exception as e:  # noqa: BLE001
            errors.append("обработка %d: %s" % (match_id, e))
    else:
        errors.append("катка %d не появилась в OpenDota за %d мин (лобби с ботами туда не попадают)"
                      % (match_id, AFTER_GAME_LIMIT_MIN))
        state, _ = load_state()  # вернуть как было: если катка всё же появится, её найдёт плановый запуск
        state["pending"].pop(str(match_id), None)
        if state["last"] == match_id:
            state["last"] = prev_last
        save_state(state)
    write_log(0, len(load_state()[0]["pending"]), actions, errors, found)
    return found


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--after-game":
        after_game(int(sys.argv[2]))
    else:
        main()
