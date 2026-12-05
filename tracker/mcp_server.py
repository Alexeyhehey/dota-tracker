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
import draft  # noqa: E402

PROTOCOL_VERSION = "2025-06-18"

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
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True},
     "description": "Забрать новые катки из OpenDota, пересчитать флаги и разобрать до 5 новых каток моделью. Долго (тайм-аут 10 минут); пишет локальные данные трекера.",
     "inputSchema": {"type": "object", "properties": {}}},
]
for tool in TOOLS:
    tool["inputSchema"]["additionalProperties"] = False
    tool.setdefault("annotations", {"readOnlyHint": True, "openWorldHint": False})


def run_tool(name, arguments):
    tool = next((tool for tool in TOOLS if tool["name"] == name), None)
    if tool is None:
        raise ValueError("неизвестный инструмент")
    schema = tool["inputSchema"]
    props = schema["properties"]
    if (not isinstance(arguments, dict) or set(arguments) - props.keys()
            or any(key not in arguments for key in schema.get("required", []))):
        raise ValueError("аргументы не соответствуют схеме инструмента")
    types = {"integer": int, "string": str}
    for key, value in arguments.items():
        if type(value) is not types[props[key]["type"]]:
            raise ValueError("неверный тип аргумента " + key)

    if name == "dota_refresh":
        r = subprocess.run([sys.executable, os.path.join(HERE, "dota.py"), "refresh"], capture_output=True,
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"}, text=True, encoding="utf-8",
                           timeout=600, cwd=os.path.dirname(HERE))
        if r.returncode:
            detail = (r.stderr or r.stdout).strip()[-800:]
            raise RuntimeError(detail or ("обновление завершилось с кодом %d" % r.returncode))
        return r.stdout[-3000:].strip()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        if name == "dota_draft":
            data = draft.current_data(draft.load_draft())
            advice = draft.advice_for_queries(arguments["enemies"].split(), arguments.get("hero"), data)
            draft.print_advice(advice, data)
        elif name == "dota_brief":
            dota.brief(arguments.get("hero_id"))
        elif name == "dota_hero":
            dota.hero(arguments["hero_id"])
        elif name == "dota_match":
            dota.match(arguments["match_id"])
    return buf.getvalue().strip() or "нет данных"


def reply(mid, result=None, *, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    msg.update({"error": error} if error is not None else {"result": result})
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def dispatch(req):
    if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
        reply(None, error={"code": -32600, "message": "invalid request"})
        return
    if "id" not in req:  # уведомления не требуют ответа
        return
    mid, method, params = req["id"], req["method"], req.get("params", {})
    if type(mid) not in (str, int):
        reply(None, error={"code": -32600, "message": "invalid request id"})
        return
    if not isinstance(params, dict):
        reply(mid, error={"code": -32602, "message": "invalid params"})
        return
    if method == "initialize":
        if not isinstance(params.get("protocolVersion"), str):
            reply(mid, error={"code": -32602, "message": "protocolVersion required"})
            return
        reply(mid, {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                    "serverInfo": {"name": "dota-tracker", "version": "1.0"}})
    elif method == "tools/list":
        reply(mid, {"tools": TOOLS})
    elif method == "tools/call":
        try:
            text = run_tool(params.get("name"), params.get("arguments", {}))
            err = False
        except Exception as exc:  # сбой инструмента не прерывает сессию MCP
            text, err = str(exc), True
        reply(mid, {"content": [{"type": "text", "text": text}], "isError": err})
    elif method == "ping":
        reply(mid, {})
    else:
        reply(mid, error={"code": -32601, "message": "method not found"})


def main():
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except (ValueError, RecursionError):
            reply(None, error={"code": -32700, "message": "parse error"})
            continue
        dispatch(req)


if __name__ == "__main__":
    main()
