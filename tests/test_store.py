"""How the saved files are written, and how they are kept when broken (store.py)."""

import json
import os
import threading
import time

import pytest

from rudinex import chatgpt, conversation, folders, mcp_servers, store

posix = pytest.mark.skipif(os.name == "nt", reason="Windows には、この形の権限がない")


def broken_file(tmp_path, kind):
    """Where broken files are put, and the function that reads them."""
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
    for text in ("前の1", "前の2"):  # there is already a conversation at the destination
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


def test_a_link_to_nowhere_is_not_overwritten(tmp_path):
    (tmp_path / "a.json").write_text("{")
    try:
        (tmp_path / "a.broken.json").symlink_to(tmp_path / "gone")
    except OSError:
        pytest.skip("リンクを作れない")
    assert store.set_aside(tmp_path / "a.json") == tmp_path / "a.broken-2.json"


def test_a_file_that_cannot_be_renamed_is_copied(tmp_path, monkeypatch):
    """On Windows, renaming can fail while another program has the file open. Take a copy so it is not lost at the next save."""
    path = tmp_path / "a.json"
    path.write_text("{first")
    monkeypatch.setattr(store.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("使用中")))
    assert store.set_aside(path) == tmp_path / "a.broken.json"
    monkeypatch.undo()
    store.write(path, {})
    assert (tmp_path / "a.broken.json").read_text() == "{first"


@pytest.mark.parametrize("times", [2, 30])
def test_a_copy_is_made_only_once(tmp_path, monkeypatch, times):
    path = tmp_path / "a.json"
    path.write_text("{first")
    monkeypatch.setattr(store.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("使用中")))
    assert {store.set_aside(path) for _ in range(times)} == {tmp_path / "a.broken.json"}
    path.write_text("{second")
    assert {store.set_aside(path) for _ in range(times)} == {tmp_path / "a.broken-2.json"}
    path.write_text("{first")
    assert store.set_aside(path) == tmp_path / "a.broken.json" and sorted(os.listdir(tmp_path)) == ["a.broken-2.json", "a.broken.json", "a.json"]


@posix
def test_a_copy_is_private_and_whole(tmp_path, monkeypatch):
    path = tmp_path / "a.json"
    path.write_text("{first")
    path.chmod(0o644)
    monkeypatch.setattr(store.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("使用中")))
    assert store.set_aside(path).stat().st_mode & 0o777 == 0o600
    path.write_text("{second")
    real = os.open

    def full(p, *a, **k):
        fd = real(p, *a, **k)
        if "broken" in str(p):
            os.close(fd)
            return real(tmp_path / "a.json", os.O_RDONLY)  # cannot write (disk full)
        return fd

    monkeypatch.setattr(store.os, "open", full)
    assert store.set_aside(path) == path and "a.broken-2.json" not in os.listdir(tmp_path), os.listdir(tmp_path)


def test_write_waits_while_the_file_is_in_use(tmp_path, monkeypatch):
    """Windows refuses a replacement while another program is reading. Wait a little and try again."""
    path, left, real = tmp_path / "a.json", [3], os.replace

    def busy(a, b):
        if left[0]:
            left[0] -= 1
            raise PermissionError("使用中")
        real(a, b)

    monkeypatch.setattr(store.os, "replace", busy)
    store.write(path, {"a": 1})
    assert json.loads(path.read_text()) == {"a": 1} and os.listdir(tmp_path) == ["a.json"]
    left[0] = 99
    with pytest.raises(PermissionError):
        store.write(path, {"a": 2})
    assert json.loads(path.read_text()) == {"a": 1} and os.listdir(tmp_path) == ["a.json"]


def test_write_uses_the_same_disk_and_utf8(tmp_path, monkeypatch):
    """Writing to a different disk cannot replace."""
    monkeypatch.setattr(store.tempfile, "tempdir", str(tmp_path / "gone"))
    store.write(tmp_path / "a.json", {"a": "日本語"}, ensure_ascii=False)
    assert "日本語" in (tmp_path / "a.json").read_bytes().decode("utf-8")


def test_an_old_half_written_file_is_cleaned(tmp_path):
    """If stopped partway through writing, a temporary file is left. It may contain a token, so delete it at the next write (but not one that someone is writing right now)."""
    old, now, other = tmp_path / "a.json.abcd_123.tmp", tmp_path / "a.json.efgh4567.tmp", tmp_path / "b.json.abcd1234.tmp"
    mine = [tmp_path / n for n in ("a.json.tmp", "a.json.bak.tmp", "a.json-old.tmp", "a.jsonx.tmp", "a.json.x1y2z3w4v5.tmp", "a.json.abcd1234.txt")]  # ones a person placed
    for path in (old, now, other, *mine):
        path.write_text("x")
    for path in (old, other, *mine):
        os.utime(path, (1, 1))
    store.write(tmp_path / "a.json", {})
    assert sorted(os.listdir(tmp_path)) == sorted(["a.json", now.name, other.name, *(p.name for p in mine)])


@posix
@pytest.mark.parametrize("change", [lambda: folders.remember(folders.HOME / "two"), lambda: folders.forget("x"), lambda: folders.set_last(folders.HOME, folders.HOME)])
def test_a_list_that_cannot_be_read_is_not_erased(change):
    folders.remember(folders.HOME / "one")
    folders.STORE.chmod(0)
    try:
        assert folders.projects() == [] and folders.last(folders.HOME) == ""  # if only reading, continue as empty
        with pytest.raises(OSError):
            change()
    finally:
        folders.STORE.chmod(0o600)
    assert [p["path"] for p in folders.projects()] == [str(folders.HOME / "one")]


def test_changes_at_the_same_time_are_all_kept(tmp_path, monkeypatch):
    """Do not erase what another thread wrote between the read and the write."""
    real = folders._load
    monkeypatch.setattr(folders, "_load", lambda *a, **k: (lambda data: (time.sleep(0.002), data)[1])(real(*a, **k)))
    threads = [threading.Thread(target=folders.remember, args=(tmp_path / f"p{n}",)) for n in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(folders.projects()) == 20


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


@posix  # Windows refuses a replacement while it is being read
@pytest.mark.parametrize("kind", ["会話", "手元のプロジェクト", "外のサーバー", "ChatGPT"])
def test_writing_at_the_same_time_does_not_mix(tmp_path, kind):
    """Even when writing at the same time, it does not fail and the file does not get mixed."""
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
    if kind == "手元のプロジェクト":  # do not erase what someone else added between the read and the write
        assert len(folders.projects()) == 6


def test_set_aside_keeps_the_suffix(tmp_path):
    path = tmp_path / "MEMORY.md"
    path.write_bytes(b"\xff")
    assert store.set_aside(path) == tmp_path / "MEMORY.broken.md"
    path.write_bytes(b"\xfe")
    assert store.set_aside(path) == tmp_path / "MEMORY.broken-2.md"


@posix
def test_write_text_is_private_and_exact(tmp_path):
    path = tmp_path / "new" / "MEMORY.md"
    store.write_text(path, "# 見出し\r\n- 日本語\n")
    assert path.read_bytes() == "# 見出し\r\n- 日本語\n".encode("utf-8")
    assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
    with pytest.raises(UnicodeEncodeError):
        store.write_text(path, "\ud800")
    assert path.read_text(encoding="utf-8") == "# 見出し\n- 日本語\n" and os.listdir(path.parent) == ["MEMORY.md"]
