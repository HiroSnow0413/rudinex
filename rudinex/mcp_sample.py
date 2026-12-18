"""Sample MCP server: it has two tools, today (the date) and dice.

An MCP server is just a program that reads one JSON per line from standard input and writes one JSON per line to standard output.
Any AI app can connect to it. It runs from this one file and does not use the network.

  Request: {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
  Reply:   {"jsonrpc": "2.0", "id": 1, "result": {"tools": [...]}}

Hint for hacking: copy this file to another folder, add one tool to TOOLS and run(), and connect it to Rudinex.
"""

import json
import os
import random
import sys
from datetime import date

MODERN = "2026-07-28"  # the new version: every request states the version
LEGACY = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]  # the old versions: initialize comes first
EN = os.environ.get("RUDINEX_LANG") == "en"  # Rudinex passes its language when it starts this server


def t(ja: str, en: str) -> str:
    return en if EN else ja


# The tools' manual. The AI reads this name, description and inputSchema to decide whether to use a tool.
TOOLS = [
    {
        "name": "today",
        "description": t("今日の日付と曜日を返す。", "Returns today's date and day of the week."),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "dice",
        "description": t("さいころを振って、出た目と合計を返す。", "Rolls dice and returns the numbers and their total."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "count": {"type": "integer", "description": t("振る個数（1〜20）。省略すると 1 個。", "How many dice (1 to 20). 1 if left out.")},
                "sides": {"type": "integer", "description": t("面の数（2〜100）。省略すると 6 面。", "Sides per die (2 to 100). 6 if left out.")},
            },
        },
    },
]


def run(name: str, args: dict) -> str:
    """Run a tool and return the result as text."""
    if name == "today":
        d = date.today()
        return t(f"{d.year}年{d.month}月{d.day}日（{'月火水木金土日'[d.weekday()]}曜日）", f"{d:%A, %B} {d.day}, {d.year}")
    count, sides = int(args.get("count", 1)), int(args.get("sides", 6))
    if not 1 <= count <= 20 or not 2 <= sides <= 100:
        raise ValueError(t("個数は 1〜20、面の数は 2〜100 にしてください。", "Use 1 to 20 dice with 2 to 100 sides."))
    rolled = [random.randint(1, sides) for _ in range(count)]
    return t(f"出た目：{'、'.join(map(str, rolled))}（合計 {sum(rolled)}）", f"Rolled: {', '.join(map(str, rolled))} (total {sum(rolled)})")


def answer(method: str, params: dict) -> dict:
    """Answer a request."""
    if method == "server/discover":  # greeting of the new version
        return {"resultType": "complete", "supportedVersions": [MODERN, *LEGACY], "capabilities": {"tools": {}}, "ttlMs": 0, "cacheScope": "private"}
    if method == "initialize":  # greeting of the old versions
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in LEGACY else LEGACY[0], "capabilities": {"tools": {}},
                "serverInfo": {"name": "rudinex-sample", "version": "1.0.0"}}
    if method == "tools/list":
        return {"resultType": "complete", "tools": TOOLS, "ttlMs": 0, "cacheScope": "private"}
    if method == "tools/call" and params.get("name") in [t["name"] for t in TOOLS]:
        try:
            text, failed = run(params["name"], params.get("arguments") or {}), False
        except (ValueError, TypeError) as e:  # A tool failure is returned as a failed result, not as an error (so the AI can read it and try again)
            text, failed = str(e), True
        return {"resultType": "complete", "content": [{"type": "text", "text": text}], "isError": failed}
    raise LookupError(method)


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:  # stop when standard input closes
        request = json.loads(line)
        if "id" not in request:  # a notification (no reply needed)
            continue
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        try:
            reply["result"] = answer(request["method"], request.get("params") or {})
        except LookupError:
            reply["error"] = {"code": -32601, "message": t(f"{request['method']} という要求か、そのツールはありません。",
                                                           f"There is no request or tool called {request['method']}.")}
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
