import pytest

from rudinex import limits


def test_defaults_follow_the_spec():
    assert limits.defaults() == {"max_steps": 10, "sub_max_steps": 5, "result_chars": 10000, "list_files": 200,
                                 "search_matches": 100, "line_chars": 200, "search_file_mb": 1, "command_seconds": 60, "mcp_seconds": 60,
                                 "compact_tokens": 40000, "eval_rounds": 3, "memory_chars": 4000}


def test_get_falls_back_to_default():
    assert limits.get({}, "max_steps") == 10
    assert limits.get({"limits": {"max_steps": 3}}, "max_steps") == 3


def test_from_env_reads_values():
    assert limits.from_env({"RUDINEX_MAX_STEPS": "20"})["max_steps"] == 20


@pytest.mark.parametrize("raw", ["abc", "0", "101", "", "2.5", " 20x", "-3", "²"])
def test_from_env_ignores_bad_values(raw):
    assert limits.from_env({"RUDINEX_MAX_STEPS": raw})["max_steps"] == 10


def test_check_accepts_ints():
    assert limits.check({"max_steps": 20, "command_seconds": 5}) == {"max_steps": 20, "command_seconds": 5}


@pytest.mark.parametrize("value", [True, 2.5, 20.0, "20", 0, 101, None])
def test_check_rejects_bad_values(value):
    with pytest.raises(ValueError, match="1つの指示のエージェントループの回数（AI を呼ぶ回数）は 1〜100 回で入れてください"):
        limits.check({"max_steps": value})


def test_check_rejects_unknown_name_and_non_dict():
    with pytest.raises(ValueError, match="foo という上限はありません"):
        limits.check({"foo": 1})
    with pytest.raises(ValueError, match="の形で送ってください"):
        limits.check("abc")


def test_table_for_screen():
    row = limits.table()[0]
    assert row == {"name": "max_steps", "label": "1つの指示のエージェントループの回数（AI を呼ぶ回数）", "unit": "回", "default": 10, "low": 1, "high": 100}
    assert len(limits.table()) == 12


def test_compact_tokens_limit():
    limit = limits.LIMITS["compact_tokens"]
    assert limit.default == 40_000 and (limit.low, limit.high) == (10_000, 1_000_000)
    assert limit.label == "会話を自動でコンパクトするトークン数（会話の部分）" and limit.unit == "トークン" and limit.env == "RUDINEX_COMPACT_TOKENS"


def test_memory_chars_limit():
    limit = limits.LIMITS["memory_chars"]
    assert (limit.default, limit.low, limit.high) == (4_000, 1_000, 25_000)
    assert limit.label == "メモリの長さ" and limit.unit == "文字" and limit.env == "RUDINEX_MEMORY_CHARS"


def test_table_follows_lang(monkeypatch):
    from rudinex import lang
    monkeypatch.setenv("RUDINEX_LANG", "en")
    for row in limits.table():
        assert not lang.JAPANESE.search(row["label"] + row["unit"]), row
    with pytest.raises(ValueError) as e:
        limits.check({"max_steps": 0})
    assert not lang.JAPANESE.search(str(e.value))
    monkeypatch.setenv("RUDINEX_LANG", "ja")
    assert limits.table()[0]["label"] == "1つの指示のエージェントループの回数（AI を呼ぶ回数）" and limits.table()[0]["unit"] == "回"
