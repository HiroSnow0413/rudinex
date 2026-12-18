"""Memory: a notebook of things to remember after a conversation ends (~/.config/rudinex/MEMORY.md).

The AI does not remember earlier conversations. It only seems to, because the harness writes here and puts this into the next conversation's system prompt.

  - A line starting with `- ` is one item (one line, up to 200 characters). Other lines (headings, notes from a person) also go into the system prompt but are not counted as items
  - The AI adds, changes and removes one item at a time with the memory tool. A person approves every write (edit)
  - A person can read and edit it on the screen (view, save)
  - A change made outside Rudinex (a command or an editor) is found by comparing against the SHA-256 of the content this module last trusted.
    Until a person checks it on the screen (accept), it stays out of the system prompt and the tool does not write to it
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

PATH = Path.home() / ".config" / "rudinex" / "MEMORY.md"  # Outside Rudinex's folder (the work folder). The AI's file tools cannot reach it
PLACE = "~/.config/rudinex/MEMORY.md"  # The form shown in the screen and in error text (does not show the user name)
HEADER = "# Rudinex のメモリ"
HEADER_EN = "# Rudinex memory"  # chosen by the language when the file is first made; an existing heading is kept
OLD_HEADERS = ("# 業務日誌（Rudinex の Memory）", "# Work journal (Rudinex Memory)")  # headings from before "work journal" became "memory" (2026-12)
ITEM_CHARS = 200
# Each text is a (Japanese, English) pair. At the point of use, t(*TOO_LONG) picks the language in effect then
TOO_LONG = ("（長すぎるので、ここから先は送っていません）", "(too long; the rest was not sent)")
FULL = ("メモリがいっぱいです。古いものを remove するか、似たものを change でまとめてから足してください。",
        "The memory is full. remove old items, or merge similar ones with change, before adding.")
CHANGED = (f"エラー: メモリが Rudinex の外で変わりました（{PLACE}）。"
           "人が画面で中身を確かめるまで書けません。人に、部屋のメモリを開いて確かめるよう頼んでください。",
           f"Error: the memory was changed outside Rudinex ({PLACE}). "
           "It cannot be written until the person checks it on the screen. Ask them to open the memory in the room and check it.")
CHANGED_WHILE_ASKING = ("エラー: 承認を待つあいだにメモリが変わりました。書き込みをやめました。",
                        "Error: the memory changed while waiting for approval. Nothing was written.")
DONE = {"add": ("メモリに足しました。", "Added to the memory."),
        "change": ("メモリの項目を直しました。", "Changed the item in the memory."),
        "remove": ("メモリから消しました。", "Removed from the memory.")}
SENTENCE_ENDS = "。.．!！?？"  # Punctuation dropped from the end when comparing for overlap

_lock = threading.Lock()  # Makes writes happen one at a time (the AI's tool and the person's save)
# SHA-256 of the content Rudinex last trusted. None means nothing is trusted yet.
# The same value is also kept in MEMORY.sha256 (so that a restart without checking still does not trust a change made outside.
# Writing both with a command gets around this, but it works against ordinary prompt injection)
_known: str | None = None
_broken = ""  # Name of the file kept under a new name because it could not be read (shown on the screen until a person checks)
UNREADABLE = "unreadable"  # Mark for an unreadable memory file (never equal to any SHA-256)


class JournalError(Exception):
    """The reason for refusing a person's save (the text is shown on the screen as is)."""


class Stale(JournalError):
    """The memory changed after the screen read it."""


@dataclass(frozen=True)
class _Look:
    """One read. What is compared, put into the system prompt and shown on the screen is all made from the same single read (so it cannot be swapped in between)."""
    text: str
    sha: str  # SHA-256 of the file's exact bytes. "" if there is no file, UNREADABLE if it cannot be read


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _known_path() -> Path:
    return PATH.with_name("MEMORY.sha256")


def _raw() -> bytes | None:
    """The file's exact bytes. None if there is none. OSError if it cannot be read (no permission, a folder, a link)."""
    if PATH.is_symlink():  # Do not read what a link points to (it might be another secret file)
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
        return _Look(raw.decode("utf-8-sig"), sha)  # Drop a leading BOM (so the first line's item can be edited)
    except UnicodeDecodeError:
        kept = store.set_aside(PATH)
        if kept == PATH:  # It could not be renamed
            return _Look("", sha)
        _broken = kept.name
        return _Look("", "")


def _outside(look: _Look) -> bool:
    """Whether it changed outside Rudinex, or cannot be read."""
    return look.sha == UNREADABLE or (_known is not None and look.sha != _known)


def _trust(sha: str) -> None:
    """Trust this content. Also keep it in a file so it is remembered after a restart."""
    global _known
    _known = sha
    with contextlib.suppress(OSError):  # Even if it cannot be kept, it is still protected while running
        store.write_text(_known_path(), sha + "\n")


def read() -> tuple[str, Path | None]:
    """The content ("" if none), and the place where the file was kept under a new name because it was not readable as UTF-8 (only when this read kept it)."""
    before = _broken
    text = _look().text
    return text, (PATH.with_name(_broken) if _broken != before else None)


def entries(text: str) -> list[str]:
    """The text of each line starting with `- `, without surrounding whitespace (and CR)."""
    return [line[2:].strip() for line in text.split("\n") if line.startswith("- ")]


def _lines(text: str) -> list[str]:
    """Lines with their newline (\n) kept. Unlike splitlines, it does not split at form feeds or U+2028 (the same way entries splits)."""
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def start() -> None:
    """At startup. If a previously trusted content is remembered, compare against it. If this is the first time, trust the current file."""
    global _known
    look = _look()
    try:
        saved = _known_path().read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        saved = None
    if saved is not None and (saved in ("", UNREADABLE) or re.fullmatch(r"[0-9a-f]{64}", saved)) and saved != look.sha:
        _known = saved  # It changed outside while stopped, or during an earlier run. Not trusted until a person checks
    elif look.sha != UNREADABLE:
        _trust(look.sha)
    else:
        _known = ""


def changed() -> bool:
    """Whether it changed outside Rudinex, or cannot be read (if nothing is trusted yet, True only when it cannot be read)."""
    return _outside(_look())


def accept(sha256: str) -> None:
    """Trust the content a person checked on the screen. Stale if it changed after it was shown."""
    global _broken
    with _lock:
        look = _look()
        if look.sha == UNREADABLE:
            raise JournalError(t(*UNREADABLE_TEXT))
        if sha256 != look.sha:
            raise Stale(t("メモリが、画面に出したあとで変わりました。読み直してから確かめてください。",
                          "The memory changed after it was shown. Reload it, then check it."))
        _trust(sha256)
        _broken = ""


UNREADABLE_TEXT = (f"メモリ（{PLACE}）が読めません（読む権限がない、フォルダになっている、リンクになっている、など）。"
                   "Finder やエクスプローラーで直してください。",
                   f"Cannot read the memory ({PLACE}) (no permission, it is a folder, it is a link, etc.). "
                   "Fix it in Finder or File Explorer.")


def _cut(text: str, limit: int) -> str:
    rest = text
    for head in (HEADER, HEADER_EN, *OLD_HEADERS):
        rest = rest.replace(head, "", 1)
    if not rest.strip():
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
    """The text to put into the system prompt, and whether it changed outside Rudinex (if it changed, the text is ""). Decided from a single read."""
    look = _look()
    if _outside(look):
        return "", True
    return _cut(look.text, limit), False


def prompt_text(limit: int) -> str:
    """The text to put into the system prompt. "" if there are no items or notes. If it goes over limit, cut at the last whole line that fits instead of mid-line."""
    return for_prompt(limit)[0]


def _refusal(text: str) -> str | None:
    """The reason if the text cannot be written to the memory. Used both when the AI writes and when a person saves."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return t("UTF-8 で書けない文字が入っています。", "It contains characters that cannot be written as UTF-8.")
    if safety.redact(text)[0] != text:
        return t("キーやトークンのような文字が入っています。秘密はメモリに書けません。",
                 "It contains something that looks like a key or token. Secrets cannot go in the memory.")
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
        return t(f"{action} には old（メモリにある今の項目と同じ文）を付けてください。",
                 f"{action} needs old (the same text as the current item in the memory).")
    if action == "remove":
        return None
    if not text.strip():
        return t("text（メモリに書く1項目）が空です。", "text (the item to write in the memory) is empty.")
    if re.search(r"[\r\n\x0b\x0c\x1c-\x1e\x85  ]", text):
        return t("1項目は1行で書いてください（改行は入れられません）。", "Write each item on one line (no line breaks).")
    if len(text.strip()) > ITEM_CHARS:
        return t(f"1項目は {ITEM_CHARS} 文字までです（今は {len(text.strip())} 文字）。短くまとめてください。",
                 f"An item can be up to {ITEM_CHARS} characters (now {len(text.strip())}). Make it shorter.")
    return _refusal(text)


def _same(text: str) -> str:
    """The form used to compare for overlap: drops whitespace and end punctuation (so a line with and without its final period count as the same)."""
    return re.sub(r"\s+", "", text).rstrip(SENTENCE_ENDS)


class _Refused(Exception):
    """_after decided it cannot write. The text is an "Error: ..." message returned to the AI."""


def _after(before: str, action: str, text: str, old: str) -> str:
    """The memory after writing. _Refused if it cannot be written."""
    lines = _lines(before)
    found = [i for i, line in enumerate(lines) if line.startswith("- ") and line[2:].strip() == old.strip()]
    if action == "add":
        if _same(text) in {_same(e) for e in entries(before)}:
            raise _Refused(t("エラー: 同じ項目がもうあります。言い方を変えたいときは change で直してください。",
                             "Error: the same item already exists. To change the wording, use change."))
        head = before if before else t(HEADER, HEADER_EN) + "\n"
        return head + ("" if head.endswith("\n") else "\n") + f"- {text}\n"
    if not found:
        raise _Refused(t(f"エラー: 「{old.strip()[:60]}」という項目がメモリにありません。メモリの項目と同じ文を old に書いてください。",
                         f"Error: there is no item \"{old.strip()[:60]}\" in the memory. Write the same text as the memory item in old."))
    if len(found) > 1:
        raise _Refused(t(f"エラー: 「{old.strip()[:60]}」という項目が {len(found)} つあります。1つずつ直せないので、人に画面で直すよう頼んでください。",
                         f"Error: there are {len(found)} items \"{old.strip()[:60]}\". They cannot be edited one by one, so ask the person to fix them on the screen."))
    line = lines[found[0]]
    end = line[len(line.rstrip("\r\n")):]
    lines[found[0]] = f"- {text}{end}" if action == "change" else ""
    return "".join(lines)


def edit(action: str, text: str, old: str, *, limit: int, ask: Callable[[dict], bool]) -> str:
    """The core of the AI's memory tool. Returns the result text (both success and "Error: ..."). ask asks the person for approval and returns True if allowed."""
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
        return t(f"エラー: メモリが UTF-8 で読めなかったので、{_broken} に名前を変えて残しました。もう一度書いてください。",
                 f"Error: the memory could not be read as UTF-8, so it was kept under the name {_broken}. Write it again.")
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
    """A person saves on the screen. sha256 is the one from when the screen read it. Accepts a length over the limits and lines over 200 characters."""
    global _broken
    problem = _refusal(text)
    with _lock:
        look = _look()
        if look.sha == UNREADABLE:
            raise JournalError(t(*UNREADABLE_TEXT))
        if sha256 != look.sha:
            raise Stale(t("メモリが、画面で開いたあとで変わりました。読み直してから直してください。",
                          "The memory changed after you opened it. Reload it, then edit it."))
        if problem:
            raise JournalError(problem)
        store.write_text(PATH, text)
        _trust(digest(text))
        _broken = ""


def view(limit: int) -> dict:
    """The form shown on the screen. text has keys redacted and invisible characters turned into marks. sha256 is of the exact bytes from the same single read."""
    look = _look()
    text = look.text
    return {"text": safety.redact(safety.reveal(text)[0])[0], "entries": len(entries(text)), "chars": len(text),
            "limit": limit, "place": PLACE, "sha256": look.sha, "changed": _outside(look),
            "unreadable": look.sha == UNREADABLE, "broken": _broken}
