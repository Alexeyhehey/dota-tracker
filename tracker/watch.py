"""Наблюдатель новых каток: заказывает разбор, обновляет данные и публикует их.
Запускается планировщиком каждые 10 минут через pythonw, без окон. Лог: .cache/watch.log

Новая катка публикуется сразу, без ждущего разбора (К/С/У, добивания, GPM, предметы, нетворс), и ещё раз —
когда OpenDota её разберёт (тайминги, источники золота, разобранные предметы).

python tracker/watch.py --after-game ID  — запускает оверлей в конце катки: ждёт, пока катка появится в OpenDota
(обычно 1–3 минуты), и сразу публикует её. Так катка на сайте через ~5 минут после игры, а не через 10–60."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import od  # noqa: E402
import publish  # noqa: E402
from collect import save  # noqa: E402

ROOT = od.ROOT
CONFIG = os.path.join(ROOT, "config.json")
STATE = os.path.join(ROOT, ".cache", "watch.json")
LOG = os.path.join(ROOT, ".cache", "watch.log")
POLL_TIMEOUT_MIN = 45
AFTER_GAME_STEP_SEC = 30   # как часто --after-game спрашивает OpenDota
AFTER_GAME_LIMIT_MIN = 20  # дольше не ждём: дальше катку подхватит плановый запуск
LOCK_WAIT_SEC = 300        # --after-game ждёт, пока плановый запуск отпустит update.lock


def _valid_state(state):
    if not isinstance(state, dict):
        return False
    last = state.get("last", 0)
    if isinstance(last, bool) or not isinstance(last, int) or last < 0:
        return False
    pending = state.get("pending", {})
    if not isinstance(pending, dict):
        return False
    return all(v is None or (isinstance(v, (int, float)) and not isinstance(v, bool)) for v in pending.values())


def read_state():
    """(состояние, первый запуск, проблема). Битый файл откладывается в watch.json.bad, наблюдатель начинает заново."""
    if not os.path.exists(STATE):
        return {"last": 0, "pending": {}}, True, None
    try:
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
        ok = _valid_state(state)
    except (ValueError, OSError):  # и UnicodeDecodeError
        ok = False
    if not ok:
        try:
            os.replace(STATE, STATE + ".bad")
        except OSError:
            pass
        return {"last": 0, "pending": {}}, True, "файл состояния повреждён, начинаю заново, копия в watch.json.bad"
    state.setdefault("last", 0)
    state.setdefault("pending", {})
    return state, False, None


def load_state():
    state, first_run, _ = read_state()
    return state, first_run


def save_state(state):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    save(STATE, state)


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
    def generate(checkout):
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "DOTA_OD_CACHE": od.CACHE}
        publish.checked(publish.run(checkout, [sys.executable, "tracker/collect.py", "--refetch", ids_arg], 600,
                                    env=env), "collect")
        actions = ["collect " + ids_arg]
        # С ключами — разбор моделью; без ключей ai.py только пишет ai_inputs.json для разбора на сайте.
        publish.checked(publish.run(checkout, [sys.executable, "tracker/ai.py", "--limit", "3"], 600,
                                    env=env), "ai")
        actions.append("ai" if os.environ.get("GROQ_API_KEY") or os.environ.get("GEMINI_API_KEY") else "ai_inputs")
        return actions

    actions = publish.publish(ROOT, ["docs/data"], "watch: катка " + ids_arg, generate)
    return actions + ["данные опубликованы"]


def write_log(new_count, waiting, actions, errors, had_ready):
    if not new_count and not had_ready and not errors:
        return
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    clean = lambda s: " ".join(str(s).split())
    line = time.strftime("%Y-%m-%d %H:%M ") + "новых %d, ждут %d; %s" % (
        new_count, waiting, clean("; ".join(map(str, actions)) or "обработки не было"))
    lines = [line]
    if errors:
        lines.append("ошибки: " + clean(" | ".join(map(str, errors)))[-1500:])
    with open(LOG, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if os.path.getsize(LOG) > 200_000:
        with open(LOG, encoding="utf-8") as f:
            tail = f.read()[-50_000:]
        with open(LOG, "w", encoding="utf-8") as f:
            f.write(tail)


def poll():
    with open(CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)
    state, first_run, problem = read_state()
    now = time.time()
    # last == 0 — мы ещё не знаем ни одной катки (например, --after-game начал с чистого состояния и ничего
    # не нашёл): только запоминаем последнюю, иначе все 20 недавних каток уйдут на повторный разбор.
    new, errors = discover(cfg, state, first_run or not state["last"])
    if problem:
        errors.insert(0, problem)
    save_state(state)
    errors.extend(request_pending(state, now))
    ready, ready_errors = find_ready(state, now)
    errors.extend(ready_errors)
    actions = ["обнаружены " + ",".join(map(str, new))] if new else []
    # Новые публикуем сразу (без разбора) и оставляем ждать разбора; готовые — окончательно.
    ids = sorted(set(new) | set(ready))
    if ids:
        try:
            actions.extend(process_ready(ids))
            for mid in ready:
                state["pending"].pop(str(mid), None)
            save_state(state)
        except Exception as e:  # noqa: BLE001
            errors.append("обработка %s: %s" % (",".join(map(str, ids)), e))
    write_log(len(new), len(state["pending"]), actions, errors, bool(ids))


def main():
    try:
        with publish.update_lock(ROOT):
            poll()
    except publish.Busy:
        return
    except Exception as exc:  # задача запускается без консоли
        try:
            write_log(0, 0, [], ["сбой: %s: %s" % (type(exc).__name__, exc)], False)
        except OSError:
            pass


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
    state, _, problem = read_state()
    if problem:
        write_log(0, 0, [], [problem], False)
    prev_last = state["last"]
    # Плановый запуск не должен публиковать её второй раз, но после разбора — должен: держим в pending.
    state["last"] = max(state["last"], match_id)
    state["pending"].setdefault(str(match_id), None)
    save_state(state)
    errors, actions = [], []
    started = time.time()
    requested = found = False
    while True:
        try:
            if not requested:
                od.post("request/%d" % match_id)  # Steam мог ещё не отдать катку — тогда повторим
                requested = True
                state, _ = load_state()
                if str(match_id) in state["pending"]:
                    state["pending"][str(match_id)] = int(time.time())
                    save_state(state)
            found = appeared(cfg, match_id)
        except Exception as e:  # noqa: BLE001
            errors = ["OpenDota: %s" % e]
        if found or time.time() - started > AFTER_GAME_LIMIT_MIN * 60:
            break
        sleep(AFTER_GAME_STEP_SEC)
    if found:
        errors = []
        deadline = time.time() + LOCK_WAIT_SEC
        while True:
            try:
                with publish.update_lock(ROOT):
                    actions = process_ready([match_id])
                actions.insert(0, "после игры за %d с" % (time.time() - started))
                break
            except publish.Busy:
                if time.time() >= deadline:
                    errors.append("обработка %d: занято плановым запуском" % match_id)
                    break
                sleep(5)
            except Exception as e:  # noqa: BLE001
                errors.append("обработка %d: %s" % (match_id, e))
                break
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


def cli(argv):
    if len(argv) == 2 and argv[0] == "--after-game":
        try:
            after_game(int(argv[1]))
        except Exception as exc:  # noqa: BLE001  # запуск без консоли: сбой должен попасть в лог
            try:
                write_log(0, 0, [], ["сбой after-game: %s: %s" % (type(exc).__name__, exc)], False)
            except OSError:
                pass
    else:
        main()


if __name__ == "__main__":
    cli(sys.argv[1:])
