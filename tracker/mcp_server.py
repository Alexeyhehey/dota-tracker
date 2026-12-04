"""MCP-сервер трекера (stdio, без зависимостей) — тонкая обёртка над dota.py.

Ответы — короткий текст из готовых JSON в docs/data: несколько строк вместо сотен килобайт данных.
Подключение: claude mcp add -s user dota -- python C:/dev/dota-tracker/tracker/mcp_server.py
"""
import contextlib
import io
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dota  # noqa: E402

HEROES = "67 Spectre, 8 Juggernaut, 104 Legion Commander, 44 Phantom Assassin"
TOOLS = [
    {"name": "dota_brief",
     "description": "Сводка игрока Dota 2: оценка MMR и путь до 4000, по героям GPM/крипы/смерти за последние 10 игр и выполнение целей, последние 5 каток с флагами правил и главной учебной целью. Герои: " + HEROES,
     "inputSchema": {"type": "object", "properties": {"hero_id": {"type": "integer", "description": "Только этот герой"}}}},
    {"name": "dota_hero",
     "description": "Перед каткой на герое: цели (сейчас / цель: лучшая четверть профи / медиана профи), предметы с винрейтом и средней минутой, самые тяжёлые враги. Герои: " + HEROES,
     "inputSchema": {"type": "object", "properties": {"hero_id": {"type": "integer"}}, "required": ["hero_id"]}},
    {"name": "dota_match",
     "description": "Одна катка: флаги жёстких правил и разборы моделью A/B с оценкой проверки.",
     "inputSchema": {"type": "object", "properties": {"match_id": {"type": "integer"}}, "required": ["match_id"]}},
    {"name": "dota_draft",
     "description": "Драфт: против этих вражеских героев — кого из моих брать (рейтинг), кто опасен (мои игры и профи), что собирать и советы. Имена по-английски, можно префикс или прозвище (pa, cm, lc, wr, am, sf).",
     "inputSchema": {"type": "object", "properties": {"enemies": {"type": "string", "description": "До 5 имён через пробел, например: mars kunkka cm axe lion"},
                                                      "hero": {"type": "string", "description": "Свой герой, если уже выбран (spectre, jugg, lc, pa)"}},
                     "required": ["enemies"]}},
    {"name": "dota_refresh",
     "description": "Забрать новые катки из OpenDota, пересчитать флаги и разобрать до 5 новых каток моделью. Долго (до 3 мин); нужно только после свежих игр.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def run_tool(name, a):
    if name == "dota_refresh":
        r = subprocess.run([sys.executable, os.path.join(HERE, "dota.py"), "refresh"], capture_output=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                           text=True, encoding="utf-8", timeout=600, cwd=os.path.dirname(HERE))
        return (r.stdout[-3000:] + ("\n" + r.stderr[-800:] if r.returncode else "")).strip()
    buf = io.StringIO()
    if name == "dota_draft":
        import draft
        argv = a["enemies"].split()[:5] + (["--hero", a["hero"]] if a.get("hero") else [])
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                draft.main(argv)
        except SystemExit:
            pass
        return buf.getvalue().strip() or "нет данных"
    with contextlib.redirect_stdout(buf):
        if name == "dota_brief":
            dota.brief(a.get("hero_id"))
        elif name == "dota_hero":
            dota.hero(a["hero_id"])
        elif name == "dota_match":
            dota.match(a["match_id"])
        else:
            raise ValueError("нет инструмента " + name)
    return buf.getvalue().strip() or "нет данных"


def reply(mid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    msg.update({"error": error} if error else {"result": result})
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except ValueError:
            continue
        mid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        if mid is None:  # уведомления (initialized и т. п.)
            continue
        if method == "initialize":
            reply(mid, {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                        "capabilities": {"tools": {}}, "serverInfo": {"name": "dota-tracker", "version": "1.0"}})
        elif method == "tools/list":
            reply(mid, {"tools": TOOLS})
        elif method == "tools/call":
            try:
                text, err = run_tool(params.get("name"), params.get("arguments") or {}), False
            except Exception as e:  # ошибка инструмента — текстом, а не падением сервера
                text, err = "%s: %s" % (type(e).__name__, e), True
            reply(mid, {"content": [{"type": "text", "text": text}], "isError": err})
        elif method == "ping":
            reply(mid, {})
        else:
            reply(mid, error={"code": -32601, "message": "method not found: %s" % method})


if __name__ == "__main__":
    main()
