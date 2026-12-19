"""Harness limits: numbers that keep the AI from running away and costs from climbing too high.

You can change them under the agent limits in [Settings] on screen; they are saved in .env.
Raising a limit lets the AI work longer and wider, but the cost of one instruction goes up too.
To go above the "range" in the table below, edit the numbers in this table.
"""

import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass

from rudinex.lang import t


@dataclass(frozen=True)
class Limit:
    label: str  # name shown on screen
    unit: str
    default: int
    low: int  # lower end of the range
    high: int  # upper end of the range
    env: str  # name in .env
    label_en: str = ""  # name shown on screen in English
    unit_en: str = ""


LIMITS = {
    "max_steps": Limit("1つの指示のエージェントループの回数（AI を呼ぶ回数）", "回", 10, 1, 100, "RUDINEX_MAX_STEPS", "Agent loop rounds per request (calls to the AI)", "calls"),
    "sub_max_steps": Limit("サブエージェントのエージェントループの回数（AI を呼ぶ回数）", "回", 5, 1, 50, "RUDINEX_SUB_MAX_STEPS", "Agent loop rounds per sub-agent (calls to the AI)", "calls"),
    "result_chars": Limit("ツールの結果の長さ", "文字", 10_000, 1_000, 100_000, "RUDINEX_RESULT_CHARS", "Length of a tool result", "characters"),
    "list_files": Limit("一覧に出すファイルの数", "件", 200, 10, 5_000, "RUDINEX_LIST_FILES", "Files shown in a listing", "items"),
    "search_matches": Limit("検索で出す件数", "件", 100, 10, 1_000, "RUDINEX_SEARCH_MATCHES", "Search matches shown", "items"),
    "line_chars": Limit("検索の結果の1行の長さ", "文字", 200, 50, 500, "RUDINEX_LINE_CHARS", "Length of a search result line", "characters"),
    "search_file_mb": Limit("検索で読むファイルの大きさ", "MB", 1, 1, 100, "RUDINEX_SEARCH_FILE_MB", "Largest file searched", "MB"),
    "command_seconds": Limit("コマンドを止めるまでの時間", "秒", 60, 5, 600, "RUDINEX_COMMAND_SECONDS", "Time before a command is stopped", "seconds"),
    "mcp_seconds": Limit("MCP のツールを待つ時間", "秒", 60, 5, 600, "RUDINEX_MCP_SECONDS", "Time to wait for MCP tools", "seconds"),
    # Once the conversation part (the person's instructions, the AI's replies, tool results) goes past this, the AI summarizes it to make it shorter before the next instruction
    "compact_tokens": Limit("会話を自動でコンパクトするトークン数（会話の部分）", "トークン", 40_000, 10_000, 1_000_000, "RUDINEX_COMPACT_TOKENS", "Tokens before the conversation is compacted (conversation part)", "tokens"),
    # How many times the evaluator runs the check command in one instruction (after a failure, the AI fixes the code and it is checked again)
    "eval_rounds": Limit("検品の回数（不合格なら AI が直す）", "回", 3, 1, 10, "RUDINEX_EVAL_ROUNDS", "Evaluator checks (the AI fixes the code after a failure)", "times"),
    # How much of the memory (~/.config/rudinex/MEMORY.md) is sent to the AI each time. Anything past it is not sent, and the AI cannot add new entries
    "memory_chars": Limit("メモリの長さ", "文字", 4_000, 1_000, 25_000, "RUDINEX_MEMORY_CHARS", "Length of the memory", "characters"),
}


def defaults() -> dict[str, int]:
    return {name: limit.default for name, limit in LIMITS.items()}


def get(settings: dict, name: str) -> int:
    """The limit from settings (the on-screen settings). The default value if there is none."""
    return settings.get("limits", {}).get(name, LIMITS[name].default)


def from_env(environ: Mapping[str, str] = os.environ) -> dict[str, int]:
    """Read from .env (environment variables). If a value is missing, not an integer, or out of range, only that limit falls back to its default (startup is not stopped)."""
    values = defaults()
    for name, limit in LIMITS.items():
        raw = environ.get(limit.env, "")
        # Check isascii() too: isdigit() counts "²" as a digit, but int() cannot read it
        if raw.isascii() and raw.isdigit() and limit.low <= int(raw) <= limit.high:
            values[name] = int(raw)
    return values


def check(values) -> dict[str, int]:
    """Check the limits that arrived from the screen. If even one is wrong, raise ValueError (its message is shown on screen as is)."""
    if not isinstance(values, dict):
        raise ValueError(t("上限は {名前: 数} の形で送ってください。", "Send limits as {name: number}."))
    for name, value in values.items():
        limit = LIMITS.get(name)
        if limit is None:
            raise ValueError(t(f"{name} という上限はありません。", f"There is no limit called {name}."))
        # Compare with type: True counts as an int and 20.0 is a float, so refuse both
        if type(value) is not int or not limit.low <= value <= limit.high:
            raise ValueError(t(f"{limit.label}は {limit.low}〜{limit.high} {limit.unit}で入れてください。",
                               f"{limit.label_en}: enter {limit.low} to {limit.high} {limit.unit_en}."))
    return dict(values)


def table() -> list[dict]:
    """The table used to build the input fields on screen (the .env names are not passed)."""
    return [{"name": name, **{k: v for k, v in asdict(limit).items() if k not in ("env", "label_en", "unit_en")},
             "label": t(limit.label, limit.label_en), "unit": t(limit.unit, limit.unit_en)}
            for name, limit in LIMITS.items()]
