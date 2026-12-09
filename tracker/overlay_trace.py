"""Журнал оверлея: что пришло от игры, что оверлей показал и почему — чтобы разбирать сбой без взгляда на экран.

Оверлей пишет события строками JSON в logs/overlay-trace.jsonl (только на этом компьютере, никуда не отправляется):
  start    — запуск: версия, настройки, размер экрана
  gsi      — игра сменила фазу, матч, героя или набор разделов в пакете
  capture  — решение по съёмке полосы пиков и каждый снимок: получился ли, почему нет, что в каждом слоте
  frame    — текст, который оверлей вывел на экран (только при изменении)
  window   — окно оверлея показано или спрятано
  error    — ошибка в цикле оверлея
Снимков экрана в журнале нет. Файл не растёт больше 2 МБ: прошлый переезжает в overlay-trace.jsonl.1.

Чтение (человеку или ИИ-агенту), годится любой Python 3:
    python overlay_trace.py                  события за последние 15 минут и «сейчас на экране»
    python overlay_trace.py --minutes 60     за час;  --all — весь файл;  --json — сырые строки
    python overlay_trace.py --file путь      другой файл журнала
По умолчанию берётся журнал установленного клиента: %LOCALAPPDATA%\\DotaImprove\\profile\\logs\\overlay-trace.jsonl.
"""
import json
import os
import sys
import threading
import time

NAME = "overlay-trace.jsonl"
MAX_BYTES = 2 * 1024 * 1024
_lock = threading.Lock()
_path = None
_last = {}
_fh = None  # файл журнала держится открытым: open/close на каждую строку стоил ~0,45 мс (до 19 мс) в потоке окна


def configure(path):
    """Включить журнал в этот файл; None — выключить."""
    global _path
    with _lock:
        _close()
        _path = path
        _last.clear()


def enabled():
    return _path is not None


def _close():
    """Под _lock. Закрыть файл журнала, ошибки не важны."""
    global _fh
    fh, _fh = _fh, None
    if fh is not None:
        try:
            fh.close()
        except Exception:  # noqa: BLE001
            pass


def _open(path):
    """Под _lock. Открыть журнал на дозапись; если он больше MAX_BYTES — сначала переименовать в .1. В Windows
    открытый файл переименовать нельзя, поэтому ротация — только между закрытием и открытием. Не вышло (файл держит
    читатель) — пишем в тот же файл, попытка повторится со следующей строкой."""
    global _fh
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        if os.path.getsize(path) > MAX_BYTES:
            os.replace(path, path + ".1")
    except OSError:
        pass
    _fh = open(path, "a", encoding="utf-8")


def emit(kind, **fields):
    """Записать событие. Ошибки записи журнал глотает: он не должен мешать оверлею; после ошибки файл откроется
    заново со следующей строкой."""
    path = _path
    if path is None:
        return
    try:
        now = time.time()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)) + ".%03d" % (now % 1 * 1000)
        line = json.dumps({"t": stamp, "kind": kind, **fields}, ensure_ascii=False, separators=(",", ":"), default=str)
        with _lock:
            if path != _path:
                return  # журнал выключили или перенаправили, пока строка собиралась
            try:
                # размер — по самому открытому файлу (fstat): видны и чужие дозаписи
                if _fh is not None and os.fstat(_fh.fileno()).st_size > MAX_BYTES:
                    _close()
                if _fh is None:
                    _open(path)
                _fh.write(line + "\n")
                _fh.flush()
            except Exception:  # noqa: BLE001
                _close()
    except Exception:  # noqa: BLE001
        pass


def changed(kind, key, **fields):
    """Записать событие, только если его ключ отличается от прошлого события этого вида."""
    if _path is None or _last.get(kind) == key:
        return False
    _last[kind] = key
    emit(kind, **fields)
    return True


# ---------- чтение ----------
VERDICTS = {"ok": "распознан", "empty": "пусто", "dark": "тёмный, неуверенно", "far": "не похож ни на кого", "weak": "похож слабо, не принят",
            "close": "два героя слишком близко", "out": "вне снимка", "dup": "повтор героя, отброшен",
            "covered": "закрыт оверлеем (видно меньше 35 %)",
            "unlike": "видимая часть похожа, но весь слот — нет, не принят"}


def default_path():
    here = os.path.dirname(os.path.abspath(__file__))
    for folder in (os.environ.get("TRACKER_LOG_DIR"),
                   os.path.join(os.environ.get("LOCALAPPDATA") or "", "DotaImprove", "profile", "logs"),
                   os.path.join(os.path.dirname(here), ".cache")):
        if folder and os.path.exists(os.path.join(folder, NAME)):
            return os.path.join(folder, NAME)
    return os.path.join(os.environ.get("LOCALAPPDATA") or "", "DotaImprove", "profile", "logs", NAME)


def read(path, since=None):
    events = []
    for name in (path + ".1", path):
        try:
            with open(name, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and "t" in event and (since is None or event["t"] >= since):
                        events.append(event)
        except OSError:
            continue
    return events


def _slots(layout):
    out = []
    for side, slot, verdict, best, distance, margin, deviation, *rest in layout.get("slots", []):
        text = "%s%d %s" % ("R" if side == "radiant" else "D", slot + 1, VERDICTS.get(verdict, verdict))
        if rest and rest[0] is not None:
            text += " [видно %d %%]" % round(rest[0] * 100)
        if best and verdict not in ("empty", "out"):
            text += " (%s, расстояние %s, отрыв %s)" % (best, distance, margin)
        elif verdict == "empty":
            text += " (контраст %s)" % deviation
        out.append(text)
    return out


def describe(event):
    """Одно событие -> строки текста."""
    kind = event.get("kind")
    if kind == "start":
        return ["ЗАПУСК оверлея %s · экран %s · настройки %s" % (
            event.get("version"), event.get("screen"), json.dumps(event.get("settings"), ensure_ascii=False))]
    if kind == "gsi":
        return ["ИГРА: фаза %s · матч %s · герой %s · команда %s · время %s · врагов в пакете %s · разделы: %s" % (
            event.get("game_state"), event.get("match") or "—", event.get("hero") or "—", event.get("team") or "—",
            event.get("clock"), event.get("enemies_gsi"), ", ".join(event.get("sections") or []))]
    if kind == "capture" and "decision" in event:
        return ["СЪЁМКА ПИКОВ: %s%s" % (event["decision"], " · " + event["why"] if event.get("why") else "")]
    if kind == "capture":
        head = "СНИМОК %s/%s%s: " % (event.get("n"), event.get("limit"), " (перед горном)" if event.get("pregame") else "")
        if event.get("failed"):
            lines = [head + "НЕ ПОЛУЧИЛСЯ — " + event["failed"] + _method(event)]
            if event.get("window"):
                lines.append("    мешает окно: %s" % json.dumps(event["window"], ensure_ascii=False))
            return lines
        lines = [head + "полоса %s, окно Dota %s, эталонов %s, распознано %s%s%s" % (
            event.get("strip"), event.get("client"), event.get("references"),
            json.dumps(event.get("picks"), ensure_ascii=False), _method(event),
            " · сквозь прозрачные окна: " + ", ".join(event["through"]) if event.get("through") else "")]
        for layout in event.get("layouts", []):
            band = " · плашка оверлея в строках %s–%s" % tuple(layout["band"]) if layout.get("band") else ""
            lines.append("    раскладка «%s»%s: %s" % (layout.get("name"), band, "; ".join(_slots(layout))))
        return lines
    if kind == "frame":
        if not event.get("visible"):
            return ["ЭКРАН: оверлей спрятан"]
        return ["ЭКРАН:"] + ["    | " + line for line in event.get("lines", [])]
    if kind == "window":
        return ["ОКНО оверлея: %s" % event.get("state")]
    if kind == "error":
        return ["ОШИБКА %s: %s" % (event.get("where"), event.get("error"))]
    return [json.dumps(event, ensure_ascii=False)]


def _method(event):
    """Каким способом снят кадр и сколько это заняло; почему не вышло снять само окно."""
    text = ""
    if event.get("method"):
        text = " · способ: %s" % event["method"]
        if event.get("ms") is not None:
            text += ", %s мс" % event["ms"]
    if event.get("window_failed"):
        text += " · само окно не снялось: %s" % event["window_failed"]
        if event.get("window_ms") is not None:
            text += " (%s мс)" % event["window_ms"]
    return text


def now_block(events):
    """Сводка «что сейчас»: последняя фаза игры, последний кадр, последний снимок и последняя ошибка."""
    last = {}
    for event in events:
        kind = event.get("kind")
        if kind == "capture":
            kind = "capture-decision" if "decision" in event else "capture-shot"
        last[kind] = event
    lines = ["", "=== СЕЙЧАС (по последним событиям) ==="]
    for kind in ("gsi", "capture-decision", "capture-shot", "frame", "window", "error"):
        if kind in last:
            lines += ["[%s] %s" % (last[kind]["t"][11:19], text) if n == 0 else text
                      for n, text in enumerate(describe(last[kind]))]
    if len(lines) == 2:
        lines.append("событий нет: оверлей не запускался с включённым журналом или файл не тот")
    return lines


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Журнал оверлея DotaImprove: что было на экране и почему")
    ap.add_argument("--file", default=None, help="файл журнала (по умолчанию — установленного клиента)")
    ap.add_argument("--minutes", type=float, default=15, help="за сколько последних минут показать события")
    ap.add_argument("--all", action="store_true", help="весь журнал")
    ap.add_argument("--json", action="store_true", help="сырые строки JSON")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    path = args.file or default_path()
    since = None if args.all else time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - args.minutes * 60))
    events = read(path, since)
    if args.json:
        for event in events:
            print(json.dumps(event, ensure_ascii=False))
        return 0
    print("журнал: %s · событий: %d%s" % (path, len(events), "" if args.all else " за %g мин" % args.minutes))
    for event in events:
        text = describe(event)
        print("[%s] %s" % (event["t"][11:19], text[0]))
        for extra in text[1:]:
            print(extra)
    for line in now_block(read(path)):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
