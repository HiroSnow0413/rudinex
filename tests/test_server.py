import http.client
import json
import threading
import time

import pytest

from rudinex import server
from rudinex.server import make_server

TOKEN = "t0ken"


@pytest.fixture
def srv(tmp_path):
    s = make_server(0, tmp_path, TOKEN)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def request(srv, method, path, body=None, token=TOKEN, host=None):
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": host or f"127.0.0.1:{port}"}
    if token:
        headers["X-Rudinex-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    return conn.getresponse()


def test_rejects_bad_host(srv):
    assert request(srv, "GET", "/", host="evil.example:8765").status == 403


def test_rejects_missing_token(srv):
    assert request(srv, "POST", "/chat", {"text": "x"}, token=None).status == 403


def test_state_with_token(srv):
    state = json.loads(request(srv, "GET", "/state").read())
    assert state["running"] is False and state["settings"]["confirm_write"] is True


def test_state_without_token(srv):
    assert request(srv, "GET", "/state", token=None).status == 403


def test_img_traversal(srv):
    assert request(srv, "GET", "/img/../server.py").status in (403, 404)


def test_events_need_query_token(srv):
    assert request(srv, "GET", "/events?token=wrong").status == 403


def test_events_stream_delivers(srv):
    resp = request(srv, "GET", f"/events?token={TOKEN}", token=None)
    assert resp.status == 200
    end = time.time() + 2
    while not srv.session.subscribers and time.time() < end:
        time.sleep(0.01)
    srv.session.emit("hello", {"agent": "main", "x": 1})
    line = resp.fp.readline().decode()
    msg = json.loads(line[6:])
    assert line.startswith("data: ") and msg["event"] == "hello" and msg["data"] == {"agent": "main", "x": 1}


def test_chat_while_running_is_conflict(srv):
    srv.session.running = True
    assert request(srv, "POST", "/chat", {"text": "x"}).status == 409


def test_chat_needs_text(srv):
    assert request(srv, "POST", "/chat", {"text": "  "}).status == 400


def test_settings_toggle(srv):
    assert request(srv, "POST", "/settings", {"confirm_write": False}).status == 200
    assert srv.session.settings["confirm_write"] is False


def test_model_switch(srv):
    state = json.loads(request(srv, "GET", "/state").read())
    assert "gemini-3.5-flash-lite" in state["models"]
    assert request(srv, "POST", "/settings", {"model": "gemini-3.5-flash-lite"}).status == 200
    assert srv.session.settings["model"] == "gemini-3.5-flash-lite"
    assert request(srv, "POST", "/settings", {"model": "evil-model"}).status == 400


def test_forbidden_explains_how_to_open(srv):
    body = request(srv, "POST", "/chat", {"text": "x"}, token="wrong").read().decode()
    assert "URL" in body  # 再起動後の古いタブでも、何をすればよいかが分かる


def wait_for(cond, timeout=2.0):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        time.sleep(0.01)
    assert cond()


def test_non_ascii_token_is_rejected(srv):
    assert request(srv, "GET", "/events?token=%E3%81%82", token=None).status == 403
    assert request(srv, "GET", "/state", token="é").status == 403


def test_events_carry_seq_and_state_knows_it(srv):
    # 再読み込みのとき、/state より前の知らせと後の知らせを見分けるための通し番号
    resp = request(srv, "GET", f"/events?token={TOKEN}", token=None)
    wait_for(lambda: srv.session.subscribers)
    srv.session.emit("hello", {"agent": "main"})
    msg = json.loads(resp.fp.readline().decode()[6:])
    state = json.loads(request(srv, "GET", "/state").read())
    assert msg["seq"] >= 1 and state["seq"] == msg["seq"]


def test_usage_log_survives_reload(srv, monkeypatch):
    monkeypatch.setattr(server, "run_agent", lambda *a, **k: None)
    assert srv.session.start("x")  # 1つ目の指示
    wait_for(lambda: not srv.session.running)
    usage = {"agent": "main", "step": 1, "model": "m", "input": 10, "cached": 0, "output": 1, "thoughts": 0, "cost_usd": 0.001, "cost_jpy": 0.15}
    srv.session.emit("usage", usage)
    state = json.loads(request(srv, "GET", "/state").read())
    assert state["usage"] == [{**usage, "turn": 1}]
    assert state["turn"] == 1  # 画面は、動いている途中の指示かどうかをこれで知る
