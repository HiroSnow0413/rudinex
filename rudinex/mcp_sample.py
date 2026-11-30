"""見本の MCP サーバー：今日の日付（today）と、さいころ（dice）の2つの道具を持っています。

MCP のサーバーは、標準入力から1行ずつ JSON を読み、標準出力に1行ずつ JSON を書くだけのプログラムです。
どの AI のアプリからでもつなげます。この1つのファイルで動き、ネットにはつなぎません。

  要求：{"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
  答え：{"jsonrpc": "2.0", "id": 1, "result": {"tools": [...]}}

改造のヒント：このファイルを別のフォルダに写し、TOOLS と run() に道具を1つ足して、Rudinex につないでみよう。
"""

import json
import random
import sys
from datetime import date

MODERN = "2026-07-28"  # 新しい版。要求の1つ1つに、版が書いてある
LEGACY = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]  # 古い版。はじめに initialize が来る

# 道具の説明書。AI は、この name と description と inputSchema を読んで、使うかどうかを決めます。
TOOLS = [
    {
        "name": "today",
        "description": "今日の日付と曜日を返す。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "dice",
        "description": "さいころを振って、出た目と合計を返す。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "count": {"type": "integer", "description": "振る個数（1〜20）。省略すると 1 個。"},
                "sides": {"type": "integer", "description": "面の数（2〜100）。省略すると 6 面。"},
            },
        },
    },
]


def run(name: str, args: dict) -> str:
    """道具を動かして、結果の文を返す。"""
    if name == "today":
        d = date.today()
        return f"{d.year}年{d.month}月{d.day}日（{'月火水木金土日'[d.weekday()]}曜日）"
    count, sides = int(args.get("count", 1)), int(args.get("sides", 6))
    if not 1 <= count <= 20 or not 2 <= sides <= 100:
        raise ValueError("個数は 1〜20、面の数は 2〜100 にしてください。")
    rolled = [random.randint(1, sides) for _ in range(count)]
    return f"出た目：{'、'.join(map(str, rolled))}（合計 {sum(rolled)}）"


def answer(method: str, params: dict) -> dict:
    """要求に答える。"""
    if method == "server/discover":  # 新しい版のあいさつ
        return {"resultType": "complete", "supportedVersions": [MODERN, *LEGACY], "capabilities": {"tools": {}}, "ttlMs": 0, "cacheScope": "private"}
    if method == "initialize":  # 古い版のあいさつ
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in LEGACY else LEGACY[0], "capabilities": {"tools": {}},
                "serverInfo": {"name": "rudinex-sample", "version": "1.0.0"}}
    if method == "tools/list":
        return {"resultType": "complete", "tools": TOOLS, "ttlMs": 0, "cacheScope": "private"}
    if method == "tools/call" and params.get("name") in [t["name"] for t in TOOLS]:
        try:
            text, failed = run(params["name"], params.get("arguments") or {}), False
        except (ValueError, TypeError) as e:  # 道具の失敗は、エラーではなく「失敗した結果」として返す（AI が読んで、言い直せる）
            text, failed = str(e), True
        return {"resultType": "complete", "content": [{"type": "text", "text": text}], "isError": failed}
    raise LookupError(method)


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:  # 標準入力が閉じたら終わる
        request = json.loads(line)
        if "id" not in request:  # 知らせ（答えなくてよい）
            continue
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        try:
            reply["result"] = answer(request["method"], request.get("params") or {})
        except LookupError:
            reply["error"] = {"code": -32601, "message": f"{request['method']} という要求か、その道具はありません。"}
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
