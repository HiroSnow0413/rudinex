"""業務日誌（Memory）：会話が終わっても覚えておくことを書く帳面（~/.config/rudinex/MEMORY.md）。

AI は前の会話を覚えていません。覚えているように見えるのは、ハーネスがここに書き、次の会話の台本に入れているからです。

  - `- ` で始まる行が1項目（1行、200 文字まで）。ほかの行（見出しや人のメモ）も台本に入るが、項目には数えない
  - AI は道具 memory で1項目ずつ足す・直す・消す。書くたびに人が承認する（edit）
  - 人は画面で読んで、直せる（view、save）
  - Rudinex の外での書き換え（コマンドやエディタ）は、ここが覚えた中身の SHA-256 と比べて見つける。
    人が画面で確かめる（accept）まで、台本に入れず、道具でも書かない
"""

import contextlib
import hashlib
import os
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import safety, store
from rudinex.lang import t

PATH = Path.home() / ".config" / "rudinex" / "MEMORY.md"  # Rudinex のフォルダ（作業フォルダ）の外。AI のファイルの道具は届かない
PLACE = "~/.config/rudinex/MEMORY.md"  # 画面とエラーの文に出す形（ユーザー名を出さない）
HEADER = "# 業務日誌（Rudinex の Memory）"
ITEM_CHARS = 200
# 文は（日本語, English）の組。使うときに t(*TOO_LONG) のように、そのときの言語を選ぶ
TOO_LONG = ("（長すぎるので、ここから先は送っていません）", "(too long; the rest was not sent)")
FULL = ("日誌がいっぱいです。古いものを remove するか、似たものを change でまとめてから足してください。",
        "The journal is full. remove old items, or merge similar ones with change, before adding.")
CHANGED = (f"エラー: 業務日誌が Rudinex の外で変わりました（{PLACE}）。"
           "人が画面で中身を確かめるまで書けません。人に、部屋の業務日誌を開いて確かめるよう頼んでください。",
           f"Error: the work journal was changed outside Rudinex ({PLACE}). "
           "It cannot be written until the person checks it on the screen. Ask them to open the work journal in the room and check it.")
CHANGED_WHILE_ASKING = ("エラー: 承認を待つあいだに業務日誌が変わりました。書き込みをやめました。",
                        "Error: the work journal changed while waiting for approval. Nothing was written.")
DONE = {"add": ("業務日誌に足しました。", "Added to the work journal."),
        "change": ("業務日誌の項目を直しました。", "Changed the item in the work journal."),
        "remove": ("業務日誌から消しました。", "Removed from the work journal.")}
SENTENCE_ENDS = "。.．!！?？"  # 重なりを比べるときに、終わりから除く句読点

_lock = threading.Lock()  # 書き換えを1つずつにする（AI の道具と、人の保存）
# Rudinex が最後に信じた中身の SHA-256。None はまだ何も信じていない。
# 同じ値を MEMORY.sha256 にも残す（確かめないまま起動し直しても、外での書き換えを信じないため。
# コマンドで両方を書き換えれば抜けられるが、ふつうの仕込みには効く）
_known: str | None = None
_broken = ""  # 読めずに名前を変えて残したファイルの名前（人が確かめるまで、画面に出す）
UNREADABLE = "unreadable"  # 読めない日誌の印（どの SHA-256 とも同じにならない）


class JournalError(Exception):
    """人の保存を断る理由（文はそのまま画面に出す）。"""


class Stale(JournalError):
    """画面が読んだあとで、日誌が変わっていた。"""


@dataclass(frozen=True)
class _Look:
    """1回の読み取り。比べるのも、台本に入れるのも、画面に見せるのも、同じ1回から作る（間に入れ替えられないように）。"""
    text: str
    sha: str  # ファイルのそのままのバイトの SHA-256。ファイルがなければ ""、読めなければ UNREADABLE


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _known_path() -> Path:
    return PATH.with_name("MEMORY.sha256")


def _raw() -> bytes | None:
    """ファイルのそのままのバイト。なければ None。読めない（権限がない、フォルダ、リンク）なら OSError。"""
    if PATH.is_symlink():  # リンクの先（ほかの秘密のファイルかもしれない）は読まない
        raise OSError(t("リンクです", "It is a link"))
    try:
        fd = os.open(PATH, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read()


def _look() -> _Look:
    global _broken
    try:
        raw = _raw()
    except OSError:
        return _Look("", UNREADABLE)
    if raw is None:
        return _Look("", "")
    sha = hashlib.sha256(raw).hexdigest()
    try:
        return _Look(raw.decode("utf-8-sig"), sha)  # 先頭の BOM は外す（1行目の項目を直せるように）
    except UnicodeDecodeError:
        kept = store.set_aside(PATH)
        if kept == PATH:  # 名前を変えられなかった
            return _Look("", sha)
        _broken = kept.name
        return _Look("", "")


def _outside(look: _Look) -> bool:
    """Rudinex の外で変わったか、読めないか。"""
    return look.sha == UNREADABLE or (_known is not None and look.sha != _known)


def _trust(sha: str) -> None:
    """この中身を信じる。起動し直しても覚えているように、ファイルにも残す。"""
    global _known
    _known = sha
    with contextlib.suppress(OSError):  # 残せなくても、動いている間は守れる
        store.write_text(_known_path(), sha + "\n")


def read() -> tuple[str, Path | None]:
    """中身（なければ ""）と、UTF-8 で読めずに名前を変えて残した場所（この読み取りで残したときだけ）。"""
    before = _broken
    text = _look().text
    return text, (PATH.with_name(_broken) if _broken != before else None)


def entries(text: str) -> list[str]:
    """`- ` で始まる行の、前後の空白（と CR）を除いた文。"""
    return [line[2:].strip() for line in text.split("\n") if line.startswith("- ")]


def _lines(text: str) -> list[str]:
    """改行（\n）を付けたままの行。splitlines と違い、改ページや U+2028 では分けない（entries と同じ分け方）。"""
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def start() -> None:
    """起動したとき。前に信じた中身を覚えていれば、それと比べる。初めてなら、今のファイルを信じる。"""
    global _known
    look = _look()
    try:
        saved = _known_path().read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        saved = None
    if saved is not None and (saved in ("", UNREADABLE) or re.fullmatch(r"[0-9a-f]{64}", saved)) and saved != look.sha:
        _known = saved  # 止めている間か、前に動いていた間に、外で変わった。人が確かめるまで信じない
    elif look.sha != UNREADABLE:
        _trust(look.sha)
    else:
        _known = ""


def changed() -> bool:
    """Rudinex の外で変わったか、読めないか（まだ何も信じていなければ、読めないときだけ True）。"""
    return _outside(_look())


def accept(sha256: str) -> None:
    """人が画面で確かめた中身を信じる。見せたあとで変わっていれば Stale。"""
    global _broken
    with _lock:
        look = _look()
        if look.sha == UNREADABLE:
            raise JournalError(t(*UNREADABLE_TEXT))
        if sha256 != look.sha:
            raise Stale(t("業務日誌が、画面に出したあとで変わりました。読み直してから確かめてください。",
                          "The work journal changed after it was shown. Reload it, then check it."))
        _trust(sha256)
        _broken = ""


UNREADABLE_TEXT = (f"業務日誌（{PLACE}）が読めません（読む権限がない、フォルダになっている、リンクになっている、など）。"
                   "Finder やエクスプローラーで直してください。",
                   f"Cannot read the work journal ({PLACE}) (no permission, it is a folder, it is a link, etc.). "
                   "Fix it in Finder or File Explorer.")


def _cut(text: str, limit: int) -> str:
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
    return "".join(kept).rstrip() + "\n" + t(*TOO_LONG)


def for_prompt(limit: int) -> tuple[str, bool]:
    """台本に入れる文と、Rudinex の外で変わったか（変わっていれば文は ""）。1回の読み取りで決める。"""
    look = _look()
    if _outside(look):
        return "", True
    return _cut(look.text, limit), False


def prompt_text(limit: int) -> str:
    """台本に入れる文。項目もメモもなければ ""。limit を超えたら、行の途中で切らずに入るところまで。"""
    return for_prompt(limit)[0]


def _refusal(text: str) -> str | None:
    """日誌に書けない文なら、その理由。AI が書くときも、人が保存するときも使う。"""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return t("UTF-8 で書けない文字が入っています。", "It contains characters that cannot be written as UTF-8.")
    if safety.redact(text)[0] != text:
        return t("キーやトークンのような文字が入っています。秘密は日誌に書けません。",
                 "It contains something that looks like a key or token. Secrets cannot go in the journal.")
    codes = safety.reveal(text)[1]
    if codes:
        return t(f"見えない文字が入っています（{', '.join(codes)}）。", f"It contains invisible characters ({', '.join(codes)}).")
    if safety.MARK.search(text) or safety.REDACTED in text:
        return t("見えない文字の印（[U+…]）か、伏せたキーの跡（[伏せたキー]）が残っています。その部分を消してください。",
                 f"It still contains a mark for an invisible character ([U+…]) or a hidden key ({safety.REDACTED}). Remove that part.")
    return None


def _check_args(action: str, text: str, old: str) -> str | None:
    if action not in DONE:
        return t("action は add（足す）、change（直す）、remove（消す）のどれかにしてください。", "action must be add, change or remove.")
    if action == "add" and old:
        return t("add には old を付けません（直すときは change）。", "add does not take old (use change to edit an item).")
    if action != "add" and not old.strip():
        return t(f"{action} には old（日誌にある今の項目と同じ文）を付けてください。",
                 f"{action} needs old (the same text as the current item in the journal).")
    if action == "remove":
        return None
    if not text.strip():
        return t("text（日誌に書く1項目）が空です。", "text (the item to write in the journal) is empty.")
    if re.search(r"[\r\n\x0b\x0c\x1c-\x1e\x85  ]", text):
        return t("1項目は1行で書いてください（改行は入れられません）。", "Write each item on one line (no line breaks).")
    if len(text.strip()) > ITEM_CHARS:
        return t(f"1項目は {ITEM_CHARS} 文字までです（今は {len(text.strip())} 文字）。短くまとめてください。",
                 f"An item can be up to {ITEM_CHARS} characters (now {len(text.strip())}). Make it shorter.")
    return _refusal(text)


def _same(text: str) -> str:
    """重なりを比べる形：空白と、終わりの句読点を除く（「書く」と「書く。」を同じとみなす）。"""
    return re.sub(r"\s+", "", text).rstrip(SENTENCE_ENDS)


class _Refused(Exception):
    """_after が書けないと決めた。文は AI に返す「エラー: …」。"""


def _after(before: str, action: str, text: str, old: str) -> str:
    """書いたあとの日誌。書けなければ _Refused。"""
    lines = _lines(before)
    found = [i for i, line in enumerate(lines) if line.startswith("- ") and line[2:].strip() == old.strip()]
    if action == "add":
        if _same(text) in {_same(e) for e in entries(before)}:
            raise _Refused(t("エラー: 同じ項目がもうあります。言い方を変えたいときは change で直してください。",
                             "Error: the same item already exists. To change the wording, use change."))
        head = before if before else HEADER + "\n"
        return head + ("" if head.endswith("\n") else "\n") + f"- {text}\n"
    if not found:
        raise _Refused(t(f"エラー: 「{old.strip()[:60]}」という項目が日誌にありません。日誌の項目と同じ文を old に書いてください。",
                         f"Error: there is no item \"{old.strip()[:60]}\" in the journal. Write the same text as the journal item in old."))
    if len(found) > 1:
        raise _Refused(t(f"エラー: 「{old.strip()[:60]}」という項目が {len(found)} つあります。1つずつ直せないので、人に画面で直すよう頼んでください。",
                         f"Error: there are {len(found)} items \"{old.strip()[:60]}\". They cannot be edited one by one, so ask the person to fix them on the screen."))
    line = lines[found[0]]
    end = line[len(line.rstrip("\r\n")):]
    lines[found[0]] = f"- {text}{end}" if action == "change" else ""
    return "".join(lines)


def edit(action: str, text: str, old: str, *, limit: int, ask: Callable[[dict], bool]) -> str:
    """AI の道具 memory の本体。結果の文を返す（成功も「エラー: …」も）。ask は人に承認を聞き、許可なら True。"""
    text, old = (text or "").strip(), old or ""
    problem = _check_args(action, text, old)
    if problem:
        return t("エラー: ", "Error: ") + problem
    broken = _broken
    look = _look()
    if look.sha == UNREADABLE:
        return t("エラー: ", "Error: ") + t(*UNREADABLE_TEXT)
    if _outside(look):
        return t(*CHANGED)
    if _broken != broken:
        return t(f"エラー: 業務日誌が UTF-8 で読めなかったので、{_broken} に名前を変えて残しました。もう一度書いてください。",
                 f"Error: the work journal could not be read as UTF-8, so it was kept under the name {_broken}. Write it again.")
    before = look.text
    if action == "change":
        if _same(text) == _same(old):
            return t("エラー: text が old と同じです。直すことがないので、書きませんでした。",
                     "Error: text is the same as old. There is nothing to change, so nothing was written.")
        if _same(text) in {_same(e) for e in entries(before) if e != old.strip()}:
            return t("エラー: 同じ意味の項目がもうあります。直すかわりに、古いほうを remove してください。",
                     "Error: an item with the same meaning already exists. Instead of changing this one, remove the old one.")
    try:
        after = _after(before, action, text, old)
    except _Refused as e:
        return str(e)
    if len(after) > limit and len(after) > len(before):
        return t(*FULL)
    danger = [t(f"指示のような文があります（{f['match']}）", f"It contains text that looks like an instruction ({f['match']})") for f in safety.inspect(text)[1] if f["kind"] == "injection"]
    detail = {"action": action, "text": text, "old": old.strip(), "diff": safety.make_diff("MEMORY.md", before, after), "danger": danger}
    if not ask(detail):
        return t("ユーザーが書き込みを拒否しました。", "The user declined the write.")
    with _lock:
        if _look().sha != look.sha:
            return t(*CHANGED_WHILE_ASKING)
        store.write_text(PATH, after)
        _trust(digest(after))
    return t(*DONE[action])


def save(text: str, sha256: str) -> None:
    """人が画面で保存する。sha256 は画面が読んだときのもの。上限を超える長さと、200 文字を超える行は受け付ける。"""
    global _broken
    problem = _refusal(text)
    with _lock:
        look = _look()
        if look.sha == UNREADABLE:
            raise JournalError(t(*UNREADABLE_TEXT))
        if sha256 != look.sha:
            raise Stale(t("業務日誌が、画面で開いたあとで変わりました。読み直してから直してください。",
                          "The work journal changed after you opened it. Reload it, then edit it."))
        if problem:
            raise JournalError(problem)
        store.write_text(PATH, text)
        _trust(digest(text))
        _broken = ""


def view(limit: int) -> dict:
    """画面に見せる形。text はキーを伏せ、見えない文字を印にしたもの。sha256 は同じ1回の読み取りのそのままのバイトのもの。"""
    look = _look()
    text = look.text
    return {"text": safety.redact(safety.reveal(text)[0])[0], "entries": len(entries(text)), "chars": len(text),
            "limit": limit, "place": PLACE, "sha256": look.sha, "changed": _outside(look),
            "unreadable": look.sha == UNREADABLE, "broken": _broken}
