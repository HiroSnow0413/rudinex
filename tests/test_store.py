"""残すファイルの書き方と、壊れていたときの残し方（store.py）。"""

import json
import os
import threading

import pytest

from rudinex import chatgpt, conversation, folders, mcp_servers, store

posix = pytest.mark.skipif(os.name == "nt", reason="Windows には、この形の権限がない")


def broken_file(tmp_path, kind):
    """壊れたファイルの置き場所と、それを読む関数。"""
    path, read = {
        "会話": (conversation.path_for(tmp_path), lambda: conversation.load(tmp_path)),
        "手元のプロジェクト": (folders.STORE, folders.projects),
        "外のサーバー": (mcp_servers.STORE, mcp_servers.load),
    }[kind]
    path.parent.mkdir(parents=True, exist_ok=True)
    return path, read


@pytest.mark.parametrize("kind", ["会話", "手元のプロジェクト", "外のサーバー"])
def test_a_second_broken_file_does_not_erase_the_first(tmp_path, kind):
    path, read = broken_file(tmp_path, kind)
    for text in ("{first", "{second", "{third"):
        path.write_text(text)
        read()
    kept = {p.name: p.read_text() for p in path.parent.glob(f"{path.stem}.broken*")}
    assert kept == {f"{path.stem}.broken.json": "{first", f"{path.stem}.broken-2.json": "{second", f"{path.stem}.broken-3.json": "{third"}


def test_the_screen_is_told_the_name_that_was_really_used(tmp_path):
    for kind, told in [("会話", lambda: conversation.load(tmp_path)["broken"]), ("外のサーバー", lambda: mcp_servers.load()[1])]:
        path, _ = broken_file(tmp_path, kind)
        for name in (f"{path.stem}.broken.json", f"{path.stem}.broken-2.json"):
            path.write_text("{")
            assert told() == str(path.with_name(name))


def test_an_old_conversation_kept_aside_is_not_erased_by_the_next(tmp_path):
    (tmp_path / "weather").mkdir()
    for text in ("前の1", "前の2"):  # 移り先にもう会話がある
        conversation.save(tmp_path, folder=tmp_path / "weather", earlier=[], history=[], context=None)
        path = conversation.path_for(tmp_path)
        path.write_text(json.dumps({"version": 1, "folder": "weather", "history": [{"role": "user", "text": text}]}))
        assert conversation.migrate(tmp_path, ["weather"]) == tmp_path / "weather"
    kept = [json.loads(p.read_text())["history"][0]["text"] for p in sorted(path.parent.glob(f"{path.stem}.old*"))]
    assert sorted(kept) == ["前の1", "前の2"]


@posix
def test_a_file_that_cannot_be_renamed_stays(tmp_path):
    path = tmp_path / "keep" / "a.json"
    path.parent.mkdir()
    path.write_text("{")
    path.parent.chmod(0o500)
    try:
        assert store.set_aside(path) == path and path.read_text() == "{"
    finally:
        path.parent.chmod(0o700)


@posix
def test_write_is_private(tmp_path):
    path = tmp_path / "new" / "a.json"
    store.write(path, {"a": "日本語"}, ensure_ascii=False)
    assert path.read_text(encoding="utf-8") == '{"a": "日本語"}'
    assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("bad", [{"a": object()}, {"a": "\ud800"}])
def test_a_failed_write_keeps_the_old_file_and_leaves_nothing(tmp_path, bad):
    path = tmp_path / "a.json"
    store.write(path, {"a": 1})
    with pytest.raises((TypeError, ValueError)):
        store.write(path, bad, ensure_ascii=False)
    assert json.loads(path.read_text()) == {"a": 1} and os.listdir(tmp_path) == ["a.json"]


@posix  # Windows は、読んでいる間の置き換えを断る
@pytest.mark.parametrize("kind", ["会話", "手元のプロジェクト", "外のサーバー", "ChatGPT"])
def test_writing_at_the_same_time_does_not_mix(tmp_path, kind):
    """同時に書いても、失敗しないし、混ざったファイルにならない。"""
    path, save = {
        "会話": (conversation.path_for(tmp_path), lambda n: conversation.save(tmp_path, folder=tmp_path, earlier=[], context=None,
                                                                        history=[{"role": "user", "text": "x" * 4000 * n}])),
        "手元のプロジェクト": (folders.STORE, lambda n: folders.remember(tmp_path / f"p{n}")),
        "外のサーバー": (mcp_servers.STORE, lambda n: mcp_servers.save({"a": {"type": "stdio", "command": ["x" * 4000 * n], "env": {}}})),
        "ChatGPT": (chatgpt.STORE, lambda n: chatgpt.save({"models": ["x" * 4000 * n]})),
    }[kind]
    save(1)
    problems = []

    def work(n):
        try:
            for _ in range(40):
                save(n)
                json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            problems.append(repr(e)[:200])

    threads = [threading.Thread(target=work, args=(n,)) for n in range(1, 7)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert problems == [] and [p.name for p in path.parent.glob("*.tmp")] == []
    if kind == "手元のプロジェクト":  # 読んでから書くまでの間に、ほかの人が足したものを消さない
        assert len(folders.projects()) == 6
