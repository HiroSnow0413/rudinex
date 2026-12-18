import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from google.genai import types

from rudinex import brain_openai, chatgpt
from rudinex.brain import BrainError
from rudinex.brain_openai import call_openai, to_input

KEY = "sk-test-0000"


class Fake:
    """A fake Responses API. It remembers what arrives and returns the replies we set."""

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
                     "usage": {"input_tokens": 50, "output_tokens": 30, "input_tokens_details": {"cached_tokens": 10, "cache_write_tokens": 15},
                               "output_tokens_details": {"reasoning_tokens": 20}}})
    tools = [{"name": "list_files", "description": "一覧", "parameters": {"type": "object", "properties": {}, "required": []}}]
    out = call_openai([{"text": "台本1"}, {"text": "台本2"}], [{"role": "user", "text": "やって"}], tools, "gpt-6-luna")
    req = fake.requests[-1]
    assert req["path"] == "/responses" and req["headers"]["Authorization"] == f"Bearer {KEY}"
    assert req["body"] == {"model": "gpt-6-luna", "instructions": "台本1\n\n台本2", "input": [{"role": "user", "content": "やって"}],
                           "tools": [{"type": "function", **tools[0]}], "store": False, "include": ["reasoning.encrypted_content"]}
    assert out["text"] == "はい" and out["tool_calls"] == [] and out["finish_reason"] is None
    assert out["usage"] == {"input": 50, "cached": 10, "written": 15, "output": 10, "thoughts": 20}
    assert out["raw"] == {"model": "gpt-6-luna", "via": "api_key", "output": [message("はい")]} and "plan" not in out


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
    assert out["usage"] == {"input": 0, "cached": 0, "written": 0, "output": 0, "thoughts": 0}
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


@pytest.mark.parametrize("status, body, expected", [
    (404, {"error": {"message": None}}, "モデルが見つかりません（404）。画面の上の"),
    (404, b"", "モデルが見つかりません（404）。画面の上の「モデル」か、サブエージェントのモデルを、ほかのものにしてください。"),
    (400, {"error": {"message": None}}, "（400）"),
    (500, b"", "少し待ってから、もう一度送ってください"),
    (503, {"error": {"message": "overloaded"}}, "overloaded"),
    (502, {"error": "text"}, "少し待って"),
    (400, [], "（400）"),
])
def test_errors_without_a_message_still_say_what_to_do(fake, status, body, expected):
    fake.reply(status, body)
    with pytest.raises(BrainError) as e:
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert expected in str(e.value) and "None" not in str(e.value)


@pytest.mark.parametrize("via", ["api_key", "chatgpt"])
def test_no_answer_in_time(monkeypatch, via):
    """Connected, but no reply comes."""
    with socket.create_server(("127.0.0.1", 0)) as quiet:
        monkeypatch.setattr(brain_openai, "BASE_URL", f"http://127.0.0.1:{quiet.getsockname()[1]}")
        monkeypatch.setattr(brain_openai.brain, "TIMEOUT_SECONDS", 0.3)
        monkeypatch.setattr(brain_openai.brain, "openai_auth", lambda: via)
        monkeypatch.setattr(chatgpt, "access_token", lambda: "tok-test")
        monkeypatch.setenv("OPENAI_API_KEY", KEY)
        with pytest.raises(BrainError, match="0.3 秒たっても返事がありませんでした"):
            call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")


def test_unreachable(monkeypatch):
    with socket.socket() as s:  # borrow a free port and close it right away (nobody is listening)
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
    other = to_input(history, "gpt-6.1-sol")  # do not send encrypted reasoning to a different model
    assert other == [{"type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}"},
                     {"type": "function_call_output", "call_id": "c1", "output": "a"}]


def test_cut_off_reply_is_brain_error(fake):
    # even if the reply body is cut off midway (IncompleteRead), it becomes a guidance message. So it does not break through from a sub-agent to the parent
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


# ── ChatGPT plan (received through the stream) ──

PLAN_TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJwbGFuIn0.c2ln"  # made up
USAGE = {"input_tokens": 50, "output_tokens": 30, "input_tokens_details": {"cached_tokens": 10},
         "output_tokens_details": {"reasoning_tokens": 20}}
LINK = {"text": "Manage usage", "url": "https://chatgpt.com/settings/usage"}


def sse(*events) -> bytes:
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n".encode() for e in events)


def completed(output, usage=USAGE):
    return {"type": "response.completed", "response": {"status": "completed", "output": output, "usage": usage}}


@pytest.fixture
def plan(fake, monkeypatch):
    monkeypatch.setenv("RUDINEX_OPENAI_AUTH", "chatgpt")
    monkeypatch.setattr(chatgpt, "access_token", lambda: PLAN_TOKEN)
    fake.forgot = []
    monkeypatch.setattr(chatgpt, "forget_tokens", lambda: fake.forgot.append(True))
    return fake


def test_chatgpt_request_shape(plan):
    plan.reply(200, sse({"type": "response.created"}, {"type": "response.output_text.delta", "delta": "は"}, completed([message("はい")])))
    tools = [{"name": "list_files", "description": "一覧", "parameters": {"type": "object", "properties": {}, "required": []}}]
    out = call_openai([{"text": "台本"}], [{"role": "user", "text": "やって"}], tools, "gpt-6-luna")
    req = plan.requests[-1]
    assert req["path"] == "/responses" and req["headers"]["Authorization"] == f"Bearer {PLAN_TOKEN}"
    assert req["body"] == {
        "model": "gpt-6-luna", "instructions": "台本", "input": [{"role": "user", "content": "やって"}],
        "tools": [{"type": "namespace", "name": "rudinex", "description": "Rudinex のツール", "tools": [{"type": "function", **tools[0]}]}],
        "store": False, "include": ["reasoning.encrypted_content"], "stream": True,
    }
    assert out["text"] == "はい" and out["tool_calls"] == [] and out["finish_reason"] is None and out["plan"] is True
    assert out["usage"] == {"input": 50, "cached": 10, "written": 0, "output": 10, "thoughts": 20}
    assert out["raw"] == {"model": "gpt-6-luna", "via": "chatgpt", "output": [message("はい")]}


def test_chatgpt_namespace_call_parsed(plan):
    call = {"type": "function_call", "call_id": "c1", "namespace": "rudinex", "name": "read_file", "arguments": '{"path": "a"}'}
    plan.reply(200, sse(completed([call])))
    out = call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert out["tool_calls"] == [{"name": "read_file", "args": {"path": "a"}, "id": "c1"}]


def test_chatgpt_stream_cut(plan):
    plan.reply(200, sse({"type": "response.created"}, {"type": "response.output_text.delta", "delta": "途"}))
    with pytest.raises(BrainError, match="途中で切れました"):
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")


def test_chatgpt_incomplete(plan):
    plan.reply(200, sse({"type": "response.incomplete", "response": {
        "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": [message("途中")]}}))
    out = call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert out["text"] == "途中" and out["finish_reason"] == "incomplete（max_output_tokens）"


@pytest.mark.parametrize("status, body, expected, link", [
    (429, {"error": {"code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}}, "利用の上限に達しました", LINK),
    (403, {"error": {"code": "subscription_sharing_user_not_eligible", "message": "plan not eligible"}}, "plan not eligible", LINK),
    (503, {"error": {"code": "subscription_sharing_usage_unavailable", "message": "x"}}, "一時的にできません", None),
    (400, {"error": {"code": "subscription_sharing_unsupported_capability", "message": "x", "param": "tools"}}, "（tools）", None),
    (403, {"detail": "region"}, "ChatGPT からの返事（403）：region", None),
    (500, {"error": {"message": "oops"}}, "（500）", None),
    (200, sse({"type": "response.failed", "response": {"status": "failed", "error": {
        "code": "subscription_sharing_usage_limit_exceeded", "message": "m"}}}), "利用の上限に達しました", LINK),
    (200, sse({"type": "error", "code": "server_error", "message": "boom"}), "boom", None),
])
def test_chatgpt_errors_explained(plan, status, body, expected, link):
    plan.reply(status, body)
    with pytest.raises(BrainError) as e:
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert expected in str(e.value) and e.value.link == link and PLAN_TOKEN not in str(e.value)
    assert plan.forgot == []


def test_chatgpt_401_forgets_login(plan):
    plan.reply(401, {"detail": "Unauthorized"})
    with pytest.raises(BrainError) as e:
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert str(e.value) == chatgpt.EXPIRED and plan.forgot == [True]


def test_chatgpt_not_logged_in(plan, monkeypatch):
    def no_login():
        raise chatgpt.ChatGPTError(chatgpt.NOT_LOGGED_IN)
    monkeypatch.setattr(chatgpt, "access_token", no_login)
    with pytest.raises(BrainError) as e:
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert str(e.value) == chatgpt.NOT_LOGGED_IN and plan.requests == []


def test_to_input_skips_other_via():
    output = [{"type": "reasoning", "encrypted_content": "x"},
              {"type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}"}]
    history = [
        {"role": "assistant", "text": "", "raw": {"model": "gpt-6-luna", "via": "api_key", "output": output},
         "tool_calls": [{"name": "list_files", "args": {}, "id": "c1"}]},
        {"role": "tool", "name": "list_files", "result": "a", "id": "c1"},
    ]
    assert to_input(history, "gpt-6-luna")[:2] == output  # with the same connection, send it back as is
    assert to_input(history, "gpt-6-luna", via="chatgpt")[0] == {  # with a different key, the encrypted reasoning may not be readable
        "type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}", "namespace": "rudinex"}
    history[0]["raw"]["via"] = "chatgpt"  # the reverse is the same (switched from a ChatGPT plan to an API key)
    assert to_input(history, "gpt-6-luna", via="chatgpt")[:2] == output
    assert to_input(history, "gpt-6-luna")[0] == {"type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}"}
    history[0]["raw"] = {"model": "gpt-6-luna", "output": output}  # an old reply without via belongs to an API key
    assert to_input(history, "gpt-6-luna")[:2] == output


def test_to_input_rebuilt_calls_get_namespace_in_chatgpt():
    history = [
        {"role": "user", "text": "やって"},
        {"role": "assistant", "text": "", "raw": types.Content(role="model", parts=[]),
         "tool_calls": [{"name": "list_files", "args": {}, "id": None}]},
        {"role": "tool", "name": "list_files", "result": "a", "id": None},
    ]
    assert to_input(history, "gpt-6-luna", via="chatgpt")[1] == {
        "type": "function_call", "call_id": "call_1", "name": "list_files", "arguments": "{}", "namespace": "rudinex"}
    assert "namespace" not in to_input(history, "gpt-6-luna")[1]


def test_to_input_restored_history_with_summary():
    # make the conversation after a restart (no raw) into a form that can be sent as is
    history = [
        {"role": "user", "summary": True, "before": 10, "after": 1, "text": "（要約）"},
        {"role": "user", "text": "続けて"},
        {"role": "assistant", "text": "", "tool_calls": [{"name": "list_files", "args": {}, "id": "c1"}]},
        {"role": "tool", "name": "list_files", "result": "a.txt", "id": "c1"},
    ]
    assert to_input(history, "gpt-6.1-sol") == [
        {"role": "user", "content": "（要約）"},
        {"role": "user", "content": "続けて"},
        {"type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "c1", "output": "a.txt"},
    ]


def english(text: str) -> bool:
    from rudinex import lang
    return bool(text) and lang.JAPANESE.search(text) is None


@pytest.mark.parametrize("status, body", [
    (401, {"error": {"message": "Incorrect API key"}}),
    (429, {"error": {"message": "quota"}}),
    (404, {"error": {"message": "no model"}}),
    (500, b""),
])
def test_openai_errors_in_english(fake, monkeypatch, status, body):
    monkeypatch.setenv("RUDINEX_LANG", "en")
    fake.reply(status, body)
    with pytest.raises(BrainError) as e:
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert english(str(e.value)), str(e.value)


@pytest.mark.parametrize("status, body", [
    (429, {"error": {"code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}}),
    (503, {"error": {"code": "subscription_sharing_usage_unavailable", "message": "x"}}),
    (401, {"detail": "Unauthorized"}),
])
def test_chatgpt_plan_errors_in_english(plan, monkeypatch, status, body):
    monkeypatch.setenv("RUDINEX_LANG", "en")
    plan.reply(status, body)
    with pytest.raises(BrainError) as e:
        call_openai([], [{"role": "user", "text": "x"}], [], "gpt-6-luna")
    assert english(str(e.value)), str(e.value)
