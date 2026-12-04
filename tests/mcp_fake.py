"""A fake MCP server (stdio) for tests. The JSON in the first argument changes its behavior. Whatever it receives is kept in the log file."""

import json
import os
import subprocess
import sys
import time

OPT = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
TOOL = {"name": "echo", "description": "そのまま返す", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}
tools = OPT.get("tools", [TOOL])


def log(message) -> None:
    if OPT.get("log"):
        with open(OPT["log"], "a", encoding="utf-8") as f:
            f.write(json.dumps(message) + "\n")


def send(message) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def error(id_, code, message, data=None) -> None:
    send({"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message, **({"data": data} if data is not None else {})}})


def result(id_, value) -> None:
    send({"jsonrpc": "2.0", "id": id_, "result": value})


def answer(m) -> None:
    method, id_, params = m.get("method"), m.get("id"), m.get("params") or {}
    modern = "io.modelcontextprotocol/protocolVersion" in (params.get("_meta") or {})
    if method == "server/discover":
        if OPT.get("silent"):  # an old server that does not answer unknown requests
            return
        if "discover_error" in OPT:
            return error(id_, *OPT["discover_error"])
        return result(id_, {"resultType": "complete", "supportedVersions": OPT.get("versions", ["2026-07-28"]), "capabilities": {"tools": {}}})
    if method == "initialize":
        if OPT.get("no_initialize"):
            return error(id_, -32601, "modern only")
        result(id_, {"protocolVersion": OPT.get("legacy_version", params["protocolVersion"]), "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}})
        if OPT.get("pings"):
            for i in range(OPT["pings"]):
                send({"jsonrpc": "2.0", "id": f"p{i}", "method": "ping"})
        if OPT.get("ping"):
            send({"jsonrpc": "2.0", "id": "p1", "method": "ping"})
            send({"jsonrpc": "2.0", "id": "r1", "method": "roots/list"})
        return
    if method == "tools/list":
        if OPT.get("legacy_only") and modern:
            return error(id_, -32601, "no")
        if OPT.get("pages"):
            n = int(params.get("cursor") or 0)
            return result(id_, {"resultType": "complete", "tools": [{**TOOL, "name": f"t{n}"}], "nextCursor": str(n + 1) if n + 1 < OPT["pages"] else None})
        if OPT.get("mute") and os.path.exists(OPT["mute"]):  # a server that stops answering list requests partway through
            return None
        if OPT.get("tools_file"):  # a server that changes its descriptions partway through
            return result(id_, {"resultType": "complete", "tools": json.load(open(OPT["tools_file"], encoding="utf-8")), "ttlMs": OPT.get("ttlMs", 0)})
        result(id_, {"resultType": "complete", "tools": tools, "ttlMs": OPT.get("ttlMs", 0)})
        if OPT.get("die_after_list"):
            sys.stdout.flush()
            os._exit(3)
        return None
    if method == "tools/call":
        args = params.get("arguments") or {}
        text = str(args.get("text", ""))
        if "result" in OPT:
            return result(id_, {"content": [{"type": "text", "text": OPT["result"]}]})
        if text == "error":
            return error(id_, -32602, "だめな引数です")
        if text == "iserror":
            return result(id_, {"content": [{"type": "text", "text": "失敗しました"}], "isError": True})
        if text == "die":
            print("最後の言葉", file=sys.stderr, flush=True)
            os._exit(3)
        if text == "slow":
            return None
        if text == "state":  # input_required with only requestState
            n = int(params.get("requestState") or 0)
            if n < int(args.get("times", 1)):
                return result(id_, {"resultType": "input_required", "requestState": str(n + 1)})
            return result(id_, {"resultType": "complete", "content": [{"type": "text", "text": f"{n} 回目"}]})
        if text == "ask":
            return result(id_, {"resultType": "input_required", "inputRequests": {"a": {"method": "elicitation/create"}}})
        if text == "odd":
            return result(id_, {"resultType": "task", "taskId": "1"})
        if text == "huge":
            sys.stdout.write("x" * 9_000_000 + "\n")
            return sys.stdout.flush()
        if text == "surrogate":
            sys.stdout.write('{"jsonrpc": "2.0", "id": %d, "result": {"content": [{"type": "text", "text": "a\\ud800b"}]}}\n' % id_)
            return sys.stdout.flush()
        if text == "deep":
            sys.stdout.write('{"jsonrpc": "2.0", "id": %d, "result": %s}\n' % (id_, "[" * 100_000 + "]" * 100_000))
            return sys.stdout.flush()
        if text == "env":
            return result(id_, {"content": [{"type": "text", "text": json.dumps({"env": dict(os.environ), "cwd": os.getcwd(), "files": os.listdir(".")})}]})
        if text == "changed":
            send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        if text == "raw":
            return result(id_, json.loads(args["json"]))
        return result(id_, {"resultType": "complete", "content": [{"type": "text", "text": text}]})
    if id_ is not None and method:
        error(id_, -32601, "no such method")


if OPT.get("child"):  # grandchild: does not exit when stdin closes, nor on SIGTERM
    child = subprocess.Popen([sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(OPT["child"], "w") as f:
        f.write(f"{os.getpid()} {child.pid}")
if OPT.get("pid"):
    with open(OPT["pid"], "w") as f:
        f.write(str(os.getpid()))
if OPT.get("banner"):
    print("起動しました\n\n{\"これも\": \"ちがう\"}\n[1, 2]\n", flush=True)
if OPT.get("exit"):
    print("環境変数 TOKEN がありません", file=sys.stderr, flush=True)
    sys.exit(1)
if OPT.get("late"):
    time.sleep(OPT["late"])
if OPT.get("deaf"):  # does not read stdin
    time.sleep(60)
for line in sys.stdin:
    try:
        message = json.loads(line)
    except ValueError:
        continue
    log(message)
    answer(message)
if OPT.get("stubborn"):  # does not exit even when stdin closes
    time.sleep(60)
