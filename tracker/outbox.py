"""Очередь неотправленных сообщений серверу (конец матча): переживает перезапуск и отсутствие сети.
Файл outbox.jsonl — по строке JSON на сообщение; старше TTL и сверх лимита размера сообщения отбрасываются."""
import json
import os
import sys
import time

try:  # как пакет (tracker.outbox) и как отдельный модуль в клиенте: класс Unlinked должен быть тем же самым
    from . import account
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import account

TTL = 48 * 3600
MAX_BYTES = 1024 * 1024


def read(path, now, ttl=TTL):
    """Сообщения из файла, ещё не просроченные; битые строки пропускаются."""
    items = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and isinstance(item.get("t"), (int, float)) and now - item["t"] < ttl:
                    items.append(item)
    except OSError:
        pass
    return items


def write(path, items, max_bytes=MAX_BYTES):
    """Атомарно пишет очередь; при превышении лимита отбрасывает самые старые."""
    lines = [json.dumps(i, ensure_ascii=False) + "\n" for i in items]
    while lines and sum(len(x.encode()) for x in lines) > max_bytes:
        lines.pop(0)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)
    os.replace(path + ".tmp", path)


def add(path, api_path, body, now=None, key=None):
    """Кладёт сообщение в очередь. key — для сообщений, которые нельзя слать дважды (например, id матча)."""
    now = time.time() if now is None else now
    items = read(path, now)
    if key is not None and any(i.get("key") == key for i in items):
        return False
    items.append({"t": now, "path": api_path, "body": body, "key": key})
    write(path, items)
    return True


def flush(path, send, now=None, drop=()):
    """Отправляет очередь по порядку: send(путь, тело). Сбой сети — остаток ждёт следующего раза;
    сервер не признал устройство (account.Unlinked) — остаток тоже ждёт, до новой привязки.
    Исключения из drop (например, account.Rejected для статистики) выбрасывают одно сообщение и идут дальше.
    Возвращает число ушедших из очереди."""
    now = time.time() if now is None else now
    items = read(path, now)
    sent = 0
    try:
        for item in items:
            try:
                send(item["path"], item["body"])
            except drop:
                pass  # сервер отверг навсегда: повтор не поможет
            sent += 1
    except (OSError, account.Unlinked):
        pass
    if sent or len(items) != _count(path):
        write(path, items[sent:])
    return sent


def _count(path):
    try:
        with open(path, encoding="utf-8") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def match_end(path, base_url, token_path, match_id, version, now=None, call=account.call):
    """Конец матча: в очередь (один раз на матч) и сразу попытка отправить всё накопленное."""
    now = time.time() if now is None else now
    add(path, "/api/v1/client/match_end",
        {"match_id": match_id, "ended_at": int(now), "client_version": version}, now, key="match:%s" % match_id)
    return flush(path, lambda api_path, body: call(base_url, token_path, api_path, body), now,
                 drop=(account.Rejected,))
