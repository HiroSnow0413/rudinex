from datetime import date

import pytest
from google.auth.exceptions import RefreshError
from google.genai import errors, types

from rudinex.brain import PRICES, _explain, available_models, build_system_prompt, cost_usd, model_name, to_contents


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


def test_two_models_to_compare(monkeypatch):
    monkeypatch.delenv("RUDINEX_MODEL", raising=False)
    assert available_models() == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
    assert PRICES["gemini-3.5-flash-lite"] == (0.30, 0.03, 2.50)


def test_unknown_env_model_is_still_selectable(monkeypatch):
    monkeypatch.setenv("RUDINEX_MODEL", "my-model")
    assert available_models()[0] == "my-model"


def test_price_rises_on_2027_01_01():
    usage = {"input": 1_000_000, "cached": 0, "output": 0, "thoughts": 0}
    assert cost_usd(usage, "gemini-3.8-flash", today=date(2026, 12, 31)) == pytest.approx(0.75)
    assert cost_usd(usage, "gemini-3.8-flash", today=date(2027, 1, 1)) == pytest.approx(1.50)


def test_explain_missing_api_key():
    msg = _explain(ValueError("No API key was provided. Please pass a valid API key."))
    assert ".env" in msg and "GEMINI_API_KEY" in msg


def test_explain_invalid_api_key():
    e = errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}})
    assert "API キー" in _explain(e)


def test_explain_expired_login():
    assert "gcloud auth application-default login" in _explain(RefreshError("Reauthentication is needed"))


def test_os_hint_for_windows(tmp_path, monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Windows")
    assert "cmd.exe" in build_system_prompt(tmp_path)[0]["text"]


def test_explain_403_points_to_project_id(monkeypatch):
    # プロジェクトIDの打ち間違いは 403 で返ってくる。ログインだけでなく、ID を見直すよう案内する
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-typo-project")
    e = errors.ClientError(403, {"error": {"code": 403, "message": "Permission denied on resource project my-typo-project.", "status": "PERMISSION_DENIED"}})
    assert "GOOGLE_CLOUD_PROJECT（今は my-typo-project）" in _explain(e)


def test_rules_ask_for_plain_text(tmp_path):
    # 画面は Markdown を表示しないので、** や ### を使わないよう頼む
    assert "Markdown" in build_system_prompt(tmp_path)[0]["text"]


def test_agents_md_with_bom(tmp_path):
    (tmp_path / "AGENTS.md").write_text("ルール", encoding="utf-8-sig")
    assert build_system_prompt(tmp_path)[1]["text"] == "ルール"
