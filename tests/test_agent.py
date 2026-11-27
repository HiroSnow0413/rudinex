import threading

import pytest

from rudinex.agent import run_agent
from rudinex.brain import BrainError
from rudinex.safety import Approvals


def reply(text="", tool_calls=()):
    return {
        "text": text,
        "tool_calls": [dict(c) for c in tool_calls],
        "raw": None,
        "usage": {"input": 100, "cached": 0, "output": 10, "thoughts": 0},
    }


def deps(tmp_path, events=None):
    events = events if events is not None else []
    emit = lambda name, data: events.append((name, data))  # noqa: E731
    return {
        "emit": emit,
        "approvals": Approvals(emit),
        "settings": {"confirm_write": False},
        "stop": threading.Event(),
        "workspace": tmp_path,
    }


def test_tool_then_answer(tmp_path):
    replies = iter([reply(tool_calls=[{"name": "list_files", "args": {}}]), reply(text="できました")])
    h = []
    out = run_agent("やって", h, **deps(tmp_path), call=lambda s, hist, t, m: next(replies))
    assert out == "できました"
    assert [x["role"] for x in h] == ["user", "assistant", "tool", "assistant"]


def test_events_for_ui(tmp_path):
    events = []
    replies = iter([reply(tool_calls=[{"name": "list_files", "args": {}}]), reply(text="できました")])
    run_agent("やって", [], **deps(tmp_path, events), call=lambda s, hist, t, m: next(replies))
    names = [e[0] for e in events]
    for expected in ["step", "thinking", "usage", "context", "tool_start", "tool_end", "done"]:
        assert expected in names
    ctx = next(e[1] for e in events if e[0] == "context")
    assert sum(s["tokens"] for s in ctx["sections"]) == ctx["total"] == 100  # 内訳の合計は API の実数と一致


def test_step_limit(tmp_path):
    events = []
    always_tool = lambda s, h, t, m: reply(tool_calls=[{"name": "list_files", "args": {}}])  # noqa: E731
    run_agent("x", [], **deps(tmp_path, events), call=always_tool, max_steps=3)
    assert [e for e in events if e[0] == "step"][-1][1]["step"] == 3
    assert events[-1][0] == "limit"


def test_stop_before_next_step(tmp_path):
    events = []
    d = deps(tmp_path, events)
    d["stop"].set()
    run_agent("x", [], **d, call=lambda *a: pytest.fail("呼ばれてはいけない"))
    assert events[-1][0] == "stopped"


def test_brain_error_is_reported(tmp_path):
    events = []

    def broken(*a):
        raise BrainError("ログインしてください")

    run_agent("x", [], **deps(tmp_path, events), call=broken)
    assert events[-1] == ("error", {"agent": "main", "message": "ログインしてください"})


def test_delegate_runs_child_with_fresh_history(tmp_path):
    seen = []

    def call(s, hist, tools, model):
        seen.append((len(hist), [t["name"] for t in tools]))
        if len(seen) == 1:
            return reply(tool_calls=[{"name": "delegate", "args": {"task": "調べて"}}])
        if len(seen) == 2:
            return reply(text="子の報告")
        return reply(text="親の答え")

    h = []
    events = []
    run_agent("x", h, **deps(tmp_path, events), call=call)
    assert seen[1][0] == 1 and "delegate" not in seen[1][1]  # 子は空の履歴に task だけ。孫は作れない
    assert h[2]["role"] == "tool" and h[2]["name"] == "delegate" and h[2]["result"] == "子の報告"
    assert ("sub_start", {"agent": "sub", "task": "調べて"}) in events


def test_model_from_settings_is_used_and_reported(tmp_path):
    events = []
    d = deps(tmp_path, events)
    d["settings"]["model"] = "gemini-3.5-flash-lite"
    used = []
    run_agent("x", [], **d, call=lambda s, h, t, m: used.append(m) or reply(text="ok"))
    assert used == ["gemini-3.5-flash-lite"]
    usage = next(e[1] for e in events if e[0] == "usage")
    assert usage["model"] == "gemini-3.5-flash-lite" and usage["cost_usd"] is not None


def test_empty_reply_is_reported(tmp_path):
    events = []
    empty = {**reply(text=""), "finish_reason": "SAFETY"}
    run_agent("x", [], **deps(tmp_path, events), call=lambda s, h, t, m: empty)
    assert events[-1][0] == "error" and "SAFETY" in events[-1][1]["message"]


def test_delegate_without_task_does_not_start_child(tmp_path):
    events = []
    replies = iter([reply(tool_calls=[{"name": "delegate", "args": {}}]), reply(text="ok")])
    h = []
    run_agent("x", h, **deps(tmp_path, events), call=lambda s, hist, t, m: next(replies))
    assert "sub_start" not in [e[0] for e in events]
    assert h[2]["result"].startswith("エラー")


def test_tools_skipped_after_stop_are_not_announced(tmp_path):
    events = []
    d = deps(tmp_path, events)

    def emit(name, data):
        events.append((name, data))
        if name == "tool_end":
            d["stop"].set()  # 1つ目の道具が終わったところで停止が押された

    d["emit"] = emit
    two = reply(tool_calls=[{"name": "list_files", "args": {}}, {"name": "list_files", "args": {}}])
    h = []
    run_agent("x", h, **d, call=lambda s, hist, t, m: two)
    assert [e[0] for e in events].count("tool_start") == 1
    assert [x["role"] for x in h].count("tool") == 2  # 呼び出しの数だけ結果を返す（Gemini の決まり）
    assert events[-1][0] == "stopped"


def test_sub_reports_last_text_at_step_limit(tmp_path):
    def call(s, hist, tools, model):
        if hist[0]["text"] == "x":  # 親
            return reply(tool_calls=[{"name": "delegate", "args": {"task": "調べて"}}]) if len(hist) == 1 else reply(text="親の答え")
        return reply(text=f"途中の報告{len(hist)}", tool_calls=[{"name": "list_files", "args": {}}])  # 子は道具を使い続ける

    h = []
    run_agent("x", h, **deps(tmp_path), call=call)
    assert "途中の報告9" in h[2]["result"] and "上限" in h[2]["result"]


def test_agents_md_comes_from_rules_folder(tmp_path):
    # 作業フォルダが workspace の中のフォルダでも、AGENTS.md は workspace の直下から読む（同僚も同じ）
    (tmp_path / "AGENTS.md").write_text("クラスのルール", encoding="utf-8")
    sub = tmp_path / "weather"
    sub.mkdir()
    systems = []

    def call(system, hist, tools, model):
        systems.append(system)
        if hist[0]["text"] == "x":  # 親：まず同僚に任せ、報告が来たら答える
            return reply(tool_calls=[{"name": "delegate", "args": {"task": "調べて"}}]) if len(hist) == 1 else reply(text="できました")
        return reply(text="報告")

    run_agent("x", [], **{**deps(sub), "rules": tmp_path}, call=call)
    assert len(systems) == 3
    assert all(any(s["text"] == "クラスのルール" for s in system) for system in systems)
    assert all("直下" in system[0]["text"] for system in systems)  # weather の中にいることも、親と同僚の両方に伝える
