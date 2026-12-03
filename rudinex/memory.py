"""業務日誌（Memory）：会話が終わっても覚えておくことを書く帳面（~/.config/rudinex/MEMORY.md）。

AI は前の会話を覚えていません。覚えているように見えるのは、ハーネスがここに書き、次の会話の台本に入れているからです。

  - `- ` で始まる行が1項目（1行、200 文字まで）。ほかの行（見出しや人のメモ）も台本に入るが、項目には数えない
  - AI は道具 memory で1項目ずつ足す・直す・消す。書くたびに人が承認する（edit）
  - 人は画面で読んで、直せる（view、save）
  - Rudinex の外での書き換え（コマンドやエディタ）は、ここが覚えた中身の SHA-256 と比べて見つける。
    人が画面で確かめる（accept）まで、台本に入れず、道具でも書かない
"""

import hashlib
import re
import threading
from collections.abc import Callable
from pathlib import Path

from . import safety, store

PATH = Path.home() / ".config" / "rudinex" / "MEMORY.md"  # Rudinex のフォルダ（作業フォルダ）の外。AI のファイルの道具は届かない
PLACE = "~/.config/rudinex/MEMORY.md"  # 画面とエラーの文に出す形（ユーザー名を出さない）
HEADER = "# 業務日誌（Rudinex の Memory）"
ITEM_CHARS = 200
TOO_LONG = "（長すぎるので、ここから先は送っていません）"
FULL = "日誌がいっぱいです。古いものを remove するか、似たものを change でまとめてから足してください。"
CHANGED = (f"エラー: 業務日誌が Rudinex の外で変わりました（{PLACE}）。"
           "人が画面で中身を確かめるまで書けません。人に、部屋の業務日誌を開いて確かめるよう頼んでください。")
CHANGED_WHILE_ASKING = "エラー: 承認を待つあいだに業務日誌が変わりました。書き込みをやめました。"
DONE = {"add": "業務日誌に足しました。", "change": "業務日誌の項目を直しました。", "remove": "業務日誌から消しました。"}

_lock = threading.Lock()  # 書き換えを1つずつにする（AI の道具と、人の保存）
# Rudinex が最後に信じた中身の SHA-256（プロセスの中だけ。ファイルに残すと、コマンドで一緒に書き換えられる）。None はまだ何も信じていない
_known: str | None = None


class JournalError(Exception):
    """人の保存を断る理由（文はそのまま画面に出す）。"""


class Stale(JournalError):
    """画面が読んだあとで、日誌が変わっていた。"""


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _state() -> str:
    """今のファイルの SHA-256（読めない形でもそのままのバイトで）。ファイルがなければ ""。"""
    try:
        return hashlib.sha256(PATH.read_bytes()).hexdigest()
    except FileNotFoundError:
        return ""


def read() -> tuple[str, Path | None]:
    """中身（なければ ""）と、UTF-8 で読めずに名前を変えて残した場所。"""
    try:
        return PATH.read_bytes().decode("utf-8"), None
    except FileNotFoundError:
        return "", None
    except UnicodeDecodeError:
        return "", store.set_aside(PATH)


def entries(text: str) -> list[str]:
    """`- ` で始まる行の、前後の空白（と CR）を除いた文。"""
    return [line[2:].strip() for line in text.split("\n") if line.startswith("- ")]


def _lines(text: str) -> list[str]:
    """改行（\n）を付けたままの行。splitlines と違い、改ページや U+2028 では分けない（entries と同じ分け方）。"""
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def start() -> None:
    """起動したときのファイルを信じる（人がエディタで書いたものを、毎回止めないため）。"""
    global _known
    read()  # 読めないものは名前を変えて残す
    _known = _state()


def changed() -> bool:
    """Rudinex の外で変わったか（まだ何も信じていなければ False）。"""
    return _known is not None and _state() != _known


def accept(sha256: str) -> None:
    """人が画面で確かめた中身を信じる。見せたあとで変わっていれば Stale。"""
    global _known
    with _lock:
        if sha256 != _state():
            raise Stale("業務日誌が、画面に出したあとで変わりました。読み直してから確かめてください。")
        _known = sha256


def prompt_text(limit: int) -> str:
    """台本に入れる文。項目もメモもなければ ""。limit を超えたら、行の途中で切らずに入るところまで。"""
    text, _ = read()
    if not text.replace(HEADER, "", 1).strip():
        return ""
    if len(text) <= limit:
        return text.rstrip()
    kept, size = [], 0
    for line in _lines(text):
        size += len(line)
        if size > limit:
            break
        kept.append(line)
    return "".join(kept).rstrip() + "\n" + TOO_LONG


def _refusal(text: str) -> str | None:
    """日誌に書けない文なら、その理由。AI が書くときも、人が保存するときも使う。"""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return "UTF-8 で書けない文字が入っています。"
    if safety.redact(text)[0] != text:
        return "キーやトークンのような文字が入っています。秘密は日誌に書けません。"
    codes = safety.reveal(text)[1]
    if codes:
        return f"見えない文字が入っています（{', '.join(codes)}）。"
    if safety.MARK.search(text) or safety.REDACTED in text:
        return "見えない文字の印（[U+…]）か、伏せたキーの跡（[伏せたキー]）が残っています。その部分を消してください。"
    return None


def _check_args(action: str, text: str, old: str) -> str | None:
    if action not in DONE:
        return "action は add（足す）、change（直す）、remove（消す）のどれかにしてください。"
    if action == "add" and old:
        return "add には old を付けません（直すときは change）。"
    if action != "add" and not old.strip():
        return f"{action} には old（日誌にある今の項目と同じ文）を付けてください。"
    if action == "remove":
        return None
    if not text.strip():
        return "text（日誌に書く1項目）が空です。"
    if re.search(r"[\r\n\x0b\x0c\x1c-\x1e\x85  ]", text):
        return "1項目は1行で書いてください（改行は入れられません）。"
    if len(text.strip()) > ITEM_CHARS:
        return f"1項目は {ITEM_CHARS} 文字までです（今は {len(text.strip())} 文字）。短くまとめてください。"
    return _refusal(text)


def _same(text: str) -> str:
    """重なりを比べる形：空白と、終わりの句読点を除く（「書く」と「書く。」を同じとみなす）。"""
    return re.sub(r"\s+", "", text).rstrip("。.．!！?？")


def _after(before: str, action: str, text: str, old: str) -> str:
    """書いたあとの日誌。書けなければ「エラー: …」で始まる文。"""
    lines = _lines(before)
    found = [i for i, line in enumerate(lines) if line.startswith("- ") and line[2:].strip() == old.strip()]
    if action == "add":
        if _same(text) in {_same(e) for e in entries(before)}:
            return "エラー: 同じ項目がもうあります。言い方を変えたいときは change で直してください。"
        head = before if before else HEADER + "\n"
        return head + ("" if head.endswith("\n") else "\n") + f"- {text}\n"
    if not found:
        return f"エラー: 「{old.strip()[:60]}」という項目が日誌にありません。日誌の項目と同じ文を old に書いてください。"
    if len(found) > 1:
        return f"エラー: 「{old.strip()[:60]}」という項目が {len(found)} つあります。1つずつ直せないので、人に画面で直すよう頼んでください。"
    line = lines[found[0]]
    end = line[len(line.rstrip("\r\n")):]
    lines[found[0]] = f"- {text}{end}" if action == "change" else ""
    return "".join(lines)


def edit(action: str, text: str, old: str, *, limit: int, ask: Callable[[dict], bool]) -> str:
    """AI の道具 memory の本体。結果の文を返す（成功も「エラー: …」も）。ask は人に承認を聞き、許可なら True。"""
    global _known
    text, old = (text or "").strip(), old or ""
    problem = _check_args(action, text, old)
    if problem:
        return "エラー: " + problem
    if changed():
        return CHANGED
    state = _state()
    before, kept = read()
    if kept:
        return f"エラー: 業務日誌が UTF-8 で読めなかったので、{kept.name} に名前を変えて残しました。もう一度書いてください。"
    after = _after(before, action, text, old)
    if after.startswith("エラー: "):
        return after
    if len(after) > limit and len(after) > len(before):
        return FULL
    danger = [f"指示のような文があります（{f['match']}）" for f in safety.inspect(text)[1] if f["kind"] == "injection"]
    detail = {"action": action, "text": text, "old": old.strip(), "diff": safety.make_diff("MEMORY.md", before, after), "danger": danger}
    if not ask(detail):
        return "ユーザーが書き込みを拒否しました。"
    with _lock:
        if _state() != state:
            return CHANGED_WHILE_ASKING
        store.write_text(PATH, after)
        _known = digest(after)
    return DONE[action]


def save(text: str, sha256: str) -> None:
    """人が画面で保存する。sha256 は画面が読んだときのもの。上限を超える長さと、200 文字を超える行は受け付ける。"""
    global _known
    problem = _refusal(text)
    with _lock:
        if sha256 != _state():
            raise Stale("業務日誌が、画面で開いたあとで変わりました。読み直してから直してください。")
        if problem:
            raise JournalError(problem)
        store.write_text(PATH, text)
        _known = digest(text)


def view(limit: int) -> dict:
    """画面に見せる形。text はキーを伏せ、見えない文字を印にしたもの。sha256 はファイルのそのままの中身のもの。"""
    text, kept = read()
    return {"text": safety.redact(safety.reveal(text)[0])[0], "entries": len(entries(text)), "chars": len(text),
            "limit": limit, "place": PLACE, "sha256": _state(), "changed": changed(), "broken": kept.name if kept else ""}
