"""Наблюдатель новых каток: заказывает разбор и обновляет личные данные игрока в локальной копии docs/data.
Запускается планировщиком каждые 10 минут через pythonw, без окон. Лог: .cache/watch.log

Новая катка попадает в локальный снимок сразу, без ждущего разбора (К/С/У, добивания, GPM, предметы, нетворс), и ещё
раз — когда OpenDota её разберёт (тайминги, источники золота, разобранные предметы). В открытый репозиторий личные
файлы не публикуются (решение владельца 11.12.2026): см. publish.update_private.

python tracker/watch.py --after-game ID  — запускает оверлей в конце катки: ждёт, пока катка появится в OpenDota
(обычно 1–3 минуты), и сразу обновляет снимок. Так ступени оверлея готовы через ~5 минут после игры."""
import json
import os
import sys
import time
from contextlib import ExitStack, contextmanager

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_ai  # noqa: E402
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


def valid_id(key):
    try:
        mid = int(key)
        return mid > 0 and str(mid) == key
    except ValueError:
        return False


def _valid_state(state):
    if not isinstance(state, dict):
        return False
    last = state.get("last", 0)
    if isinstance(last, bool) or not isinstance(last, int) or last < 0:
        return False
    pending = state.get("pending", {})
    if not isinstance(pending, dict):
        return False
    seen = state.get("seen", {})
    return (isinstance(seen, dict)
            and all(isinstance(ids, list) and all(type(mid) is int and mid > 0 for mid in ids)
                    for ids in seen.values())
            and all(v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))
                    for k, v in pending.items() if valid_id(k)))


def read_state():
    """(состояние, проблема). Битый файл откладывается в watch.json.bad, наблюдатель начинает заново."""
    if not os.path.exists(STATE):
        return {"last": 0, "pending": {}}, None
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
        return {"last": 0, "pending": {}}, "файл состояния повреждён, начинаю заново, копия в watch.json.bad"
    state.setdefault("last", 0)
    state.setdefault("pending", {})
    return state, None


def save_state(state):
    save(STATE, state)


def recent_matches(cfg):
    recent, errors = {}, []
    for player in cfg["players"]:
        aid = player["account_id"]
        try:
            recent[str(aid)] = od.get("players/%d/recentMatches" % aid)
        except Exception as e:  # noqa: BLE001
            errors.append("recentMatches %d: %s" % (aid, e))
    return recent, errors


def discover(cfg, state, recent):
    # Старый last остаётся границей миграции и больше не продвигается.
    new = []
    seen = state.setdefault("seen", {})
    known = {mid for ids in seen.values() for mid in ids}
    for aid, rows in recent.items():
        first = aid not in seen and not state["last"]
        player_ids = set(seen.get(aid, []))
        for row in rows:
            mid = row["match_id"]
            key = str(mid)
            if (not first and mid > state["last"] and mid not in known
                    and key not in state["pending"] and str(row["hero_id"]) in cfg["heroes"]):
                state["pending"][key] = None
                new.append(mid)
            known.add(mid)
            player_ids.add(mid)
        seen[aid] = sorted(player_ids)[-100:]
    return new


def request_pending(pending, now):
    errors = []
    for key, ordered in pending.items():
        if ordered is not None:
            continue
        try:
            od.post("request/%s" % key)
        except Exception as e:  # noqa: BLE001
            errors.append("request %s: %s" % (key, e))
        else:
            pending[key] = int(now)
    return errors


def find_ready(pending, now):
    ready = []
    errors = []
    for key, ordered in pending.items():
        expired = ordered is not None and now - ordered >= POLL_TIMEOUT_MIN * 60
        try:
            parsed = od.get("matches/%s" % key).get("version")
        except Exception as e:  # noqa: BLE001
            errors.append("matches %s: %s" % (key, e))
            parsed = False
        if parsed or expired:
            ready.append(int(key))
    return ready, errors


def process_ready(ids):
    """Досбор каток: личный снимок обновляется только в локальной рабочей копии, в репозиторий не уходит."""
    ids_arg = ",".join(str(mid) for mid in ids)

    def generate(data):
        env = {**publish.child_env(), "DOTA_OD_CACHE": od.CACHE, "DOTA_DATA": str(data)}
        args = [sys.executable, "tracker/collect.py", "--refetch", ids_arg]
        result = publish.run(ROOT, args, 600, env=env)
        output = publish.checked(result, "collect")
        lines = output.splitlines()
        # Старый сборщик при пропуске возвращал ошибку; его успешный результат означает полный набор.
        done = ids
        if lines and lines[-1].startswith("refetched: "):
            done = json.loads(lines.pop().split(": ", 1)[1])
        return done, publish.summary("\n".join(lines), result.stderr)

    (done, summary), changed = publish.update_private(ROOT, generate)
    return set(done), ["collect " + ids_arg, summary, local_notice(changed)]


def local_notice(changed):
    return "локально обновлены: " + ", ".join(changed) if changed else "локальные данные без изменений"


def process_ai(actions, errors):
    try:
        summary, changed = publish.update_private(ROOT, lambda data: local_ai.generate(data, "3", 600),
                                                  local_ai.NAMES)
        actions.extend(["ai", summary, local_notice(changed)])
    except Exception as e:  # noqa: BLE001
        errors.append("разбор моделью: %s" % e)


def write_log(new_count, waiting, actions, errors, had_ready):
    if not new_count and not had_ready and not errors:
        return
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    clean = lambda s: " ".join(str(s).split())
    line = time.strftime("%Y-%m-%d %H:%M ") + "новых %d, ждут %d; %s" % (
        new_count, waiting, clean("; ".join(str(a) for a in actions if a) or "обработки не было"))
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
    recent, errors = recent_matches(cfg)
    with publish.update_lock(ROOT):
        state, problem = read_state()
        if problem:
            errors.insert(0, problem)
        new = discover(cfg, state, recent)
        save_state(state)
    pending = {}
    for key, ordered in state["pending"].items():
        if valid_id(key):
            pending[key] = ordered
        else:
            errors.append("некорректный ID в pending: %r" % key)

    now = time.time()
    errors.extend(request_pending(pending, now))
    ready, ready_errors = find_ready(pending, now)
    errors.extend(ready_errors)
    with publish.update_lock(ROOT):
        state, problem = read_state()
        if problem:
            errors.append(problem)
        queue = state["pending"]
        for key, ordered in pending.items():
            if ordered is not None and key in queue and queue[key] is None:
                queue[key] = ordered
        save_state(state)
        ids = sorted(mid for mid in set(new) | set(ready) if str(mid) in queue)

    actions = ["обнаружены " + ",".join(map(str, new))] if new else []
    if ids:
        try:
            done, notices = process_ready(ids)
            actions.extend(notices)
        except Exception as e:  # noqa: BLE001
            errors.append("обработка %s: %s" % (",".join(map(str, ids)), e))
        else:
            with publish.update_lock(ROOT):
                state, problem = read_state()
                if problem:
                    errors.append(problem)
                for mid in done.intersection(ready):
                    state["pending"].pop(str(mid), None)
                save_state(state)
            process_ai(actions, errors)
    write_log(len(new), len(state["pending"]), actions, errors, bool(ids))


def main():
    try:
        poll()
    except publish.Busy:
        return
    except Exception as exc:  # задача запускается без консоли
        try:
            write_log(0, 0, [], ["сбой: %s: %s" % (type(exc).__name__, exc)], False)
        except OSError:
            pass


@contextmanager
def after_game_lock(sleep):
    deadline = time.time() + LOCK_WAIT_SEC
    while True:
        with ExitStack() as stack:
            try:
                stack.enter_context(publish.update_lock(ROOT))
            except publish.Busy:
                if time.time() >= deadline:
                    raise
            else:
                yield
                return
        sleep(5)


def appeared(cfg, match_id):
    """Есть ли катка в списке матчей игрока в OpenDota — по этому списку её подхватывает collect.py."""
    for player in cfg["players"]:
        rows = od.get("players/%d/matches?significant=0&limit=5" % player["account_id"])
        if any(row.get("match_id") == match_id for row in rows):
            return True
    return False


def after_game(match_id, sleep=time.sleep):
    """Конец катки: заказать её у OpenDota, дождаться появления и сразу обновить снимок. Пишет итог в лог."""
    with open(CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)
    key = str(match_id)
    with after_game_lock(sleep):
        state, problem = read_state()
        if problem:
            save_state(state)
            write_log(0, 0, [], [problem], False)
        queued = key in state["pending"]
        ordered = state["pending"].get(key)
    errors, actions = [], []
    started = time.time()
    while True:
        if ordered is None:
            try:
                od.post("request/%d" % match_id)  # Steam мог ещё не отдать катку — тогда повторим
                ordered = int(time.time())
            except Exception as e:  # noqa: BLE001
                errors = ["OpenDota: %s" % e]
        try:
            found = appeared(cfg, match_id)
        except Exception as e:  # noqa: BLE001
            errors = ["OpenDota: %s" % e]
            found = False
        if found or time.time() - started > AFTER_GAME_LIMIT_MIN * 60:
            break
        sleep(AFTER_GAME_STEP_SEC)
    if found:
        if ordered is not None:
            errors = []
        try:
            with after_game_lock(sleep):
                state, problem = read_state()
                if problem:
                    errors.append(problem)
                pending = state["pending"]
                if queued and key not in pending and not problem:
                    return True  # плановый запуск уже закончил обработку
                if pending.get(key) is None:
                    pending[key] = ordered
                save_state(state)
            _, notices = process_ready([match_id])
            actions = ["после игры за %d с" % (time.time() - started), *notices]
            process_ai(actions, errors)
        except Exception as e:  # noqa: BLE001
            errors.append("обработка %d: %s" % (match_id, e))
    else:
        errors.append("катка %d не появилась в OpenDota за %d мин (лобби с ботами туда не попадают)"
                      % (match_id, AFTER_GAME_LIMIT_MIN))
    write_log(0, len(state["pending"]), actions, errors, found)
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
