"""ハーネスの上限：AI の暴走と、料金の上がりすぎを防ぐための数。

画面の［設定］の「エージェントの上限」で変えられ、.env に残ります。
上限を上げると、AI は長く・広く働けますが、1つの指示の料金も上がります。
下の表の「範囲」より大きくしたいときは、この表の数を書き換えてください。
"""

import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass

from rudinex.lang import t


@dataclass(frozen=True)
class Limit:
    label: str  # 画面の名前
    unit: str
    default: int
    low: int  # 範囲の下
    high: int  # 範囲の上
    env: str  # .env での名前
    label_en: str = ""  # English の画面の名前
    unit_en: str = ""


LIMITS = {
    "max_steps": Limit("1つの指示で AI に問い合わせる回数", "回", 10, 1, 100, "RUDINEX_MAX_STEPS", "AI calls per request", "calls"),
    "sub_max_steps": Limit("サブエージェントが AI に問い合わせる回数", "回", 5, 1, 50, "RUDINEX_SUB_MAX_STEPS", "AI calls per sub-agent", "calls"),
    "result_chars": Limit("道具の結果の長さ", "文字", 10_000, 1_000, 100_000, "RUDINEX_RESULT_CHARS", "Length of a tool result", "characters"),
    "list_files": Limit("一覧に出すファイルの数", "件", 200, 10, 5_000, "RUDINEX_LIST_FILES", "Files shown in a listing", "items"),
    "search_matches": Limit("検索で出す件数", "件", 100, 10, 1_000, "RUDINEX_SEARCH_MATCHES", "Search matches shown", "items"),
    "line_chars": Limit("検索の結果の1行の長さ", "文字", 200, 50, 500, "RUDINEX_LINE_CHARS", "Length of a search result line", "characters"),
    "search_file_mb": Limit("検索で読むファイルの大きさ", "MB", 1, 1, 100, "RUDINEX_SEARCH_FILE_MB", "Largest file searched", "MB"),
    "command_seconds": Limit("コマンドを止めるまでの時間", "秒", 60, 5, 600, "RUDINEX_COMMAND_SECONDS", "Time before a command is stopped", "seconds"),
    "mcp_seconds": Limit("外の道具（MCP）を待つ時間", "秒", 60, 5, 600, "RUDINEX_MCP_SECONDS", "Time to wait for external tools (MCP)", "seconds"),
    # 会話の部分（人の指示、AI の返事、道具の結果）がこれを超えたら、次の指示の前に AI に要約させて縮める
    "compact_tokens": Limit("会話を自動で縮めるトークン数（会話の部分）", "トークン", 40_000, 10_000, 1_000_000, "RUDINEX_COMPACT_TOKENS", "Tokens before the conversation is compacted (conversation part)", "tokens"),
    # 業務日誌（~/.config/rudinex/MEMORY.md）を毎回 AI に送る長さ。超えた分は送らず、AI は新しく足せない
    "memory_chars": Limit("業務日誌の長さ", "文字", 4_000, 1_000, 25_000, "RUDINEX_MEMORY_CHARS", "Length of the work journal", "characters"),
}


def defaults() -> dict[str, int]:
    return {name: limit.default for name, limit in LIMITS.items()}


def get(settings: dict, name: str) -> int:
    """settings（画面の設定）の上限。なければ既定の値。"""
    return settings.get("limits", {}).get(name, LIMITS[name].default)


def from_env(environ: Mapping[str, str] = os.environ) -> dict[str, int]:
    """.env（環境変数）から読む。ない、整数でない、範囲の外なら、その上限だけ既定の値にする（起動は止めない）。"""
    values = defaults()
    for name, limit in LIMITS.items():
        raw = environ.get(limit.env, "")
        # isascii() も見る：isdigit() は「²」も数字とみなすが、int() では読めない
        if raw.isascii() and raw.isdigit() and limit.low <= int(raw) <= limit.high:
            values[name] = int(raw)
    return values


def check(values) -> dict[str, int]:
    """画面から届いた上限を確かめる。1つでも変なら ValueError（文はそのまま画面に出す）。"""
    if not isinstance(values, dict):
        raise ValueError(t("上限は {名前: 数} の形で送ってください。", "Send limits as {name: number}."))
    for name, value in values.items():
        limit = LIMITS.get(name)
        if limit is None:
            raise ValueError(t(f"{name} という上限はありません。", f"There is no limit called {name}."))
        # type で比べる：True は int の仲間で、20.0 は小数なので、どちらも断る
        if type(value) is not int or not limit.low <= value <= limit.high:
            raise ValueError(t(f"{limit.label}は {limit.low}〜{limit.high} {limit.unit}で入れてください。",
                               f"{limit.label_en}: enter {limit.low} to {limit.high} {limit.unit_en}."))
    return dict(values)


def table() -> list[dict]:
    """画面の入力欄を作るための表（.env の名前は渡さない）。"""
    return [{"name": name, **{k: v for k, v in asdict(limit).items() if k not in ("env", "label_en", "unit_en")},
             "label": t(limit.label, limit.label_en), "unit": t(limit.unit, limit.unit_en)}
            for name, limit in LIMITS.items()]
