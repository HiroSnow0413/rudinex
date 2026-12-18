"""Tests for MCP communication (stdio). Run the fake server (mcp_fake.py) as a real process."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from rudinex import mcp

FAKE = str(Path(__file__).parent / "mcp_fake.py")
OLD = [-32601, "Method not found"]


@pytest.fixture
def fake(monkeypatch):
    """Connect to the fake server. Keep the wait short."""
    monkeypatch.setattr(mcp, "DISCOVER_SECONDS", 1)
    monkeypatch.setattr(mcp, "INITIALIZE_SECONDS", 5)
    clients = []

    def make(connect=True, env=None, **options):
        client = mcp.Client(mcp.Stdio([sys.executable, FAKE, json.dumps(options)], env or {}))
        clients.append(client)
        if connect:
            client.connect()
        return client

    yield make
    for c in clients:
        c.close()


def call(client, text, **more):
    return client.call_tool("echo", {"text": text, **more}, seconds=3)


def text_of(result):
    return "".join(c["text"] for c in result["content"])


def alive(pid: int) -> bool:
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


def wait_for(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def logged(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


# ── Telling versions apart ──

def test_modern_server(fake):
    c = fake()
    assert c.era == "modern"
    assert text_of(call(c, "こんにちは")) == "こんにちは"


def test_every_modern_request_carries_meta(fake, tmp_path):
    c = fake(log=str(tmp_path / "log"))
    c.list_tools(3)
    call(c, "x")
    sent = logged(tmp_path / "log")
    assert [m["method"] for m in sent] == ["server/discover", "tools/list", "tools/call"]
    for m in sent:
        meta = m["params"]["_meta"]
        assert meta["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
        assert meta["io.modelcontextprotocol/clientCapabilities"] == {}
        assert meta["io.modelcontextprotocol/clientInfo"]["name"] == "rudinex"
    assert len({m["id"] for m in sent}) == 3


def test_legacy_server_that_does_not_know_discover(fake, tmp_path):
    c = fake(discover_error=OLD, log=str(tmp_path / "log"))
    assert c.era == "legacy"
    assert text_of(call(c, "x")) == "x"
    sent = logged(tmp_path / "log")
    assert [m["method"] for m in sent] == ["server/discover", "initialize", "notifications/initialized", "tools/call"]
    assert sent[1]["params"]["protocolVersion"] == "2025-11-25" and sent[1]["params"]["capabilities"] == {}
    assert "_meta" not in sent[3]["params"] and "id" not in sent[2]


def test_legacy_server_that_stays_silent(fake):
    assert fake(silent=True).era == "legacy"


def test_unsupported_version_uses_a_listed_old_one(fake, tmp_path):
    c = fake(discover_error=[-32022, "no", {"supported": ["2030-01-01", "2025-06-18"]}], log=str(tmp_path / "log"))
    assert c.era == "legacy"
    assert logged(tmp_path / "log")[1]["params"]["protocolVersion"] == "2025-06-18"


def test_discover_without_the_new_version_uses_a_listed_old_one(fake):
    assert fake(versions=["2025-03-26"]).era == "legacy"


@pytest.mark.parametrize("options", [
    {"versions": ["2030-01-01"]},
    {"discover_error": [-32022, "no", {"supported": ["2030-01-01"]}]},
    {"discover_error": [-32022, "no", None]},
    {"discover_error": OLD, "legacy_version": "1999-01-01"},
])
def test_unknown_versions_are_refused(fake, options):
    with pytest.raises(mcp.McpError, match="対応していない版"):
        fake(**options)


@pytest.mark.parametrize("code", [-32020, -32021])
def test_modern_errors_do_not_fall_back_to_initialize(fake, tmp_path, code):
    with pytest.raises(mcp.McpError):
        fake(discover_error=[code, "no"], log=str(tmp_path / "log"))
    assert [m["method"] for m in logged(tmp_path / "log")] == ["server/discover"]


def test_slow_start_of_a_modern_only_server(fake):
    assert fake(late=1.5, no_initialize=True).era == "modern"


def test_slow_start_of_a_legacy_server(fake):
    assert fake(late=1.5, discover_error=OLD).era == "legacy"


# ── List and call ──

def test_list_tools(fake):
    tools, ttl = fake(ttlMs=90_000).list_tools(3)
    assert [t["name"] for t in tools] == ["echo"] and ttl == 90


def test_list_tools_reads_the_next_pages(fake):
    assert [t["name"] for t in fake(pages=3).list_tools(3)[0]] == ["t0", "t1", "t2"]
    assert len(fake(pages=100).list_tools(10)[0]) == 20  # an endless list stops at 20 pages


def test_list_tools_skips_what_is_not_a_tool(fake):
    tools, _ = fake(tools=[1, None, {"name": 3}, {"name": "ok", "inputSchema": {"type": "object"}}, {"description": "x"}]).list_tools(3)
    assert [t["name"] for t in tools] == ["ok"]


def test_list_tools_that_is_not_a_list(fake):
    assert fake(tools="x").list_tools(3)[0] == []


def test_call_error_is_the_servers_text(fake):
    with pytest.raises(mcp.RpcError) as e:
        call(fake(), "error")
    assert e.value.code == -32602 and str(e.value) == "だめな引数です"


def test_call_iserror(fake):
    assert call(fake(), "iserror")["isError"] is True


def test_input_required_with_only_state_is_sent_again(fake, tmp_path):
    c = fake(log=str(tmp_path / "log"))
    assert text_of(call(c, "state", times=3)) == "3 回目"
    calls = [m for m in logged(tmp_path / "log") if m["method"] == "tools/call"]
    assert [m["params"].get("requestState") for m in calls] == [None, "1", "2", "3"]
    assert len({m["id"] for m in calls}) == 4
    with pytest.raises(mcp.McpError):
        call(c, "state", times=4)  # resend up to 3 times


@pytest.mark.parametrize("text", ["ask", "odd"])
def test_results_rudinex_cannot_use(fake, text):
    with pytest.raises(mcp.McpError) as e:
        call(fake(), text)
    assert not isinstance(e.value, mcp.RpcError)
    assert ("対応していません" in str(e.value)) if text == "ask" else True


# ── Misbehaving servers ──

def test_banner_and_odd_lines_are_skipped(fake):
    assert text_of(call(fake(banner=True), "x")) == "x"


def test_too_long_line_cuts_the_connection(fake):
    c = fake()
    with pytest.raises(mcp.Closed):
        c.call_tool("echo", {"text": "huge"}, seconds=10)
    assert not c.alive


def test_dead_server_tells_its_last_words(fake):
    c = fake()
    with pytest.raises(mcp.Closed):
        call(c, "die")
    assert wait_for(lambda: "最後の言葉" in c.stderr)
    with pytest.raises(mcp.Closed):  # even after it stopped, refuse without waiting
        call(c, "x")


def test_server_that_exits_at_once(fake):
    c = fake(connect=False, exit=True)
    start = time.monotonic()
    with pytest.raises(mcp.Closed):
        c.connect()
    assert time.monotonic() - start < 5 and wait_for(lambda: "環境変数 TOKEN がありません" in c.stderr)


def test_broken_text_is_cleaned(fake):
    text = text_of(call(fake(), "surrogate"))
    text.encode()  # no exception is raised
    assert text.startswith("a") and text.endswith("b")


def test_too_deep_json_does_not_crash_the_reader(fake):
    c = fake()
    with pytest.raises(mcp.McpError):
        c.call_tool("echo", {"text": "deep"}, seconds=1)
    assert text_of(call(c, "x")) == "x"


def test_timeout_sends_cancelled(fake, tmp_path):
    c = fake(log=str(tmp_path / "log"))
    with pytest.raises(mcp.TimedOut):
        c.call_tool("echo", {"text": "slow"}, seconds=0.5)
    assert wait_for(lambda: logged(tmp_path / "log")[-1]["method"] == "notifications/cancelled")
    last = logged(tmp_path / "log")
    assert last[-1]["params"]["requestId"] == last[-2]["id"]
    assert text_of(call(c, "x")) == "x"  # still usable afterwards


def test_stop_button(fake):
    c, stop = fake(), threading.Event()
    threading.Timer(0.3, stop.set).start()
    start = time.monotonic()
    with pytest.raises(mcp.Stopped):
        c.call_tool("echo", {"text": "slow"}, seconds=30, stop=stop)
    assert time.monotonic() - start < 3


def test_server_that_does_not_read(fake):
    c = fake(connect=False, deaf=True)
    c.era = "modern"
    start = time.monotonic()
    with pytest.raises(mcp.TimedOut):
        c.call_tool("echo", {"text": "x" * 500_000}, seconds=1)
    assert time.monotonic() - start < 5


def test_answers_ping_only_in_the_old_version(fake, tmp_path):
    c = fake(discover_error=OLD, ping=True, log=str(tmp_path / "log"))
    call(c, "x")
    answers = [m for m in logged(tmp_path / "log") if "method" not in m]
    assert {"jsonrpc": "2.0", "id": "p1", "result": {}} in answers
    assert [m["error"]["code"] for m in answers if m["id"] == "r1"] == [-32601]


def test_list_changed(fake):
    c = fake()
    assert c.changed is False
    call(c, "changed")
    assert c.changed is True


# ── What is passed, and cleanup ──

def test_env_and_folder(fake, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-secret-secret")
    monkeypatch.setenv("SOMETHING_ELSE", "x")
    c = fake(env={"MY_TOKEN": "abc"})
    got = json.loads(text_of(call(c, "env")))
    assert "GEMINI_API_KEY" not in got["env"] and "SOMETHING_ELSE" not in got["env"]
    assert got["env"]["MY_TOKEN"] == "abc" and got["env"]["PATH"]
    assert got["files"] == [] and os.path.isdir(got["cwd"])
    c.close()
    assert not os.path.exists(got["cwd"])


def test_each_start_gets_a_new_folder(fake):
    a, b = (json.loads(text_of(call(fake(), "env")))["cwd"] for _ in range(2))
    assert a != b


@pytest.mark.parametrize("options", [{}, {"stubborn": True}, {"deaf": True}])
def test_close_stops_the_program(fake, tmp_path, options):
    c = fake(connect=not options.get("deaf"), pid=str(tmp_path / "pid"), **options)
    assert wait_for(lambda: (tmp_path / "pid").exists() and (tmp_path / "pid").read_text())
    pid = int((tmp_path / "pid").read_text())
    c.close()
    assert wait_for(lambda: not alive(pid)) and not c.alive
    c.close()  # closing twice is fine


@pytest.mark.skipif(os.name == "nt", reason="プロセスグループは POSIX だけ")
def test_close_stops_grandchildren(fake, tmp_path):
    c = fake(child=str(tmp_path / "pids"))
    pids = [int(p) for p in (tmp_path / "pids").read_text().split()]
    assert all(map(alive, pids))
    c.close()
    assert wait_for(lambda: not any(map(alive, pids)))


@pytest.mark.skipif(os.name == "nt", reason="プロセスグループは POSIX だけ")
def test_close_stops_grandchildren_of_a_dead_server(fake, tmp_path):
    c = fake(child=str(tmp_path / "pids"))
    pids = [int(p) for p in (tmp_path / "pids").read_text().split()]
    with pytest.raises(mcp.Closed):
        call(c, "die")
    c.close()
    assert wait_for(lambda: not any(map(alive, pids)))


def test_program_that_cannot_start():
    with pytest.raises(mcp.McpError, match="起動できません"):
        mcp.Stdio(["no-such-program-xyz"], {})


# ── Sample server ──

@pytest.mark.parametrize("modern", [True, False])
def test_sample_server(monkeypatch, modern):
    c = mcp.Client(mcp.Stdio(mcp.sample_command(), {}))
    try:
        if not modern:
            c._initialize("2025-11-25", 5)
        else:
            c.connect()
        assert c.era == ("modern" if modern else "legacy")
        tools = {t["name"]: t for t in c.list_tools(3)[0]}
        assert set(tools) == {"today", "dice"}
        today = text_of(c.call_tool("today", {}, seconds=3))
        assert str(time.localtime().tm_year) in today and "曜日" in today
        rolled = text_of(c.call_tool("dice", {"count": 3, "sides": 6}, seconds=3))
        assert "合計" in rolled
        assert c.call_tool("dice", {"count": 0}, seconds=3)["isError"] is True
        assert c.call_tool("dice", {"count": "x"}, seconds=3)["isError"] is True
        with pytest.raises(mcp.RpcError):
            c.call_tool("nothing", {}, seconds=3)
    finally:
        c.close()


def test_sample_server_follows_the_language(monkeypatch):
    # Rudinex passes its language, so an English user sees English descriptions and results
    from rudinex.lang import JAPANESE
    monkeypatch.setenv("RUDINEX_LANG", "en")
    c = mcp.Client(mcp.Stdio(mcp.sample_command(), {}))
    try:
        c.connect()
        tools = c.list_tools(3)[0]
        today = text_of(c.call_tool("today", {}, seconds=3))
        rolled = text_of(c.call_tool("dice", {"count": 3}, seconds=3))
        failed = text_of(c.call_tool("dice", {"count": 0}, seconds=3))
        with pytest.raises(mcp.RpcError) as missing:
            c.call_tool("nothing", {}, seconds=3)
    finally:
        c.close()
    assert time.strftime("%A") in today and "total" in rolled
    for text in (json.dumps(tools, ensure_ascii=False), today, rolled, failed, str(missing.value)):
        assert not JAPANESE.search(text), text


def test_sample_server_is_short():
    assert len(Path(mcp.__file__).with_name("mcp_sample.py").read_text().splitlines()) <= 100


def test_mcp_client_errors_in_english(fake, monkeypatch):
    from rudinex.lang import JAPANESE
    monkeypatch.setenv("RUDINEX_LANG", "en")
    with pytest.raises(mcp.McpError) as cannot_start:
        mcp.Stdio(["no-such-program-xyz"], {})
    c = fake()
    with pytest.raises(mcp.TimedOut) as timed_out:
        c.call_tool("echo", {"text": "slow"}, seconds=0.5)
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(mcp.Unreachable) as unreachable:
        mcp.Client(mcp.Http(f"http://127.0.0.1:{port}/mcp", {})).connect()
    for e in (cannot_start, timed_out, unreachable):
        assert not JAPANESE.search(str(e.value)), e.value
