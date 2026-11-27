import os
import sys
import threading
import time

import pytest

from rudinex import tools
from rudinex.parts import load_skills
from rudinex.tools import DECLARATIONS, ToolEnv, run_tool


def env(tmp_path, approve=True, confirm=True, events=None):
    return ToolEnv(
        tmp_path,
        ask=lambda kind, detail: approve,
        settings={"confirm_write": confirm},
        emit=lambda name, data: events.append((name, data)) if events is not None else None,
    )


def test_declarations_order():
    names = [d["name"] for d in DECLARATIONS]
    assert names == ["list_files", "read_file", "write_file", "run_command", "use_skill", "delegate"]


def test_write_then_read(tmp_path):
    assert "書き込みました" in run_tool("write_file", {"path": "a.txt", "content": "hi"}, env(tmp_path))
    assert run_tool("read_file", {"path": "a.txt"}, env(tmp_path)) == "hi"


def test_write_denied(tmp_path):
    out = run_tool("write_file", {"path": "a.txt", "content": "hi"}, env(tmp_path, approve=False))
    assert "拒否" in out and not (tmp_path / "a.txt").exists()


def test_write_without_confirm_skips_ask(tmp_path):
    out = run_tool("write_file", {"path": "a.txt", "content": "hi"}, env(tmp_path, approve=False, confirm=False))
    assert "書き込みました" in out and (tmp_path / "a.txt").read_text() == "hi"


def test_list_files(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub/b.txt").write_text("x")
    out = run_tool("list_files", {}, env(tmp_path))
    assert "sub/b.txt" in out


def test_outside_path_is_error_not_exception(tmp_path):
    events = []
    assert run_tool("read_file", {"path": "../x"}, env(tmp_path, events=events)).startswith("エラー")
    assert events[0][0] == "sandbox_blocked"


def test_run_command_denied_does_not_run(tmp_path):
    out = run_tool("run_command", {"command": "echo hi > made.txt"}, env(tmp_path, approve=False))
    assert "拒否" in out and not (tmp_path / "made.txt").exists()


def test_run_command_runs_in_workspace(tmp_path):
    out = run_tool("run_command", {"command": "echo hi > made.txt"}, env(tmp_path))
    assert "終了コード: 0" in out and (tmp_path / "made.txt").exists()


def test_run_command_stdin_closed(tmp_path):
    out = run_tool("run_command", {"command": f'"{sys.executable}" -c "input()"'}, env(tmp_path))
    assert "EOFError" in out  # 入力待ちで止まらない


def test_long_result_truncated(tmp_path):
    (tmp_path / "big.txt").write_text("x" * 20_000)
    out = run_tool("read_file", {"path": "big.txt"}, env(tmp_path))
    assert len(out) < 10_500 and "切り詰め" in out


def test_unknown_tool_and_missing_args(tmp_path):
    assert run_tool("nope", {}, env(tmp_path)).startswith("エラー")
    assert run_tool("read_file", {}, env(tmp_path)).startswith("エラー")


def test_skills_frontmatter(tmp_path):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills/w.md").write_text("---\nname: weather-app\ndescription: 天気アプリの作り方\n---\n本文です\n")
    skill = load_skills(tmp_path)["weather-app"]
    assert (skill["description"], skill["body"], skill["legacy"]) == ("天気アプリの作り方", "本文です\n", True)
    events = []
    assert "本文です" in run_tool("use_skill", {"name": "weather-app"}, env(tmp_path, events=events))
    assert events[0][0] == "skill_loaded" and events[0][1]["name"] == "weather-app"
    assert run_tool("use_skill", {"name": "none"}, env(tmp_path)).startswith("エラー")


@pytest.mark.skipif(os.name == "nt", reason="POSIX のプロセスグループの確認")
def test_timeout_kills_child_processes(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "COMMAND_TIMEOUT", 1)
    start = time.time()
    out = run_tool("run_command", {"command": "sleep 5; echo done"}, env(tmp_path))
    assert "止めました" in out and time.time() - start < 4  # 孫の sleep が出力をつかんだまま固まらない


def test_decode_falls_back_for_cp932_output():
    # 日本語版 Windows の cmd.exe は cp932 で出力する。UTF-8 で読めなければ OS の文字コードで読み直す
    assert tools._decode("こんにちは".encode("cp932"), fallback="cp932") == "こんにちは"
    assert tools._decode("日本語".encode("utf-8"), fallback="cp932") == "日本語"


def test_child_python_writes_utf8(tmp_path):
    out = run_tool("run_command", {"command": f'"{sys.executable}" -c "import sys; print(sys.flags.utf8_mode)"'}, env(tmp_path))
    assert "--- 出力 ---\n1" in out


def test_skill_file_with_bom(tmp_path):
    # Windows のメモ帳などは、ファイルの先頭に BOM を付けることがある
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills/w.md").write_text("---\nname: w\ndescription: d\n---\n本文\n", encoding="utf-8-sig")
    assert load_skills(tmp_path)["w"]["description"] == "d"


@pytest.mark.skipif(os.name == "nt", reason="POSIX のシェルで確認")
def test_stop_interrupts_running_command(tmp_path):
    e = env(tmp_path)
    e.stop = threading.Event()
    threading.Timer(0.5, e.stop.set).start()
    start = time.time()
    out = run_tool("run_command", {"command": "echo partial; sleep 5"}, e)
    assert "停止" in out and "partial" in out and time.time() - start < 4


@pytest.mark.skipif(os.name == "nt", reason="POSIX のシェルで確認")
def test_timeout_keeps_partial_output(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "COMMAND_TIMEOUT", 1)
    out = run_tool("run_command", {"command": "echo partial; sleep 5"}, env(tmp_path))
    assert "止めました" in out and "partial" in out


def test_write_file_tells_screen_where_it_wrote(tmp_path):
    # 画面が［開く］を出せるように、書いた場所を知らせる（./ などは付けずに）
    events = []
    run_tool("write_file", {"path": "./app/index.html", "content": "<p>hi</p>"}, env(tmp_path, confirm=False, events=events))
    assert ("file_written", {"agent": "main", "path": "app/index.html"}) in events


def test_skills_come_from_rules_folder(tmp_path):
    # 作業フォルダが workspace の中のフォルダでも、スキルは workspace の直下から読む
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "w.md").write_text("---\nname: w\ndescription: d\n---\n本文\n", encoding="utf-8")
    sub = tmp_path / "weather"
    sub.mkdir()
    e = ToolEnv(sub, ask=lambda kind, detail: True, settings={}, emit=lambda name, data: None, rules=tmp_path)
    assert run_tool("use_skill", {"name": "w"}, e) == "本文\n"


def folder_skill(root):
    """skills/w/SKILL.md と、その資料 ref/a.md。隣に、別のスキル other も置く。"""
    for rel, text in {
        "skills/w/SKILL.md": "---\nname: w\ndescription: d\nmetadata:\n  icon: scroll\n---\n本文\n",
        "skills/w/ref/a.md": "資料の中身",
        "skills/other/SKILL.md": "---\nname: other\ndescription: d\n---\n別のスキル\n",
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def test_use_skill_lists_folder_files(tmp_path):
    folder_skill(tmp_path)
    out = run_tool("use_skill", {"name": "w"}, env(tmp_path))
    assert out.startswith("本文\n") and out.rstrip().endswith("ref/a.md")


def test_use_skill_reads_file_in_folder(tmp_path):
    folder_skill(tmp_path)
    events = []
    assert run_tool("use_skill", {"name": "w", "file": "ref/a.md"}, env(tmp_path, events=events)) == "資料の中身"
    assert ("skill_loaded", {"agent": "main", "name": "w", "file": "ref/a.md", "chars": 5, "icon": "scroll"}) in events


@pytest.mark.parametrize("file", ["../other/SKILL.md", "/etc/hosts"])
def test_use_skill_file_outside_blocked(tmp_path, file):
    folder_skill(tmp_path)
    events = []
    out = run_tool("use_skill", {"name": "w", "file": file}, env(tmp_path, events=events))
    assert out.startswith("エラー") and "別のスキル" not in out
    assert ("sandbox_blocked", {"agent": "main", "path": file}) in events


def test_use_skill_file_on_legacy(tmp_path):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills/w.md").write_text("---\nname: w\ndescription: d\n---\n本文\n", encoding="utf-8")
    out = run_tool("use_skill", {"name": "w", "file": "a.md"}, env(tmp_path))
    assert out.startswith("エラー") and "1つのファイル" in out
