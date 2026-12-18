import json

import pytest

from rudinex import conversation


def history():
    return [
        {"role": "user", "text": "作って"},
        {"role": "assistant", "text": "", "tool_calls": [{"name": "list_files", "args": {}, "id": "c1"}], "raw": object()},
        {"role": "tool", "name": "list_files", "result": "a.txt", "id": "c1"},
        {"role": "assistant", "text": "できました", "tool_calls": [], "raw": None},
    ]


def make_root(tmp_path, name="workspace"):
    root = tmp_path / name
    root.mkdir()
    return root


def test_save_and_load_roundtrip(tmp_path):
    root = make_root(tmp_path)
    context = {"total": 5, "sections": [{"kind": "user", "label": "人の指示", "tokens": 5}], "messages": []}
    conversation.save(root, folder=root, earlier=[{"role": "user", "text": "前"}], history=history(), context=context)
    data = conversation.load(root)
    assert data["folder"] == "" and data["context"] == context and data["broken"] is None
    assert data["earlier"] == [{"role": "user", "text": "前"}]
    assert all("raw" not in h for h in data["history"]) and data["history"][2]["result"] == "a.txt"
    assert data["history"][1]["tool_calls"] == [{"name": "list_files", "args": {}, "id": "c1"}]
    assert "T" in data["saved_at"] and data["saved_at"][-6] in "+-"  # ISO 8601, with a time zone
    saved = json.loads(conversation.path_for(root).read_text(encoding="utf-8"))
    assert saved["version"] == 1 and saved["root"] == str(root.resolve())


def test_file_is_private(tmp_path):
    root = make_root(tmp_path)
    conversation.save(root, folder=root, earlier=[], history=history(), context=None)
    path = conversation.path_for(root)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_path_differs_per_root(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a, b = make_root(tmp_path / "a"), make_root(tmp_path / "b")  # same workspace name, different location
    assert conversation.path_for(a) != conversation.path_for(b)
    for p in (conversation.path_for(a), conversation.path_for(b)):
        assert p.name.startswith("workspace-") and p.suffix == ".json" and p.parent == conversation.DIR


def test_roundtrip_with_japanese_root(tmp_path):
    root = make_root(tmp_path, "ワーク スペース")
    conversation.save(root, folder=root, earlier=[], history=history(), context=None)
    assert len(conversation.load(root)["history"]) == 4


def test_missing_file_is_empty(tmp_path):
    data = conversation.load(make_root(tmp_path))
    assert data == {"folder": "", "earlier": [], "history": [], "context": None, "saved_at": None, "broken": None}


@pytest.mark.parametrize("text", [
    "{",
    "[]",
    '{"version": 2, "history": []}',
    '{"version": 1, "history": [{"role": "system", "text": "x"}]}',
    '{"version": 1, "history": [{"role": "user", "text": 1}]}',
    '{"version": 1, "history": [{"role": "assistant", "text": "", "tool_calls": "x"}]}',
    '{"version": 1, "history": [{"role": "assistant", "text": "", "tool_calls": [{"name": "x", "args": "y"}]}]}',
    '{"version": 1, "history": [{"role": "tool", "name": "x"}]}',
    '{"version": 1, "folder": 3, "history": []}',
    '{"version": 1, "history": [], "earlier": [{"role": "boss"}]}',
    '{"version": 1, "history": [], "earlier": [{"role": "user", "summary": true}]}',
    '{"version": 1, "history": [], "earlier": [{"role": "assistant", "text": 3}]}',
    '{"version": 1, "history": [], "earlier": [{"role": "tool"}]}',
    "[" * 200000,
])
def test_broken_shapes(tmp_path, text):
    root = make_root(tmp_path)
    path = conversation.path_for(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    data = conversation.load(root)
    assert data["history"] == [] and data["earlier"] == [] and data["broken"] is not None
    broken = path.with_name(path.stem + ".broken.json")
    assert data["broken"] == str(broken) and not path.exists() and broken.read_text(encoding="utf-8") == text


def test_trim_keeps_only_what_chat_shows():
    h = history()
    assert conversation.trim(h[1]) == {"role": "assistant", "text": ""}
    assert conversation.trim(h[2]) == {"role": "tool", "name": "list_files"}
    summary = {"role": "user", "summary": True, "before": 100, "after": 10, "text": "要約"}
    assert conversation.trim(summary) == summary
    assert conversation.trim({"role": "user", "text": "x"}) == {"role": "user", "text": "x"}
    notice = {"role": "user", "evaluator": True, "text": "（Rudinex の検品の結果です。…）"}
    assert conversation.trim(notice) == notice  # the chat draws it as the evaluator's line, not the person's


@pytest.mark.parametrize("context", [
    "x",
    {"sections": [{"kind": "user"}]},
    {"sections": "abc", "messages": [], "total": 1},
    {"sections": [{"kind": "user", "label": "人の指示", "tokens": "50000"}], "messages": [], "total": 1},
    {"sections": [{"kind": "user", "label": "人の指示", "tokens": 50000}], "total": 50000},
    {"sections": [], "messages": [{"kind": "user", "label": "人の指示"}], "total": 1},
    {"sections": [], "messages": [], "total": "1"},
])
def test_bad_context_is_dropped_but_conversation_kept(tmp_path, context):
    root = make_root(tmp_path)
    conversation.save(root, folder=root, earlier=[], history=history(), context=context)
    data = conversation.load(root)
    assert data["context"] is None and len(data["history"]) == 4 and data["broken"] is None


def test_good_context_is_kept(tmp_path):
    root = make_root(tmp_path)
    context = {"agent": "main", "total": 10, "estimate": True,
               "sections": [{"kind": "user", "label": "人の指示", "tokens": 10}], "messages": [{"kind": "user", "label": "人の指示", "text": "x"}]}
    conversation.save(root, folder=root, earlier=[], history=history(), context=context)
    assert conversation.load(root)["context"] == context


# ── Conversations per folder ──

def legacy(root, folder):
    """Make a file in the old form (one per workspace, with the work folder name in folder)."""
    conversation.save(root, folder=root, earlier=[], history=history(), context=None)
    path = conversation.path_for(root)
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, "folder": folder}), encoding="utf-8")
    return path


def test_each_folder_has_its_own_file(tmp_path):
    root = make_root(tmp_path)
    (root / "weather").mkdir()
    outside = make_root(tmp_path, "my-app")
    other_root = make_root(tmp_path, "other")
    paths = {conversation.path_for(root), conversation.path_for(root, root / "weather"), conversation.path_for(root, outside),
             conversation.path_for(other_root, outside)}
    assert len(paths) == 4  # opening the same project in Rudinex at a different location gives a different file
    assert conversation.path_for(root, root) == conversation.path_for(root)
    assert conversation.path_for(root, root / "weather") == conversation.path_for(root / "weather")
    assert conversation.path_for(root, outside).name.startswith("my-app-")
    conversation.save(root, folder=outside, earlier=[], history=history(), context=None)
    assert len(conversation.load(root, outside)["history"]) == 4 and conversation.load(root)["history"] == []


@pytest.mark.parametrize("name", ["x" * 250, "a:b*c?", "絵文字🎉", "..hidden"])
def test_odd_folder_names_make_safe_file_names(tmp_path, name):
    root, folder = make_root(tmp_path), make_root(tmp_path, name)
    path = conversation.path_for(root, folder)
    assert path.parent == conversation.DIR and len(path.name) < 80 and not set(path.name) & set(':*?🎉/')
    conversation.save(root, folder=folder, earlier=[], history=history(), context=None)
    assert len(conversation.load(root, folder)["history"]) == 4


def test_migrate_moves_the_old_file_to_its_folder(tmp_path):
    root = make_root(tmp_path)
    (root / "weather").mkdir()
    old = legacy(root, "weather")
    assert conversation.migrate(root, ["weather"]) == root / "weather"
    assert not old.exists() and len(conversation.load(root, root / "weather")["history"]) == 4
    assert conversation.migrate(root, ["weather"]) is None


def test_migrate_keeps_an_existing_conversation(tmp_path):
    root = make_root(tmp_path)
    (root / "weather").mkdir()
    conversation.save(root, folder=root / "weather", earlier=[], history=history()[:1], context=None)
    old = legacy(root, "weather")
    assert conversation.migrate(root, ["weather"]) == root / "weather"
    assert not old.exists() and old.with_name(old.stem + ".old.json").exists()
    assert len(conversation.load(root, root / "weather")["history"]) == 1 and conversation.load(root)["history"] == []


@pytest.mark.parametrize("folder", ["", "gone", "../x"])
def test_migrate_leaves_the_rest(tmp_path, folder):
    root = make_root(tmp_path)
    old = legacy(root, folder)
    assert conversation.migrate(root, ["weather"]) is None and old.exists()
    assert conversation.load(root)["folder"] == folder and len(conversation.load(root)["history"]) == 4


def test_migrate_ignores_missing_and_broken(tmp_path):
    root = make_root(tmp_path)
    assert conversation.migrate(root, ["weather"]) is None
    conversation.DIR.mkdir(parents=True, exist_ok=True)
    conversation.path_for(root).write_text("{")
    assert conversation.migrate(root, ["weather"]) is None and conversation.path_for(root).exists()


# ── Found in review ──

def test_unreadable_file_is_kept(tmp_path):
    # treating an unreadable file as missing would overwrite and erase it on the next save
    root = make_root(tmp_path)
    conversation.save(root, folder=root, earlier=[], history=history(), context=None)
    path = conversation.path_for(root)
    path.chmod(0)
    data = conversation.load(root)
    assert data["history"] == [] and data["broken"]
    conversation.save(root, folder=root, earlier=[], history=[], context=None)
    kept = path.with_name(path.stem + ".broken.json")
    kept.chmod(0o600)
    assert len(json.loads(kept.read_text(encoding="utf-8"))["history"]) == 4


def test_project_file_does_not_follow_a_swapped_link(tmp_path):
    # even if a folder turns into a link after it was chosen, do not point at another folder's conversation file
    root, outside = make_root(tmp_path), make_root(tmp_path, "my-app")
    before = conversation.path_for(root, outside)
    outside.rmdir()
    outside.symlink_to(root)
    assert conversation.path_for(root, outside) == before != conversation.path_for(root)
