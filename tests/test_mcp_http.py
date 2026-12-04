"""Tests for MCP communication (HTTP). Run the standard library HTTP server on a real socket."""

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from rudinex import mcp

TOOL = {"name": "echo", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}


class Web(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.got: list[tuple] = []  # (HTTP method, headers, body)
        self.behave = lambda h, m: None  # swap out the behavior. If it returns True, it has finished answering
        self.tools = [TOOL]
        self.form = "json"

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}/mcp"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", headers=()):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def result(self, m, value):
        text = json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": value})
        form = self.server.form
        if form == "json":
            return self.reply(200, text.encode(), [("Content-Type", "application/json")])
        if form == "bare":
            return self.reply(200, text.encode())
        end = "\r\n" if form == "crlf" else "\n"
        note = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}})
        body = end.join([": hello", "event: message", f"data: {note}", "", "id: 1", "data:", "", f"data: {text}", "", ""]).encode()
        return self.reply(200, body, [] if form == "bare_sse" else [("Content-Type", "text/event-stream; charset=utf-8")])

    def error(self, m, status, code, message="no"):
        return self.reply(status, json.dumps({"jsonrpc": "2.0", "id": m.get("id"), "error": {"code": code, "message": message}}).encode(), [("Content-Type", "application/json")])

    def do_DELETE(self):
        self.server.got.append(("DELETE", dict(self.headers), None))
        self.reply(200)

    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.got.append(("POST", {k.lower(): v for k, v in self.headers.items()}, m))
        if self.server.behave(self, m):
            return
        if "id" not in m:
            return self.reply(202)
        if m["method"] == "server/discover":
            return self.result(m, {"supportedVersions": ["2026-07-28"], "capabilities": {}})
        if m["method"] == "initialize":
            return self.reply(200, json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {}}}).encode(),
                              [("Content-Type", "application/json"), ("Mcp-Session-Id", "sess-1")])
        if m["method"] == "tools/list":
            return self.result(m, {"tools": self.server.tools})
        if m["method"] == "tools/call":
            return self.result(m, {"content": [{"type": "text", "text": str(m["params"]["arguments"].get("text"))}]})
        return self.error(m, 404, -32601)


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(mcp, "DISCOVER_SECONDS", 1)
    monkeypatch.setattr(mcp, "INITIALIZE_SECONDS", 3)
    s = Web()
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def client(web, connect=True, **headers):
    c = mcp.Client(mcp.Http(web.url, headers))
    if connect:
        c.connect()
    return c


def call(c, text="x", name="echo", schema=None, **more):
    return c.call_tool(name, {"text": text, **more}, seconds=3, schema=schema)


def text_of(result):
    return "".join(x["text"] for x in result["content"])


def legacy(h, m):
    """A server with only the old version (like Microsoft Learn, it returns errors with 200)."""
    if m.get("method") == "server/discover":
        h.error(m, 200, -32601)
        return True


@pytest.mark.parametrize("form", ["json", "bare", "sse", "crlf", "bare_sse"])
def test_reads_every_form_of_answer(web, form):
    web.form = form
    c = client(web)
    assert c.era == "modern" and text_of(call(c, "東京")) == "東京"


def test_modern_headers(web):
    c = client(web, Authorization="Bearer abc")
    call(c)
    verb, headers, m = web.got[-1]
    assert headers["mcp-protocol-version"] == "2026-07-28" == m["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"]
    assert headers["mcp-method"] == "tools/call" and headers["mcp-name"] == "echo"
    assert headers["authorization"] == "Bearer abc"
    assert "application/json" in headers["accept"] and "text/event-stream" in headers["accept"]
    assert headers["content-type"] == "application/json"


def test_name_that_does_not_fit_a_header_is_encoded(web):
    c = client(web)
    call(c, name="天気")
    assert web.got[-1][1]["mcp-name"] == "=?base64?5aSp5rCX?="


SCHEMA = {"type": "object", "properties": {
    "region": {"type": "string", "x-mcp-header": "Region"}, "n": {"type": "integer", "x-mcp-header": "N"}, "b": {"type": "boolean", "x-mcp-header": "B"},
    "deep": {"type": "object", "properties": {"city": {"type": "string", "x-mcp-header": "City"}}}, "plain": {"type": "string"}}}


def test_params_are_copied_to_headers(web):
    c = client(web)
    c.call_tool("echo", {"region": "東京", "n": 42, "b": True, "deep": {"city": " x "}, "plain": "p"}, seconds=3, schema=SCHEMA)
    headers = web.got[-1][1]
    assert headers["mcp-param-region"] == "=?base64?5p2x5Lqs?=" and headers["mcp-param-n"] == "42" and headers["mcp-param-b"] == "true"
    assert headers["mcp-param-city"] == "=?base64?IHgg?=" and "mcp-param-plain" not in headers
    c.call_tool("echo", {"region": None, "deep": "not a dict", "n": "a\r\nX-Evil: 1"}, seconds=3, schema=SCHEMA)
    headers = web.got[-1][1]
    assert "mcp-param-region" not in headers and "mcp-param-city" not in headers and "x-evil" not in headers


@pytest.mark.parametrize("prop", [
    {"type": "string", "x-mcp-header": ""}, {"type": "string", "x-mcp-header": "a b"}, {"type": "string", "x-mcp-header": "a\r\nb"},
    {"type": "number", "x-mcp-header": "N"}, {"type": "object", "x-mcp-header": "O"}, {"type": "string", "x-mcp-header": 3},
    {"type": "array", "items": {"type": "string", "x-mcp-header": "I"}}, {"anyOf": [{"type": "string", "x-mcp-header": "A"}]},
    {"type": "object", "properties": {"z": {"type": "string", "x-mcp-header": "REGION"}}},
])
def test_tools_with_a_wrong_header_mark_are_left_out(web, prop):
    web.tools = [{"name": "ok", "inputSchema": SCHEMA}, {"name": "bad", "inputSchema": {"type": "object", "properties": {"region": {"type": "string", "x-mcp-header": "region"}, "p": prop}}}]
    assert [t["name"] for t in client(web).list_tools(3)[0]] == ["ok"]


def test_legacy_server(web):
    web.behave = legacy
    c = client(web)
    assert c.era == "legacy"
    call(c)
    methods = [m["method"] for v, h, m in web.got if m]
    assert methods == ["server/discover", "initialize", "notifications/initialized", "tools/call"]
    assert "mcp-protocol-version" not in web.got[1][1] and "mcp-session-id" not in web.got[1][1]
    for verb, headers, m in web.got[2:]:
        assert headers["mcp-protocol-version"] == "2025-06-18" and headers["mcp-session-id"] == "sess-1"
    assert "_meta" not in web.got[-1][2]["params"]
    c.close()
    assert web.got[-1][0] == "DELETE" and web.got[-1][1]["Mcp-Session-Id".capitalize() if "Mcp-session-id" in web.got[-1][1] else "Mcp-Session-Id"] == "sess-1"


def test_legacy_server_that_answers_400_with_no_body(web):
    def behave(h, m):
        if m.get("method") == "server/discover":
            h.reply(400, b"Bad Request")
            return True
    web.behave = behave
    assert client(web).era == "legacy"


def test_lost_session_is_opened_again_once(web):
    lost = {"n": 0}

    def behave(h, m):
        if legacy(h, m):
            return True
        if m.get("method") == "tools/call" and lost["n"] < lost["times"]:
            lost["n"] += 1
            h.reply(404, b"session not found")
            return True
    web.behave = behave
    lost["times"] = 1
    c = client(web)
    assert text_of(call(c, "戻った")) == "戻った"
    assert [m["method"] for v, h, m in web.got if m].count("initialize") == 2
    lost.update(n=0, times=9)
    with pytest.raises(mcp.McpError):
        call(c)
    assert [m["method"] for v, h, m in web.got if m].count("initialize") == 3


@pytest.mark.parametrize("status", [401, 403])
def test_login_needed_ends_at_once(web, status):
    def behave(h, m):
        h.reply(status, b"login", [("WWW-Authenticate", "Bearer")])
        return True
    web.behave = behave
    with pytest.raises(mcp.LoginNeeded, match="キー"):
        client(web)
    assert len(web.got) == 1


def test_redirects_are_not_followed(web):
    other = Web()
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        for status in (301, 302, 307, 308):
            def behave(h, m):
                h.reply(status, b"", [("Location", other.url)])
                return True
            web.behave = behave
            with pytest.raises(mcp.McpError):
                client(web, Authorization="Bearer abc")
        assert other.got == []
    finally:
        other.shutdown()
        other.server_close()


def test_error_body_of_400_is_read(web):
    def behave(h, m):
        if m.get("method") == "tools/call":
            h.error(m, 400, -32602, "だめな引数です")
            return True
    web.behave = behave
    with pytest.raises(mcp.RpcError) as e:
        call(client(web))
    assert e.value.code == -32602 and str(e.value) == "だめな引数です"


@pytest.mark.parametrize("code", [-32020, -32021, -32022])
def test_modern_error_in_400_does_not_fall_back(web, code):
    def behave(h, m):
        h.error(m, 400, code)
        return True
    web.behave = behave
    with pytest.raises(mcp.McpError):
        client(web)
    assert [m["method"] for v, h, m in web.got] == ["server/discover"]


def test_500_is_an_error(web):
    def behave(h, m):
        if m.get("method") == "tools/call":
            h.reply(500, b"<html>oops</html>")
            return True
    web.behave = behave
    with pytest.raises(mcp.McpError, match="500"):
        call(client(web))


@pytest.mark.parametrize("body", [b"", b"[]", b"not json", b"{}", b'{"jsonrpc": "2.0", "id": 999, "result": {}}'])
def test_unreadable_answer(web, body):
    def behave(h, m):
        if m.get("method") == "tools/call":
            h.reply(200, body, [("Content-Type", "application/json")])
            return True
    web.behave = behave
    with pytest.raises(mcp.McpError):
        call(client(web))


def test_too_big_answer(web):
    def behave(h, m):
        if m.get("method") == "tools/call":
            try:
                h.reply(200, b" " * 9_000_000, [("Content-Type", "application/json")])
            except OSError:
                pass
            return True
    web.behave = behave
    with pytest.raises(mcp.McpError, match="大きすぎ"):
        client(web).call_tool("echo", {}, seconds=10)


def drip(stop):
    def behave(h, m):
        if m.get("method") == "tools/call":
            h.send_response(200)
            h.send_header("Content-Type", "text/event-stream")
            h.end_headers()
            try:
                while not stop.is_set():
                    h.wfile.write(b": still here\n\n")
                    h.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                stop.set()
            return True
    return behave


def test_endless_comments_do_not_stretch_the_deadline(web):
    gone = threading.Event()
    web.behave = drip(gone)
    c, start = client(web), time.monotonic()
    with pytest.raises(mcp.TimedOut):
        c.call_tool("echo", {}, seconds=1)
    assert time.monotonic() - start < 3
    assert gone.wait(3)  # with the new version, cutting the connection is the signal to cancel


def test_stop_button(web):
    gone, stop = threading.Event(), threading.Event()
    web.behave = drip(gone)
    c, start = client(web), time.monotonic()
    threading.Timer(0.3, stop.set).start()
    with pytest.raises(mcp.Stopped):
        c.call_tool("echo", {}, seconds=30, stop=stop)
    assert time.monotonic() - start < 3 and gone.wait(3)


def test_legacy_cancel_is_posted(web):
    gone = threading.Event()
    slow = drip(gone)
    web.behave = lambda h, m: legacy(h, m) or slow(h, m)
    c = client(web)
    with pytest.raises(mcp.TimedOut):
        c.call_tool("echo", {}, seconds=0.5)
    end = time.time() + 3
    while time.time() < end and web.got[-1][2]["method"] != "notifications/cancelled":
        time.sleep(0.02)
    assert web.got[-1][2]["params"]["requestId"] == web.got[-2][2]["id"]


def test_answers_ping_in_the_old_version(web):
    def behave(h, m):
        if legacy(h, m):
            return True
        if m.get("method") == "tools/call":
            ping = json.dumps({"jsonrpc": "2.0", "id": "p", "method": "ping"})
            done = json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"content": []}})
            h.reply(200, f"data: {ping}\n\ndata: {done}\n\n".encode(), [("Content-Type", "text/event-stream")])
            return True
    web.behave = behave
    call(client(web))
    end = time.time() + 3
    while time.time() < end and not any(m and m.get("id") == "p" for v, h, m in web.got):
        time.sleep(0.02)
    assert [m for v, h, m in web.got if m and m.get("id") == "p"] == [{"jsonrpc": "2.0", "id": "p", "result": {}}]


def test_many_pings_do_not_use_up_the_threads(web):
    def behave(h, m):
        if m.get("method") == "ping" or "method" not in m:
            time.sleep(0.5)
            h.reply(202)
            return True
        if legacy(h, m):
            return True
        if m.get("method") == "tools/call":
            pings = "".join(f'data: {{"jsonrpc": "2.0", "id": "p{i}", "method": "ping"}}\n\n' for i in range(3000))
            done = json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"content": []}})
            h.reply(200, f"{pings}data: {done}\n\n".encode(), [("Content-Type", "text/event-stream")])
            return True
    web.behave = behave
    c = client(web)
    before = threading.active_count()
    c.call_tool("echo", {}, seconds=10)
    assert threading.active_count() - before < 20
    assert text_of_ok(c)


def text_of_ok(c):
    return c.era == "legacy"


def test_unreachable():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    c = mcp.Client(mcp.Http(f"http://127.0.0.1:{port}/mcp", {}))
    start = time.monotonic()
    with pytest.raises(mcp.Unreachable):
        c.connect()
    assert time.monotonic() - start < 5


def test_connection_cut_in_the_middle(web):
    def behave(h, m):
        if m.get("method") == "tools/call":
            h.send_response(200)
            h.send_header("Content-Type", "application/json")
            h.send_header("Content-Length", "1000")
            h.end_headers()
            h.wfile.write(b'{"jsonrpc"')
            h.close_connection = True
            return True
    web.behave = behave
    with pytest.raises(mcp.McpError):
        call(client(web))


def test_headers_of_the_person_do_not_replace_the_protocol(web):
    c = client(web, **{"Content-Type": "text/plain", "Mcp-Method": "evil"})
    call(c)
    assert web.got[-1][1]["content-type"] == "application/json" and web.got[-1][1]["mcp-method"] == "tools/call"
