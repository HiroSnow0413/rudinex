"""Reading the work folder's TODO.md for the room's board (docs/design-todo.md)."""
import pytest

from rudinex import todo


def test_no_file(tmp_path):
    assert todo.read(tmp_path) == {"exists": False, "text": "", "done": 0, "total": 0, "cut": False}


def test_counts_checked_and_unchecked_items(tmp_path):
    (tmp_path / "TODO.md").write_text("# メモアプリ\n\n- [x] 画面\n- [ ] 追加\n  * [X] 保存\n- 書き方のメモ\n", encoding="utf-8")
    got = todo.read(tmp_path)
    assert got["exists"] and (got["done"], got["total"]) == (2, 3) and not got["cut"]
    assert got["text"].startswith("# メモアプリ")


def test_only_the_top_of_a_huge_file(tmp_path):
    (tmp_path / "TODO.md").write_text("- [ ] a\n" * 20000, encoding="utf-8")  # 160 KB
    got = todo.read(tmp_path)
    assert got["cut"] and len(got["text"].encode()) <= todo.MAX_BYTES and got["total"] == todo.MAX_BYTES // 8


def test_link_to_outside_is_not_read(tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("- [ ] secret plan\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    try:
        (ws / "TODO.md").symlink_to(outside)
    except OSError:
        pytest.skip("cannot make links here")
    assert todo.read(ws)["exists"] is False


def test_a_folder_named_todo_is_not_a_file(tmp_path):
    (tmp_path / "TODO.md").mkdir()
    assert todo.read(tmp_path)["exists"] is False


def test_keys_are_hidden(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyTESTVALUE123456")
    (tmp_path / "TODO.md").write_text("- [ ] key is AIzaSyTESTVALUE123456\n", encoding="utf-8")
    assert "AIzaSyTESTVALUE123456" not in todo.read(tmp_path)["text"]


def test_a_pipe_named_todo_does_not_hang(tmp_path):
    import os
    import threading

    if not hasattr(os, "mkfifo"):
        pytest.skip("no named pipes here")
    os.mkfifo(tmp_path / "TODO.md")
    got = {}
    reader = threading.Thread(target=lambda: got.update(todo.read(tmp_path)), daemon=True)
    reader.start()
    reader.join(2)
    assert not reader.is_alive() and got["exists"] is False
