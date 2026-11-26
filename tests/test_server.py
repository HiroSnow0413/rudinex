import http.client
import json
import threading
import time

import pytest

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
    assert line.startswith("data: ") and json.loads(line[6:]) == {"event": "hello", "data": {"agent": "main", "x": 1}}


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
