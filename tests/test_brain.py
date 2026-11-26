import pytest
from google.genai import types

from rudinex.brain import PRICES, build_system_prompt, cost_usd, model_name, to_contents


def test_to_contents_groups_tool_results_and_keeps_raw():
    raw = types.Content(
        role="model",
        parts=[types.Part(function_call=types.FunctionCall(name="list_files", args={}), thought_signature=b"sig")],
    )
    h = [
        {"role": "user", "text": "hi"},
        {"role": "assistant", "text": "", "tool_calls": [{"name": "list_files", "args": {}}], "raw": raw},
        {"role": "tool", "name": "list_files", "result": "a.txt"},
    ]
    c = to_contents(h)
    assert [x.role for x in c] == ["user", "model", "user"]
    assert c[1] is raw  # 思考の署名を失わない
    assert c[2].parts[0].function_response.name == "list_files"


def test_to_contents_without_raw_rebuilds_model_turn():
    h = [{"role": "assistant", "text": "こんにちは", "tool_calls": [], "raw": None}]
    c = to_contents(h)
    assert c[0].role == "model" and c[0].parts[0].text == "こんにちは"


def test_cost_uses_cache_rate(monkeypatch):
    monkeypatch.setitem(PRICES, "m", (1.0, 0.1, 10.0))
    usage = {"input": 1_000_000, "cached": 500_000, "output": 100_000, "thoughts": 100_000}
    assert cost_usd(usage, "m") == pytest.approx(0.5 * 1.0 + 0.5 * 0.1 + 0.2 * 10.0)
    assert cost_usd(usage, "unknown-model") is None


def test_system_prompt_sections(tmp_path):
    (tmp_path / "AGENTS.md").write_text("ルールA")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills/w.md").write_text("---\nname: weather-app\ndescription: 天気\n---\nBODY-MARKER\n")
    sections = build_system_prompt(tmp_path)
    assert [s["kind"] for s in sections] == ["rules", "agents_md", "skills_index"]
    assert "ルールA" in sections[1]["text"]
    assert "weather-app" in sections[2]["text"] and "BODY-MARKER" not in sections[2]["text"]  # 本文はまだ入れない


def test_system_prompt_without_agents_md(tmp_path):
    assert [s["kind"] for s in build_system_prompt(tmp_path)] == ["rules"]


def test_model_name_default(monkeypatch):
    monkeypatch.delenv("RUDINEX_MODEL", raising=False)
    assert model_name() == "gemini-3.8-flash"
