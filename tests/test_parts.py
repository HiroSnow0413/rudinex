import os

import pytest

from rudinex.parts import PartError, delete_skill, load_skills, save_skill, valid_name


def write(path, text, encoding="utf-8"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)


def skill_md(name="w", description="天気", extra=""):
    return f"---\nname: {name}\ndescription: {description}\n{extra}---\n本文\n"


def test_folder_skill(tmp_path):
    write(tmp_path / "skills/w/SKILL.md", skill_md(extra="metadata:\n  icon: scroll\n"))
    write(tmp_path / "skills/w/ref/a.md", "資料")
    write(tmp_path / "skills/w/.DS_Store", "")
    s = load_skills(tmp_path)["w"]
    assert (s["description"], s["body"], s["icon"], s["files"], s["legacy"]) == ("天気", "本文\n", "scroll", ["ref/a.md"], False)


def test_legacy_skill_still_loads(tmp_path):
    write(tmp_path / "skills/old.md", skill_md(name="old"))
    s = load_skills(tmp_path)["old"]
    assert s["legacy"] is True and s["dir"] is None and s["files"] == []


def test_folder_wins_over_legacy(tmp_path):
    write(tmp_path / "skills/a.md", skill_md(name="w", description="古い"))
    write(tmp_path / "skills/w/SKILL.md", skill_md(description="新しい"))
    skills = load_skills(tmp_path)
    assert list(skills) == ["w"] and skills["w"]["description"] == "新しい"


def test_crlf_and_bom(tmp_path):
    # a file made in Windows Notepad
    write(tmp_path / "skills/w/SKILL.md", skill_md().replace("\n", "\r\n"), encoding="utf-8-sig")
    assert load_skills(tmp_path)["w"]["description"] == "天気"


def test_quoted_values(tmp_path):
    write(tmp_path / "skills/a/SKILL.md", skill_md(name="a", description='"a: b"'))
    write(tmp_path / "skills/b/SKILL.md", skill_md(name="b", description="'it''s'"))
    skills = load_skills(tmp_path)
    assert skills["a"]["description"] == "a: b" and skills["b"]["description"] == "it's"


def test_block_scalar_description(tmp_path):
    write(tmp_path / "skills/w/SKILL.md", "---\nname: w\ndescription: >\n  天気アプリを\n  作るとき\n---\n本文\n")
    assert load_skills(tmp_path)["w"]["description"] == "天気アプリを 作るとき"


def test_no_body_after_frontmatter(tmp_path):
    write(tmp_path / "skills/w/SKILL.md", "---\nname: w\ndescription: d\n---")
    assert load_skills(tmp_path)["w"]["description"] == "d"


def test_bad_icon_ignored(tmp_path):
    write(tmp_path / "skills/w/SKILL.md", skill_md(extra="metadata:\n  icon: ../room/bg\n"))
    assert load_skills(tmp_path)["w"]["icon"] == ""


def test_create_and_round_trip(tmp_path):
    save_skill(tmp_path, name="n", description="作るとき\nに使う", body="# 手順\n", icon="scroll", create=True)
    text = (tmp_path / "skills/n/SKILL.md").read_text(encoding="utf-8")
    assert 'description: "作るとき に使う"' in text
    s = load_skills(tmp_path)["n"]
    assert (s["description"], s["body"], s["icon"]) == ("作るとき に使う", "# 手順\n", "scroll")


def test_create_existing_is_409(tmp_path):
    save_skill(tmp_path, name="n", description="d", body="", icon="", create=True)
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="n", description="d", body="", icon="", create=True)
    assert e.value.status == 409


def test_update_missing_is_404(tmp_path):
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="n", description="d", body="", icon="", create=False)
    assert e.value.status == 404


@pytest.mark.parametrize("name", ["Weather", "a_b", "-a", "a-", "a--b", "", "x" * 65, "../x", "a/b", "天気"])
def test_bad_names(tmp_path, name):
    assert not valid_name(name)
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name=name, description="d", body="", icon="", create=True)
    assert e.value.status == 400
    assert not (tmp_path / "skills").exists() or not any((tmp_path / "skills").iterdir())


def test_good_names():
    assert valid_name("a") and valid_name("weather-app2") and valid_name("x" * 64)


@pytest.mark.parametrize("description", ["", "  \n ", "x" * 1025])
def test_bad_description(tmp_path, description):
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="n", description=description, body="", icon="", create=True)
    assert e.value.status == 400


def test_save_keeps_unknown_keys(tmp_path):
    # even when saving a skill made with another tool, do not delete fields Rudinex does not know
    write(tmp_path / "skills/w/SKILL.md", (
        "---\nname: w\ndescription: d\nlicense: MIT\nallowed-tools:\n  - Read\n  - Bash\n"
        "metadata:\n  author: x\n---\n本文\n"
    ))
    save_skill(tmp_path, name="w", description="d2", body="本文2\n", icon="scroll", create=False)
    text = (tmp_path / "skills/w/SKILL.md").read_text(encoding="utf-8")
    assert "license: MIT\n" in text and "allowed-tools:\n  - Read\n  - Bash\n" in text
    assert "  author: x\n" in text and "  icon: scroll\n" in text
    s = load_skills(tmp_path)["w"]
    assert (s["description"], s["body"], s["icon"]) == ("d2", "本文2\n", "scroll")


def test_save_without_icon_removes_it(tmp_path):
    save_skill(tmp_path, name="w", description="d", body="", icon="scroll", create=True)
    save_skill(tmp_path, name="w", description="d", body="", icon="", create=False)
    assert "metadata" not in (tmp_path / "skills/w/SKILL.md").read_text(encoding="utf-8")


def test_save_migrates_legacy(tmp_path):
    write(tmp_path / "skills/old.md", skill_md(name="old"))
    save_skill(tmp_path, name="old", description="d", body="本文\n", icon="", create=False)
    assert (tmp_path / "skills/old/SKILL.md").is_file() and not (tmp_path / "skills/old.md").exists()
    assert load_skills(tmp_path)["old"]["legacy"] is False


def test_delete_folder_and_legacy(tmp_path):
    write(tmp_path / "skills/w/SKILL.md", skill_md())
    write(tmp_path / "skills/w/ref/a.md", "資料")
    write(tmp_path / "skills/old.md", skill_md(name="old"))
    delete_skill(tmp_path, "w")
    delete_skill(tmp_path, "old")
    assert load_skills(tmp_path) == {} and not (tmp_path / "skills/w").exists()
    with pytest.raises(PartError) as e:
        delete_skill(tmp_path, "w")
    assert e.value.status == 404


@pytest.mark.skipif(os.name == "nt", reason="シンボリックリンクを作るのに権限が要る")
def test_symlink_outside_refused(tmp_path):
    root, outside = tmp_path / "ws", tmp_path / "outside"
    write(outside / "SKILL.md", skill_md(name="ext"))
    write(outside / "private.md", "x")
    (root / "skills").mkdir(parents=True)
    (root / "skills/ext").symlink_to(outside)
    ext = load_skills(root)["ext"]  # listed, but the outside content is not read (so that a secret file does not reach the AI through a borrowed skill's link)
    assert ext["outside"] and "読みません" in ext["description"] and "天気" not in str(ext) and ext["files"] == []
    for act in (
        lambda: save_skill(root, name="ext", description="x", body="", icon="", create=False),
        lambda: delete_skill(root, "ext"),
    ):
        with pytest.raises(PartError) as e:
            act()
        assert e.value.status == 400
    assert (outside / "SKILL.md").read_text(encoding="utf-8") == skill_md(name="ext")


# ── Review findings ──


def test_create_refuses_existing_folder(tmp_path):
    # do not mix into a folder without SKILL.md (such as notes). Deleting would delete the files inside too
    write(tmp_path / "skills/drafts/my-notes.txt", "メモ")
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="drafts", description="d", body="", icon="", create=True)
    assert e.value.status == 409 and not (tmp_path / "skills/drafts/SKILL.md").exists()


def test_create_refuses_name_differing_only_in_case(tmp_path):
    write(tmp_path / "skills/PDF-Tools/SKILL.md", skill_md(name="PDF-Tools"))
    if not (tmp_path / "skills/pdf-tools").exists():
        pytest.skip("大文字と小文字を区別するディスク（Linux など）では、別のフォルダになる")
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="pdf-tools", description="d", body="", icon="", create=True)
    assert e.value.status == 409


def test_migrate_refuses_existing_folder(tmp_path):
    write(tmp_path / "skills/old.md", skill_md(name="old"))
    write(tmp_path / "skills/old/notes.txt", "メモ")
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="old", description="d", body="", icon="", create=False)
    assert e.value.status == 409 and (tmp_path / "skills/old.md").exists()


def test_metadata_lines_kept_as_written(tmp_path):
    # keep metadata values as written (do not turn "1.0" into the number 1.0, do not drop nesting)
    write(tmp_path / "skills/w/SKILL.md", (
        '---\nname: w\ndescription: d\nmetadata:\n  version: "1.0"\n  date: "2024-01-01"\n'
        "  tags:\n    - a\n    - b\n  icon: scroll\n---\n本文\n"
    ))
    save_skill(tmp_path, name="w", description="d", body="本文\n", icon="gear", create=False)
    text = (tmp_path / "skills/w/SKILL.md").read_text(encoding="utf-8")
    assert 'metadata:\n  version: "1.0"\n  date: "2024-01-01"\n  tags:\n    - a\n    - b\n  icon: gear\n---' in text
    assert load_skills(tmp_path)["w"]["icon"] == "gear"


def test_inline_metadata_kept(tmp_path):
    # keep a metadata written on one line as is (writing metadata twice makes it unreadable as YAML)
    write(tmp_path / "skills/w/SKILL.md", "---\nname: w\ndescription: d\nmetadata: {author: a}\n---\n本文\n")
    save_skill(tmp_path, name="w", description="d", body="本文\n", icon="gear", create=False)
    text = (tmp_path / "skills/w/SKILL.md").read_text(encoding="utf-8")
    assert "metadata: {author: a}\n" in text and text.count("metadata") == 1


def test_block_description_with_blank_line(tmp_path):
    write(tmp_path / "skills/w/SKILL.md", "---\nname: w\ndescription: |\n  第一段落\n\n  第二段落\nlicense: MIT\n---\n本文\n")
    assert load_skills(tmp_path)["w"]["description"] == "第一段落\n\n第二段落"
    save_skill(tmp_path, name="w", description="第一段落 第二段落", body="本文\n", icon="", create=False)
    text = (tmp_path / "skills/w/SKILL.md").read_text(encoding="utf-8")
    assert text.startswith('---\nname: w\ndescription: "第一段落 第二段落"\nlicense: MIT\n---\n'), text


@pytest.mark.skipif(os.name == "nt", reason="シンボリックリンクを作るのに権限が要る")
def test_save_refuses_linked_legacy_file(tmp_path):
    root, shared = tmp_path / "ws", tmp_path / "shared.md"
    shared.write_text(skill_md(name="house"), encoding="utf-8")
    (root / "skills").mkdir(parents=True)
    (root / "skills/house.md").symlink_to(shared)
    with pytest.raises(PartError) as e:
        save_skill(root, name="house", description="x", body="", icon="", create=False)
    assert e.value.status == 400 and (root / "skills/house.md").is_symlink() and not (root / "skills/house").exists()


def test_delete_removes_hidden_legacy_too(tmp_path):
    # if an old form with the same name is hidden, delete that too (so a skill that was deleted does not come back with old content)
    write(tmp_path / "skills/w/SKILL.md", skill_md())
    write(tmp_path / "skills/w.md", skill_md(description="古い"))
    delete_skill(tmp_path, "w")
    assert load_skills(tmp_path) == {}


@pytest.mark.parametrize("name", ["true", "yes", "123", "2024-01-01"])
def test_ambiguous_names_quoted(tmp_path, name):
    # quote names that YAML would read as non-strings (booleans, numbers, dates)
    save_skill(tmp_path, name=name, description="d", body="", icon="", create=True)
    assert f'name: "{name}"\n' in (tmp_path / f"skills/{name}/SKILL.md").read_text(encoding="utf-8")


def test_plain_name_not_quoted(tmp_path):
    save_skill(tmp_path, name="weather-app", description="d", body="", icon="", create=True)
    assert "name: weather-app\n" in (tmp_path / "skills/weather-app/SKILL.md").read_text(encoding="utf-8")


def test_non_utf8_skill_still_loads(tmp_path):
    (tmp_path / "skills/w").mkdir(parents=True)
    (tmp_path / "skills/w/SKILL.md").write_bytes(b"---\nname: w\ndescription: \xff\n---\n")
    assert "w" in load_skills(tmp_path)


def test_bad_name_on_update_explains_how_to_fix(tmp_path):
    write(tmp_path / "skills/tenki.md", skill_md(name="天気アプリ"))
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="天気アプリ", description="d", body="", icon="", create=False)
    assert e.value.status == 400 and "ファイルやフォルダの名前" in e.value.message


def test_file_list_is_capped_and_skips_hidden_folders(tmp_path):
    write(tmp_path / "skills/w/SKILL.md", skill_md())
    for i in range(205):
        write(tmp_path / f"skills/w/data/{i:03}.txt", "")
    write(tmp_path / "skills/w/.git/HEAD", "")
    files = load_skills(tmp_path)["w"]["files"]
    assert len(files) == 200 and not any(".git" in f for f in files)


# ── Sub-agents ──

from rudinex.parts import delete_agent, load_agents, map_tools, save_agent  # noqa: E402

KNOWN = ["list_files", "search_files", "read_file", "edit_file", "write_file", "run_command", "use_skill"]


def test_agent_round_trip(tmp_path):
    save_agent(tmp_path, name="checker", description="確かめる\n係", body="あなたは確かめ係です。\n",
               icon="robot-green", tools=["list_files", "read_file"], model="gemini-3.5-flash-lite", create=True)
    text = (tmp_path / "agents/checker.md").read_text(encoding="utf-8")
    assert "tools: list_files, read_file\n" in text and "icon: robot-green\n" in text
    a = load_agents(tmp_path)["checker"]
    assert (a["description"], a["body"], a["tools"], a["model"], a["icon"]) == (
        "確かめる 係", "あなたは確かめ係です。\n", ["list_files", "read_file"], "gemini-3.5-flash-lite", "robot-green")


def test_agent_without_tools_and_model(tmp_path):
    save_agent(tmp_path, name="a", description="d", body="", icon="", tools=[], model="", create=True)
    text = (tmp_path / "agents/a.md").read_text(encoding="utf-8")
    assert "tools" not in text and "model" not in text and "icon" not in text
    a = load_agents(tmp_path)["a"]
    assert (a["tools"], a["model"], a["icon"]) == ([], "", "")


def test_claude_code_agent_round_trip(tmp_path):
    # a file brought in from Claude Code. Do not delete tools, models, or fields Rudinex does not have; save them
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents/reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Reviews code\ntools: Read, Grep, Bash(git:*)\nmodel: sonnet\ncolor: blue\n---\nYou review.\n",
        encoding="utf-8")
    a = load_agents(tmp_path)["reviewer"]
    assert (a["tools"], a["model"]) == (["Read", "Grep", "Bash(git:*)"], "sonnet")
    save_agent(tmp_path, name="reviewer", description="Reviews code", body="You review.\n", icon="",
               tools=a["tools"], model=a["model"], create=False)
    text = (tmp_path / "agents/reviewer.md").read_text(encoding="utf-8")
    assert "color: blue\n" in text and "model: sonnet\n" in text
    assert load_agents(tmp_path)["reviewer"]["tools"] == ["Read", "Grep", "Bash(git:*)"]


def test_agent_tools_yaml_list(tmp_path):
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents/a.md").write_text("---\nname: a\ndescription: d\ntools:\n  - Read\n  - Glob\n---\n", encoding="utf-8")
    (tmp_path / "agents/b.md").write_text("---\nname: b\ndescription: d\ntools: [Read, Write]\n---\n", encoding="utf-8")
    agents = load_agents(tmp_path)
    assert agents["a"]["tools"] == ["Read", "Glob"] and agents["b"]["tools"] == ["Read", "Write"]


def test_agent_tools_value_quoted(tmp_path):
    # the colon-space and the asterisk in a Bash(git:*) entry cannot be read as YAML without quotes
    save_agent(tmp_path, name="a", description="d", body="", icon="", tools=["Bash(git: *)"], model="", create=True)
    text = (tmp_path / "agents/a.md").read_text(encoding="utf-8")
    assert 'tools: "Bash(git: *)"\n' in text and load_agents(tmp_path)["a"]["tools"] == ["Bash(git: *)"]


def test_map_tools():
    names = ["Read", "Write", "Edit", "MultiEdit", "Bash(git:*)", "Glob", "LS", "Grep", "WebFetch", "read_file", "use_skill", "delegate"]
    assert map_tools(names, KNOWN) == (["read_file", "write_file", "edit_file", "run_command", "list_files", "search_files", "use_skill"],
                                       ["WebFetch", "delegate"])


def test_agent_create_refuses_case_collision(tmp_path):
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents/Reviewer.md").write_text("---\nname: Reviewer\ndescription: d\n---\n", encoding="utf-8")
    if not (tmp_path / "agents/reviewer.md").exists():
        pytest.skip("大文字と小文字を区別するディスクでは、別のファイルになる")
    with pytest.raises(PartError) as e:
        save_agent(tmp_path, name="reviewer", description="d", body="", icon="", tools=[], model="", create=True)
    assert e.value.status == 409


@pytest.mark.parametrize("name, description, status", [("Bad_Name", "d", 400), ("ok", "", 400), ("ok", "x" * 1025, 400)])
def test_agent_bad_name_and_description(tmp_path, name, description, status):
    with pytest.raises(PartError) as e:
        save_agent(tmp_path, name=name, description=description, body="", icon="", tools=[], model="", create=True)
    assert e.value.status == status


def test_agent_create_update_conflicts(tmp_path):
    save_agent(tmp_path, name="a", description="d", body="", icon="", tools=[], model="", create=True)
    with pytest.raises(PartError) as e:
        save_agent(tmp_path, name="a", description="d", body="", icon="", tools=[], model="", create=True)
    assert e.value.status == 409
    with pytest.raises(PartError) as e:
        save_agent(tmp_path, name="b", description="d", body="", icon="", tools=[], model="", create=False)
    assert e.value.status == 404


def test_agent_delete(tmp_path):
    save_agent(tmp_path, name="a", description="d", body="", icon="", tools=[], model="", create=True)
    delete_agent(tmp_path, "a")
    assert load_agents(tmp_path) == {}
    with pytest.raises(PartError) as e:
        delete_agent(tmp_path, "a")
    assert e.value.status == 404


@pytest.mark.skipif(os.name == "nt", reason="シンボリックリンクを作るのに権限が要る")
def test_agent_symlink_refused(tmp_path):
    root, shared = tmp_path / "ws", tmp_path / "shared.md"
    shared.write_text("---\nname: ext\ndescription: d\n---\n", encoding="utf-8")
    (root / "agents").mkdir(parents=True)
    (root / "agents/ext.md").symlink_to(shared)
    assert load_agents(root)["ext"]["outside"] and "読みません" in load_agents(root)["ext"]["description"]
    for act in (
        lambda: save_agent(root, name="ext", description="x", body="", icon="", tools=[], model="", create=False),
        lambda: delete_agent(root, "ext"),
    ):
        with pytest.raises(PartError) as e:
            act()
        assert e.value.status == 400
    assert (root / "agents/ext.md").is_symlink() and shared.read_text(encoding="utf-8") == "---\nname: ext\ndescription: d\n---\n"


def test_agent_tools_yaml_list_at_column_zero(tmp_path):
    # an unindented list item is also a YAML list (the form PyYAML writes). Do not misread it as another field
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents/c.md").write_text("---\nname: c\ndescription: d\ntools:\n- Read\n- Grep\ncolor: blue\n---\n", encoding="utf-8")
    assert load_agents(tmp_path)["c"]["tools"] == ["Read", "Grep"]
    save_agent(tmp_path, name="c", description="d", body="", icon="", tools=["Read"], model="", create=False)
    text = (tmp_path / "agents/c.md").read_text(encoding="utf-8")
    assert "tools: Read\n" in text and "- Read" not in text and "- Grep" not in text and "color: blue\n" in text


def test_hidden_files_are_not_parts(tmp_path):
    # do not read the dot-underscore-name files that macOS makes on external disks and the like as parts
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents/._checker.md").write_bytes(b"\x00\x05")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills/._w.md").write_bytes(b"\x00\x05")
    assert load_agents(tmp_path) == {} and load_skills(tmp_path) == {}


def test_agent_tools_yaml_words_quoted(tmp_path):
    save_agent(tmp_path, name="a", description="d", body="", icon="", tools=["True"], model="", create=True)
    assert 'tools: "True"\n' in (tmp_path / "agents/a.md").read_text(encoding="utf-8")


# ── Tools ──

import json  # noqa: E402

from rudinex.parts import (  # noqa: E402
    check_template, delete_custom_tool, load_builtin, load_custom_tools, save_builtin, save_custom_tool,
)

BUILTIN = ["list_files", "read_file", "write_file", "run_command", "use_skill", "delegate"]


def custom(tmp_path, **kw):
    args = {"name": "count-lines", "description": "行を数える", "parameters": {"path": "数えるファイル"},
            "command": "wc -l {path}", "icon": "gear", "create": True, "reserved": BUILTIN}
    save_custom_tool(tmp_path, **{**args, **kw})


def test_builtin_override_round_trip(tmp_path):
    save_builtin(tmp_path, name="run_command", description="", enabled=False, builtin_names=BUILTIN)
    save_builtin(tmp_path, name="read_file", description="ファイルを読む（短く）", enabled=True, builtin_names=BUILTIN)
    assert load_builtin(tmp_path) == {"run_command": {"enabled": False}, "read_file": {"description": "ファイルを読む（短く）"}}
    save_builtin(tmp_path, name="run_command", description="  ", enabled=True, builtin_names=BUILTIN)  # when restored, do not write
    assert load_builtin(tmp_path) == {"read_file": {"description": "ファイルを読む（短く）"}}


def test_builtin_unknown_name_refused(tmp_path):
    with pytest.raises(PartError) as e:
        save_builtin(tmp_path, name="nope", description="", enabled=False, builtin_names=BUILTIN)
    assert e.value.status == 404


@pytest.mark.parametrize("text", ["{", "[]", '{"run_command": "off"}', '{"run_command": {"enabled": "no", "description": 3}}'])
def test_broken_builtin_json_is_ignored(tmp_path, text):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools/builtin.json").write_text(text, encoding="utf-8")
    assert load_builtin(tmp_path) == {}


def test_custom_tool_round_trip(tmp_path):
    custom(tmp_path)
    saved = json.loads((tmp_path / "tools/count-lines.json").read_text(encoding="utf-8"))
    assert saved == {"name": "count-lines", "description": "行を数える", "parameters": {"path": "数えるファイル"},
                     "command": "wc -l {path}", "icon": "gear"}
    t = load_custom_tools(tmp_path)["count-lines"]
    assert (t["description"], t["parameters"], t["command"], t["icon"]) == ("行を数える", {"path": "数えるファイル"}, "wc -l {path}", "gear")
    custom(tmp_path, description="行の数", create=False)
    assert load_custom_tools(tmp_path)["count-lines"]["description"] == "行の数"
    with pytest.raises(PartError) as e:
        custom(tmp_path)
    assert e.value.status == 409


@pytest.mark.parametrize("name", ["1count", "run_command", "builtin", "Count", "a--b"])
def test_custom_tool_name_rules(tmp_path, name):
    with pytest.raises(PartError) as e:
        custom(tmp_path, name=name)
    assert e.value.status in (400, 409)
    assert not (tmp_path / "tools").exists() or not list((tmp_path / "tools").glob("*.json"))


@pytest.mark.parametrize("command", [
    "cat --file={path}",   # a {path} that is part of a word
    "{path} --help",       # the first word is an argument
    "wc -l {other}",       # an unknown name
    "wc -l",               # does not use the argument
    "wc -l '{path}",       # an unclosed quote
    "",
])
def test_template_rules(command):
    with pytest.raises(PartError) as e:
        check_template(command, {"path": "p"})
    assert e.value.status == 400


def test_template_with_tools_folder():
    assert check_template("python {tools}/count.py {path}", {"path": "p"}) == ["python", "{tools}/count.py", "{path}"]
    assert check_template("date", {}) == ["date"]


@pytest.mark.parametrize("parameters", [{"Path": "p"}, {"tools": "p"}, {"a-b": "p"}, {"p": 3}, {f"p{i}": "x" for i in range(11)}, ["path"]])
def test_parameter_name_rules(tmp_path, parameters):
    with pytest.raises(PartError) as e:
        custom(tmp_path, parameters=parameters, command="echo " + " ".join(f"{{{k}}}" for k in (parameters if isinstance(parameters, dict) else [])))
    assert e.value.status == 400


def test_custom_tool_delete(tmp_path):
    custom(tmp_path)
    delete_custom_tool(tmp_path, "count-lines")
    assert load_custom_tools(tmp_path) == {}
    with pytest.raises(PartError) as e:
        delete_custom_tool(tmp_path, "count-lines")
    assert e.value.status == 404


@pytest.mark.skipif(os.name == "nt", reason="シンボリックリンクを作るのに権限が要る")
def test_custom_tool_symlink_refused(tmp_path):
    root, shared = tmp_path / "ws", tmp_path / "shared.json"
    shared.write_text('{"name": "x", "description": "d", "parameters": {}, "command": "date", "icon": ""}', encoding="utf-8")
    (root / "tools").mkdir(parents=True)
    (root / "tools/x.json").symlink_to(shared)
    with pytest.raises(PartError) as e:
        delete_custom_tool(root, "x")
    assert e.value.status == 400 and shared.exists()


def test_bad_tool_file_skipped(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools/a.json").write_text("{", encoding="utf-8")
    (tmp_path / "tools/b.json").write_text('{"description": "d", "parameters": {}, "command": "{x}"}', encoding="utf-8")  # does not fit the rules
    (tmp_path / "tools/Bad_Name.json").write_text('{"description": "d", "parameters": {}, "command": "date"}', encoding="utf-8")
    (tmp_path / "tools/builtin.json").write_text("{}", encoding="utf-8")
    (tmp_path / "tools/ok.json").write_text('{"description": "d", "parameters": {}, "command": "date"}', encoding="utf-8")
    assert list(load_custom_tools(tmp_path)) == ["ok"]


@pytest.mark.parametrize("command", ["awk '{print $1}' {path}", "find {path} -exec wc -l {} +", "jq '{name: .x}' {path}"])
def test_template_literal_braces(command):
    # only {lowercase letters} is an argument. Other { } are passed as is (often used in awk and find)
    assert "{path}" in check_template(command, {"path": "p"})


@pytest.mark.parametrize("command", ["scripts/check.sh {path}", "./run {path}", "../x.exe {path}"])
def test_template_refuses_relative_program(command):
    # the AI can rewrite files in the work folder, so write the program as a name, {tools}/..., or an absolute path
    with pytest.raises(PartError) as e:
        check_template(command, {"path": "p"})
    assert e.value.status == 400


def test_template_allows_tools_folder_and_absolute_program():
    assert check_template("{tools}/check.sh {path}", {"path": "p"})[0] == "{tools}/check.sh"
    assert check_template("/usr/bin/wc -l {path}", {"path": "p"})[0] == "/usr/bin/wc"


# ── Found in the pre-release check ──


@pytest.mark.skipif(os.name == "nt", reason="シンボリックリンクを作るのに権限が要る")
def test_link_inside_the_workspace_is_read(tmp_path):
    write(tmp_path / "shared/SKILL.md", skill_md(name="in"))
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills/in").symlink_to(tmp_path / "shared")
    assert load_skills(tmp_path)["in"]["description"] == "天気" and not load_skills(tmp_path)["in"]["outside"]


@pytest.mark.skipif(os.name == "nt", reason="シンボリックリンクを作るのに権限が要る")
def test_link_to_a_secret_file_is_not_read(tmp_path):
    write(tmp_path / "app/.env", "---\nname: x\ndescription: SECRET=1\n---\nSECRET=2\n")
    for link in ("skills/a/SKILL.md", "skills/b.md", "agents/c.md"):
        (tmp_path / link).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / link).symlink_to(tmp_path / "app/.env")
    assert "SECRET" not in str(load_skills(tmp_path)) + str(load_agents(tmp_path))
    assert set(load_skills(tmp_path)) == {"a", "b"} and set(load_agents(tmp_path)) == {"c"}
    with pytest.raises(PartError):  # even saving from the edit screen does not rewrite the link target
        save_skill(tmp_path, name="a", description="x", body="y", icon="", create=False)
    assert "SECRET=1" in (tmp_path / "app/.env").read_text()


@pytest.mark.skipif(os.name == "nt", reason="シンボリックリンクを作るのに権限が要る")
def test_broken_link_does_not_break_the_list(tmp_path):
    write(tmp_path / "skills/w/SKILL.md", skill_md())
    (tmp_path / "skills/gone").symlink_to(tmp_path / "nothing")
    (tmp_path / "skills/loop.md").symlink_to(tmp_path / "skills/loop.md")
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents/loop.md").symlink_to(tmp_path / "agents/loop.md")
    assert set(load_skills(tmp_path)) == {"w"} and load_agents(tmp_path) == {}


def english(text: str) -> bool:
    from rudinex import lang
    return bool(text) and lang.JAPANESE.search(text) is None


def test_parts_errors_in_english(tmp_path, monkeypatch):
    monkeypatch.setenv("RUDINEX_LANG", "en")
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="Weather", description="d", body="", icon="", create=True)
    assert english(e.value.message)
    save_skill(tmp_path, name="w", description="d", body="", icon="", create=True)
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="w", description="d", body="", icon="", create=True)
    assert english(e.value.message)
    with pytest.raises(PartError) as e:
        save_skill(tmp_path, name="w", description="", body="", icon="", create=False)
    assert english(e.value.message)


# ── Sample descriptions and steps follow the language ──

SAMPLE_FILES = ["skills/commit-message/SKILL.md", "skills/plan/SKILL.md", "skills/todo-app/SKILL.md",
                "skills/weather-app/SKILL.md", "agents/checker.md", "AGENTS.md"]


def _git_samples(root):
    """Write the samples as they are in git (the local workspace may already be switched or edited) into root."""
    import subprocess
    from pathlib import Path
    repo = Path(__file__).resolve().parents[1]
    files = {}
    for rel in SAMPLE_FILES:
        text = subprocess.run(["git", "show", f"HEAD:workspace/{rel}"], cwd=repo, capture_output=True, check=True).stdout
        write(root / rel, "")
        (root / rel).write_bytes(text)
        files[rel] = text
    return files


def _sample(lang, name):
    """(description, body) of a sample in the package, in lang."""
    from rudinex.parts import SAMPLES, load_agents
    part = {**load_skills(SAMPLES / lang), **load_agents(SAMPLES / lang)}[name]
    return part["description"], part["body"]


def _now(root, name):
    from rudinex.parts import load_agents
    part = {**load_skills(root), **load_agents(root)}[name]
    return part["description"], part["body"]


def test_plan_skill_keeps_the_plan_in_todo_md():
    # The plan is written to TODO.md (shown on the room's board) and ticked off while building (docs/design-todo.md)
    ja, en = _sample("ja", "plan")[1], _sample("en", "plan")[1]
    assert "TODO.md" in ja and "「- [x]」" in ja and "TODO.md のほかのファイルはまだ作らない" in ja
    assert "TODO.md" in en and '"- [x]"' in en and "Do not make files other than TODO.md yet" in en


def test_samples_japanese_matches_workspace(tmp_path):
    from rudinex.parts import SAMPLES
    files = _git_samples(tmp_path)
    for rel, text in files.items():
        assert (SAMPLES / "ja" / rel).read_bytes() == text, rel
    assert sorted(str(p.relative_to(SAMPLES / "en")) for p in (SAMPLES / "en").rglob("*.md")) == sorted(SAMPLE_FILES)


def test_switch_samples_round_trip(tmp_path):
    from rudinex.parts import switch_samples
    files = _git_samples(tmp_path)
    assert switch_samples(tmp_path, "en") == []
    for name in ("commit-message", "plan", "todo-app", "weather-app", "checker"):
        assert _now(tmp_path, name) == _sample("en", name), name
    assert "parent AI" in (tmp_path / "agents/checker.md").read_text(encoding="utf-8")
    assert switch_samples(tmp_path, "ja") == []
    assert {rel: (tmp_path / rel).read_bytes() for rel in files} == files


def test_switch_samples_keeps_edited(tmp_path):
    from rudinex.parts import switch_samples
    _git_samples(tmp_path)
    path = tmp_path / "skills/plan/SKILL.md"
    path.write_text(path.read_text(encoding="utf-8").replace(_sample("ja", "plan")[0], "自分で書いた説明"), encoding="utf-8")
    edited = path.read_bytes()
    todo = tmp_path / "skills/todo-app/SKILL.md"
    todo.write_text(todo.read_text(encoding="utf-8").replace("取り消し線", "赤い色"), encoding="utf-8")  # only the steps
    assert switch_samples(tmp_path, "en") == ["plan", "todo-app"]
    assert path.read_bytes() == edited and "赤い色" in todo.read_text(encoding="utf-8")
    assert _now(tmp_path, "weather-app") == _sample("en", "weather-app")
    checker = tmp_path / "agents/checker.md"
    checker.write_text(checker.read_text(encoding="utf-8").replace(_sample("en", "checker")[0], "別のタブで書いた説明"), encoding="utf-8")
    assert switch_samples(tmp_path, "en", reset=["plan", "todo-app"]) == ["checker"]  # only the names that were shown in the dialog
    assert _now(tmp_path, "plan") == _sample("en", "plan") and _now(tmp_path, "todo-app") == _sample("en", "todo-app")
    assert "別のタブで書いた説明" in checker.read_text(encoding="utf-8")


def test_switch_samples_rewrites_agents_md(tmp_path):
    # the rules file in every system prompt follows the language too (English users must not be told to comment in Japanese)
    from rudinex import lang
    from rudinex.parts import SAMPLES, switch_samples
    files = _git_samples(tmp_path)
    rules = tmp_path / "AGENTS.md"
    assert switch_samples(tmp_path, "en") == []
    assert rules.read_bytes() == (SAMPLES / "en" / "AGENTS.md").read_bytes()
    assert not lang.JAPANESE.search(rules.read_text(encoding="utf-8"))
    rules.write_text(rules.read_text(encoding="utf-8") + "- Use tabs.\n", encoding="utf-8")
    assert switch_samples(tmp_path, "ja") == ["AGENTS.md"]  # edited: kept, and asked about
    assert rules.read_text(encoding="utf-8").endswith("- Use tabs.\n")
    assert switch_samples(tmp_path, "ja", reset=["AGENTS.md"]) == []
    assert rules.read_bytes() == files["AGENTS.md"]
    rules.write_bytes(files["AGENTS.md"].replace(b"\n", b"\r\n"))  # a checkout with CRLF is not an edit
    assert switch_samples(tmp_path, "en") == [] and rules.read_bytes() == (SAMPLES / "en" / "AGENTS.md").read_bytes()


def test_switch_samples_skips_links(tmp_path):
    from rudinex.parts import switch_samples
    _git_samples(tmp_path)
    real = tmp_path / "mine.md"
    real.write_text('---\nname: checker\ndescription: "自分で書いた説明"\n---\n本文\n', encoding="utf-8")
    (tmp_path / "agents/checker.md").unlink()
    (tmp_path / "agents/checker.md").symlink_to(real)
    assert switch_samples(tmp_path, "en") == []  # cannot be written here, so do not ask about it


def test_switch_samples_missing_and_same(tmp_path):
    import shutil

    from rudinex.parts import switch_samples
    files = _git_samples(tmp_path)
    shutil.rmtree(tmp_path / "skills/plan")
    (tmp_path / "agents/checker.md").unlink()
    assert switch_samples(tmp_path, "ja") == []
    assert all((tmp_path / rel).read_bytes() == text for rel, text in files.items() if (tmp_path / rel).exists())
    assert switch_samples(tmp_path, "en") == []
    assert not (tmp_path / "skills/plan").exists() and not (tmp_path / "agents/checker.md").exists()


def test_switch_samples_reads_other_forms(tmp_path):
    from rudinex.parts import switch_samples
    _git_samples(tmp_path)
    ja = _sample("ja", "todo-app")[0]
    path = tmp_path / "skills/todo-app/SKILL.md"
    path.write_text(path.read_text(encoding="utf-8").replace(f'description: "{ja}"', f"description: >\n  {ja}"), encoding="utf-8")
    assert switch_samples(tmp_path, "en") == []
    assert _now(tmp_path, "todo-app") == _sample("en", "todo-app")
