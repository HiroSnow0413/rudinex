import pytest
from google.genai import types

from rudinex import brain_anthropic, brain_openai
from rudinex.brain import BrainError, to_contents
from rudinex.brain_anthropic import call_claude, to_messages
from test_brain_openai import Fake

KEY = "sk-ant-test-0000"
THINK = {"type": "thinking", "thinking": "", "signature": "sig"}


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(brain_anthropic, "BASE_URL", f.url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    yield f
    f.server.shutdown()
    f.server.server_close()


def headers(req):
    return {k.lower(): v for k, v in req["headers"].items()}  # urllib changes the case of header names; HTTP ignores it


def reply(*content, stop="end_turn", **extra):
    return {"model": "claude-opus-5-5", "content": list(content), "stop_reason": stop, "stop_details": None, **extra}


def test_request_shape(fake):
    usage = {"input_tokens": 50, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20, "output_tokens": 30}
    fake.reply(200, reply(THINK, {"type": "text", "text": "はい"}, usage=usage))
    tools = [{"name": "list_files", "description": "一覧", "parameters": {"type": "object", "properties": {}, "required": []}}]
    out = call_claude([{"text": "台本1"}, {"text": "台本2"}], [{"role": "user", "text": "やって"}], tools, "claude-opus-5-5")
    req = fake.requests[-1]
    assert req["path"] == "/v1/messages"
    assert headers(req)["x-api-key"] == KEY and headers(req)["anthropic-version"] == "2026-10-21"
    assert headers(req)["anthropic-beta"] == "thinking-binding-controls-2026-08-01,server-side-fallback-2026-07-01"
    assert req["body"] == {
        "model": "claude-opus-5-5", "max_tokens": 16000, "system": "台本1\n\n台本2",
        "messages": [{"role": "user", "content": "やって"}],
        "tools": [{"name": "list_files", "description": "一覧", "input_schema": tools[0]["parameters"]}],
        "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
        "output_config": {"effort": "medium"}, "cache_control": {"type": "ephemeral"}, "fallbacks": "default",
    }
    assert out["text"] == "はい" and out["tool_calls"] == [] and out["finish_reason"] is None and "model" not in out
    assert out["usage"] == {"input": 170, "cached": 100, "written": 20, "output": 30, "thoughts": 0}
    assert out["raw"] == {"model": "claude-opus-5-5", "content": [THINK, {"type": "text", "text": "はい"}]}


def test_haiku_has_no_fallbacks_and_no_tools_sends_no_tools(fake):
    fake.reply(200, reply({"type": "text", "text": "ok"}))
    call_claude([{"text": "台本"}], [{"role": "user", "text": "x"}], [], "claude-haiku-5-5")
    req = fake.requests[-1]
    assert "fallbacks" not in req["body"] and "tools" not in req["body"]
    assert headers(req)["anthropic-beta"] == "thinking-binding-controls-2026-08-01"


def test_tool_calls_parsed(fake):
    fake.reply(200, reply(THINK, {"type": "tool_use", "id": "toolu_a", "name": "read_file", "input": {"path": "a.txt"}},
                          {"type": "tool_use", "id": "toolu_b", "name": "list_files", "input": None}, stop="tool_use"))
    out = call_claude([], [{"role": "user", "text": "x"}], [], "claude-opus-5-5")
    assert out["tool_calls"] == [{"name": "read_file", "args": {"path": "a.txt"}, "id": "toolu_a"},
                                 {"name": "list_files", "args": {}, "id": "toolu_b"}]
    assert out["text"] == "" and out["finish_reason"] is None
    assert out["usage"] == {"input": 0, "cached": 0, "written": 0, "output": 0, "thoughts": 0}  # no usage in the reply


@pytest.mark.parametrize("details, expected", [({"type": "refusal", "category": "cyber"}, "cyber"), (None, "安全のため")])
def test_refusal_drops_partial_output(fake, details, expected):
    fake.reply(200, reply({"type": "text", "text": "途中まで"}, {"type": "tool_use", "id": "t", "name": "x", "input": {}},
                          stop="refusal", stop_details=details))
    out = call_claude([], [{"role": "user", "text": "x"}], [], "claude-haiku-5-5")
    assert out["text"] == "" and out["tool_calls"] == [] and out["raw"] is None
    assert expected in out["finish_reason"]


def test_max_tokens_drops_cut_off_output(fake):
    fake.reply(200, reply({"type": "text", "text": "書きます"},
                          {"type": "tool_use", "id": "t", "name": "write_file", "input": {"path": "a.py"}}, stop="max_tokens"))
    out = call_claude([], [{"role": "user", "text": "x"}], [], "claude-opus-5-5")
    assert out["text"] == "" and out["tool_calls"] == [] and out["raw"] is None  # a cut-off call could write half a file
    assert "長さの上限" in out["finish_reason"]


def test_to_messages_skips_blank_text_and_thinking_only_turns():
    history = [
        {"role": "user", "text": "x"},
        {"role": "assistant", "text": " \n", "raw": None, "tool_calls": [{"name": "list_files", "args": {}, "id": "c1"}]},
        {"role": "tool", "name": "list_files", "result": "a", "id": "c1"},
        {"role": "assistant", "text": "", "tool_calls": [], "raw": {"model": "claude-opus-5-5", "content": [THINK]}},
        {"role": "user", "text": "次"},
    ]
    assert to_messages(history)[1:3] == [  # Claude rejects whitespace-only text, and a turn with only thinking in it
        {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": "list_files", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "a"}]},
    ]
    assert to_messages(history)[3] == {"role": "user", "content": "次"}


def test_fallback_model_is_reported(fake):
    fake.reply(200, {**reply({"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-4-8"}},
                             {"type": "text", "text": "答え"}),
                     "model": "claude-opus-4-8", "usage": {"input_tokens": 5, "output_tokens": 5,
                                                           "iterations": [{"type": "message"}, {"type": "fallback_message"}]}})
    out = call_claude([], [{"role": "user", "text": "x"}], [], "claude-opus-5-5")
    assert out["text"] == "答え" and out["model"] == "claude-opus-4-8"
    assert out["raw"]["content"][0]["type"] == "fallback"  # kept where it appeared, for the next turn


def test_missing_key(fake, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    with pytest.raises(BrainError, match="Anthropic の API キーがありません"):
        call_claude([], [{"role": "user", "text": "x"}], [], "claude-opus-5-5")
    assert fake.requests == []


@pytest.mark.parametrize("status, body, expected", [
    (401, {"type": "error", "error": {"type": "authentication_error", "message": f"invalid x-api-key {KEY}"}}, "API キーが正しくありません（401）"),
    (402, {"type": "error", "error": {"type": "billing_error", "message": "billing"}}, "（402）"),
    (429, {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}, "（429）"),
    (404, {"type": "error", "error": {"type": "not_found_error", "message": "model: x"}}, "モデルが見つかりません（404）"),
    (529, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}, "混んでいます（529）"),
    (500, b"<html>oops</html>", "500"),
    (400, {"type": "error", "error": {"type": "invalid_request_error", "message": "credit balance is too low"}}, "credit balance is too low"),
])
def test_errors_explained(fake, status, body, expected):
    fake.reply(status, body)
    with pytest.raises(BrainError) as e:
        call_claude([], [{"role": "user", "text": "x"}], [], "claude-opus-5-5")
    assert expected in str(e.value) and KEY not in str(e.value) and "None" not in str(e.value)


def test_to_messages_rebuilds_gemini_turn_with_ids():
    raw = types.Content(role="model", parts=[types.Part(text="見ます")])
    history = [
        {"role": "user", "text": "やって"},
        {"role": "assistant", "text": "見ます", "raw": raw,
         "tool_calls": [{"name": "list_files", "args": {}, "id": None}, {"name": "read_file", "args": {"path": "a"}, "id": None}]},
        {"role": "tool", "name": "list_files", "result": "a", "id": None},
        {"role": "tool", "name": "read_file", "result": "", "id": None},
        {"role": "assistant", "text": "", "tool_calls": [], "raw": None},  # an empty reply (for example, refused) is not sent
        {"role": "user", "text": "次"},
    ]
    assert to_messages(history) == [
        {"role": "user", "content": "やって"},
        {"role": "assistant", "content": [{"type": "text", "text": "見ます"},
                                          {"type": "tool_use", "id": "toolu_1", "name": "list_files", "input": {}},
                                          {"type": "tool_use", "id": "toolu_2", "name": "read_file", "input": {"path": "a"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "a"},  # one message, so it keeps calling in parallel
                                     {"type": "tool_result", "tool_use_id": "toolu_2"}]},  # an empty result is sent without content
        {"role": "user", "content": "次"},
    ]


def test_to_messages_replays_claude_content_and_rebuilds_others():
    content = [THINK, {"type": "tool_use", "id": "toolu_a", "name": "list_files", "input": {}}]
    history = [
        {"role": "user", "text": "x"},
        {"role": "assistant", "text": "", "raw": {"model": "claude-haiku-5-5", "content": content},
         "tool_calls": [{"name": "list_files", "args": {}, "id": "toolu_a"}]},
        {"role": "tool", "name": "list_files", "result": "a", "id": "toolu_a"},
        {"role": "assistant", "text": "どうぞ", "raw": {"model": "gpt-6-luna", "output": [{"type": "reasoning"}]}, "tool_calls": []},
    ]
    sent = to_messages(history)
    assert sent[1] == {"role": "assistant", "content": content}  # even to another Claude model; the API drops what it cannot read
    assert sent[3] == {"role": "assistant", "content": [{"type": "text", "text": "どうぞ"}]}
    # Claude's reply is rebuilt for the other providers, not sent as it is
    assert brain_openai.to_input(history, "gpt-6-luna")[1] == {"type": "function_call", "call_id": "toolu_a", "name": "list_files", "arguments": "{}"}
    assert to_contents(history)[1].parts[0].function_call.name == "list_files"
