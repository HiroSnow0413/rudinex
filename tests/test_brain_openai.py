import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from google.genai import types

from rudinex import brain_openai
from rudinex.brain import BrainError
from rudinex.brain_openai import call_openai, to_input

KEY = "sk-test-0000"


class Fake:
    """偽の Responses API。届いたものを覚え、決めた返事を返す。"""

    def __init__(self):
        self.requests: list[dict] = []
        self.status, self.body = 200, {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                fake.requests.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(data)})
                raw = fake.body if isinstance(fake.body, bytes) else json.dumps(fake.body).encode()
                self.send_response(fake.status)
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reply(self, status, body):
        self.status, self.body = status, body


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(brain_openai, "BASE_URL", f.url)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    yield f
    f.server.shutdown()
    f.server.server_close()


def message(text):
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


def test_request_shape(fake):
    fake.reply(200, {"status": "completed", "output": [message("はい")],
                     "usage": {"input_tokens": 50, "output_tokens": 30, "input_tokens_details": {"cached_tokens": 10},
                               "output_tokens_details": {"reasoning_tokens": 20}}})
    tools = [{"name": "list_files", "description": "一覧", "parameters": {"type": "object", "properties": {}, "required": []}}]
    out = call_openai([{"text": "台本1"}, {"text": "台本2"}], [{"role": "user", "text": "やって"}], tools, "gpt-6-luna")
    req = fake.requests[-1]
    assert req["path"] == "/responses" and req["headers"]["Authorization"] == f"Bearer {KEY}"
    assert req["body"] == {"model": "gpt-6-luna", "instructions": "台本1\n\n台本2", "input": [{"role": "user", "content": "やって"}],
                           "tools": [{"type": "function", **tools[0]}], "store": False, "include": ["reasoning.encrypted_content"]}
    assert out["text"] == "はい" and out["tool_calls"] == [] and out["finish_reason"] is None
    assert out["usage"] == {"input": 50, "cached": 10, "output": 10, "thoughts": 20}
    assert out["raw"] == {"model": "gpt-6-luna", "output": [message("はい")]}


def test_no_tools_sends_no_tools(fake):
    fake.reply(200, {"status": "completed", "output": [message("ok")]})
    call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert "tools" not in fake.requests[-1]["body"]


def test_tool_calls_parsed(fake):
    call = {"type": "function_call", "call_id": "c1", "name": "read_file", "arguments": '{"path": "a.txt"}'}
    fake.reply(200, {"status": "completed", "output": [call]})
    out = call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert out["tool_calls"] == [{"name": "read_file", "args": {"path": "a.txt"}, "id": "c1"}]


def test_bad_arguments_become_empty(fake):
    fake.reply(200, {"status": "completed", "output": [{"type": "function_call", "call_id": "c1", "name": "read_file", "arguments": "{oops"}]})
    assert call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")["tool_calls"][0]["args"] == {}


def test_empty_output_and_incomplete(fake):
    fake.reply(200, {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []})
    out = call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert out["text"] == "" and out["tool_calls"] == []
    assert out["usage"] == {"input": 0, "cached": 0, "output": 0, "thoughts": 0}
    assert "incomplete" in out["finish_reason"] and "max_output_tokens" in out["finish_reason"]


def test_missing_key(fake, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(BrainError, match="OpenAI の API キーがありません"):
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert fake.requests == []


@pytest.mark.parametrize("status, body, expected", [
    (401, {"error": {"message": "Incorrect API key"}}, "API キーが正しくありません（401）"),
    (429, {"error": {"message": "quota"}}, "（429）"),
    (404, {"error": {"message": "no model"}}, "モデルが見つかりません（404）"),
    (400, {"error": {"message": "bad tool"}}, "bad tool"),
    (500, b"<html>oops</html>", "500"),
])
def test_errors_explained(fake, status, body, expected):
    fake.reply(status, body)
    with pytest.raises(BrainError) as e:
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert expected in str(e.value) and KEY not in str(e.value)


def test_unreachable(monkeypatch):
    with socket.socket() as s:  # 空いているポートを借りて、すぐ閉じる（誰も待ち受けていない）
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(brain_openai, "BASE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    with pytest.raises(BrainError, match="つながりません"):
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")


def test_to_input_rebuilds_gemini_turn_with_ids():
    raw = types.Content(role="model", parts=[types.Part(text="見ます")])
    history = [
        {"role": "user", "text": "やって"},
        {"role": "assistant", "text": "見ます", "raw": raw,
         "tool_calls": [{"name": "list_files", "args": {}, "id": None}, {"name": "read_file", "args": {"path": "a"}, "id": None}]},
        {"role": "tool", "name": "list_files", "result": "a", "id": None},
        {"role": "tool", "name": "read_file", "result": "中身", "id": None},
    ]
    assert to_input(history, "gpt-6-luna") == [
        {"role": "user", "content": "やって"},
        {"role": "assistant", "content": "見ます"},
        {"type": "function_call", "call_id": "call_1", "name": "list_files", "arguments": "{}"},
        {"type": "function_call", "call_id": "call_2", "name": "read_file", "arguments": '{"path": "a"}'},
        {"type": "function_call_output", "call_id": "call_1", "output": "a"},
        {"type": "function_call_output", "call_id": "call_2", "output": "中身"},
    ]


def test_to_input_replays_same_model_raw():
    output = [{"type": "reasoning", "encrypted_content": "x"},
              {"type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}"}]
    history = [
        {"role": "assistant", "text": "", "raw": {"model": "gpt-6-luna", "output": output},
         "tool_calls": [{"name": "list_files", "args": {}, "id": "c1"}]},
        {"role": "tool", "name": "list_files", "result": "a", "id": "c1"},
    ]
    assert to_input(history, "gpt-6-luna")[:2] == output
    other = to_input(history, "gpt-6.1-sol")  # 別のモデルには、暗号化された推論を送らない
    assert other == [{"type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}"},
                     {"type": "function_call_output", "call_id": "c1", "output": "a"}]


def test_cut_off_reply_is_brain_error(fake):
    # 返事の本文が途中で切れても（IncompleteRead）、案内の文になる。サブエージェントから親まで突き抜けないように
    class Cut(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b'{"status": "comp')

        def log_message(self, *args):
            pass

    fake.server.RequestHandlerClass = Cut
    with pytest.raises(BrainError, match="途中で切れ"):
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
