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
    # Windows のメモ帳で作ったファイル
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
    # ほかのツールで作ったスキルを保存しても、Rudinex が知らない項目は消さない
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
    (root / "skills").mkdir(parents=True)
    (root / "skills/ext").symlink_to(outside)
    assert load_skills(root)["ext"]["description"] == "天気"  # 読むことはできる
    for act in (
        lambda: save_skill(root, name="ext", description="x", body="", icon="", create=False),
        lambda: delete_skill(root, "ext"),
    ):
        with pytest.raises(PartError) as e:
            act()
        assert e.value.status == 400
    assert (outside / "SKILL.md").read_text(encoding="utf-8") == skill_md(name="ext")
