"""Local projects: let a folder outside the workspace be chosen as the work folder.

  1. check     ... check whether the folder may be chosen (the whole home folder, places that hold secrets, and Rudinex itself are not allowed)
  2. remember  ... the chosen folders, whether to make the AI follow AGENTS.md, and the last folder used (~/.config/rudinex/folders.json)
  3. rules     ... read that folder's AGENTS.md in the form shown to the person and sent to the AI
  4. pick      ... open the OS's folder-choosing window

AGENTS.md of a borrowed project becomes instructions to the AI. So only the one a person has looked at and decided to "make it followed" goes into the system prompt,
and when the content changes (when the SHA-256 changes), the person is asked to decide again.
"""

import contextlib
import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import unicodedata
from pathlib import Path

from rudinex import chatgpt, conversation, store
from rudinex.lang import t
from rudinex.safety import SECRET_ENV, SandboxError, inspect, redact, resolve_in_workspace, reveal, secret_file

HOME = Path.home()
DEFAULT_STORE = HOME / ".config" / "rudinex" / "folders.json"
STORE = DEFAULT_STORE
VERSION = 1
_lock = threading.Lock()
RULES_MAX = 100_000  # limit on the size of AGENTS.md (bytes). It is sent to the AI every time, so too large ones are not included
PICK_SECONDS = 300

PACKAGE = Path(__file__).resolve().parent
# Rudinex's code and guards, and .env. So the AI cannot rewrite them, do not allow choosing them, anything inside them, or a folder that contains them
PROTECTED = [PACKAGE, PACKAGE.parent] if (PACKAGE.parent / "pyproject.toml").is_file() else [PACKAGE]

# folders directly under home that hold all sorts of things. Do not allow choosing them as such (folders inside them can be chosen)
BIG_FOLDERS = {"desktop", "documents", "downloads", "pictures", "movies", "videos", "music", "public", "templates", "library", "dropbox", "onedrive",
               "icloud drive", "google drive", "appdata",
               "デスクトップ", "ドキュメント", "書類", "ダウンロード", "ピクチャ", "画像", "ムービー", "ビデオ", "動画", "ミュージック", "音楽", "公開", "テンプレート"}
BUNDLES = (".app", ".bundle", ".framework", ".pkg", ".workflow", ".photoslibrary", ".xcodeproj")  # things that look like folders but run when opened


class FolderError(Exception):
    """A folder that cannot be chosen. The message is the reason shown on screen."""


class PickUnavailable(Exception):
    """The OS window cannot be shown (no tkinter, no display). macOS uses osascript, so it is fine without tkinter."""


# ── Whether the folder may be chosen ────────────────────────────────

def real(path: Path) -> Path:
    """The location after following links and matching the spelling on disk.

    macOS's resolve() does not fix upper/lower case or the form of voiced-sound marks, so we fix them by comparing with the listing of the parent folder
    (so that ~/library and ~/Library are not taken for different folders).
    """
    path = path.resolve()
    out = Path(path.anchor)
    for name in path.parts[1:]:
        try:
            names = os.listdir(out)
        except OSError:  # a folder whose listing cannot be read is left as is
            names = [name]
        if name not in names:
            same = [n for n in names if _fold(n) == _fold(name) and _same(out / n, out / name)]
            name = same[0] if same else name
        out /= name
    return out


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def inside(path: Path, other: Path) -> bool:
    """Whether path is the same as other or inside it. Compared by being the same place, not by characters."""
    return any(_same(p, other) for p in (path, *path.parents))


def _readable(name: str) -> bool:
    """Whether the name has no control characters or invisible characters. The name goes into the system prompt for the AI, so text that looks like an instruction is also refused."""
    return not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in name) and not inspect(name)[1]


def _place(path: Path) -> list[str] | None:
    """When path is inside home or inside an external disk, the sequence of names from there. None if it is neither."""
    home = real(HOME)
    if path != home and path.is_relative_to(home):
        return list(path.relative_to(home).parts)
    skip = {"Volumes": 3, "mnt": 3, "media": 4}  # /Volumes/<name>/..., /mnt/<name>/..., /media/<name>/<name>/...
    parts = path.parts
    if os.name == "nt":
        system = os.environ.get("SystemDrive", "C:").casefold()
        return list(parts[1:]) if len(parts) > 1 and path.drive.casefold() != system and len(path.drive) == 2 else None
    if len(parts) > 2 and parts[1] in skip and len(parts) > skip[parts[1]]:
        return list(parts[skip[parts[1]]:])
    return None


def check(path: str, *, root: Path) -> Path:
    """If it may be chosen as the work folder, return its real location. If not, FolderError (the message is shown on screen). root is the workspace."""
    def full(text: str) -> str:
        return str(HOME) + text[1:] if text == "~" or text.startswith(("~/", "~\\")) else text

    # Strip surrounding whitespace if it is a paste mistake. If a folder exists exactly as written, the whitespace is part of its name, so do not strip it (so a neighboring folder is not chosen).
    # Windows ignores whitespace at the end of a name, so always strip it
    texts = [full(t) for t in ((path, path.strip("\r\n"), path.strip()) if os.name != "nt" else (path.strip(" \t\r\n"),))]
    text = next((t for t in texts if Path(t).is_absolute() and os.path.isdir(t)), texts[-1])
    if not text or "\0" in text or not Path(text).is_absolute():
        raise FolderError(t("フォルダの場所を、/ や C:\\ から始まる形（絶対パス）で書いてください。",
                            "Write the folder's place starting with / or C:\\ (an absolute path)."))
    try:
        folder = real(Path(text))
        ok = os.path.isdir(folder)
    except (OSError, RuntimeError, ValueError):  # unreadable, links form a loop, or the name is too long
        ok = False
    if not ok:
        raise FolderError(t("そのフォルダは見つかりません。", "That folder cannot be found."))
    places = [STORE.parent, conversation.DIR, chatgpt.STORE.parent]
    if any(inside(folder, p) or inside(real(p), folder) for p in (*PROTECTED, root)):
        raise FolderError(t("Rudinex のフォルダと、それを含むフォルダは選べません（Rudinex の守りを、AI が書き換えられるため）。"
                            "workspace の中のフォルダは、作業フォルダの欄から選べます。",
                            "You cannot choose Rudinex's folder or a folder that contains it (the AI could rewrite Rudinex's guards). "
                            "Folders inside workspace can be chosen in the work folder field."))
    if any(inside(folder, p) or inside(real(p), folder) for p in places):
        raise FolderError(t("Rudinex のログイン情報や会話の置き場所と、それを含むフォルダは選べません。",
                            "You cannot choose the place where Rudinex keeps login data and conversations, or a folder that contains it."))
    parts = _place(folder)
    if parts is None:
        raise FolderError(t("選べるのは、ホームフォルダの中か、外付けのディスクの中のフォルダです（ホームフォルダそのものは選べません）。",
                            "You can choose a folder inside your home folder or on an external disk (not the home folder itself)."))
    if any(p.startswith(".") for p in parts):
        raise FolderError(t("「.」で始まるフォルダと、その中は選べません（鍵や設定の置き場所のため）。",
                            "You cannot choose a folder whose name starts with \".\" or anything inside it (they hold keys and settings)."))
    if any(secret_file(p) for p in parts):
        raise FolderError(t("鍵や .env のような名前のフォルダと、その中は選べません（AI に触らせないもののため）。",
                            "You cannot choose a folder named like a key or .env, or anything inside it (the AI must not touch them)."))
    if any(p.casefold().endswith(BUNDLES) for p in parts):
        raise FolderError(t("アプリなどのフォルダと、その中は選べません（開くと動いてしまうため）。",
                            "You cannot choose an app or similar folder, or anything inside it (opening it runs it)."))
    if not all(_readable(p) for p in folder.parts):
        raise FolderError(t("フォルダの名前に、見えない文字か、AI への指示のような文があるので選べません。",
                            "You cannot choose this folder because its name contains invisible characters or text that looks like an instruction to the AI."))
    if folder.is_relative_to(real(HOME)):
        _check_home(parts)
    return folder


def still(path: Path, *, root: Path) -> bool:
    """Whether it is still the same place as when chosen. After choosing, a folder can turn into a link (for example by git pull in a borrowed repository)."""
    try:
        return check(str(path), root=root) == path
    except FolderError:
        return False


def _check_home(parts: list[str]) -> None:
    names = [_fold(p) for p in parts]
    if names[0] == "appdata":
        raise FolderError(t("AppData の中は選べません（アプリの設定の置き場所のため）。",
                            "You cannot choose anything inside AppData (apps keep their settings there)."))
    if names[0] == "library":  # macOS. Projects kept in Dropbox or iCloud are inside this
        if len(names) < 4 or names[1] not in ("cloudstorage", "mobile documents"):
            raise FolderError(t("ライブラリ（Library）の中で選べるのは、CloudStorage と Mobile Documents のサービスの中のフォルダだけです。",
                                "Inside Library, you can only choose folders inside the services in CloudStorage and Mobile Documents."))
        names, parts = names[3:], parts[3:]
    elif _fold(parts[0]).startswith(("onedrive", "dropbox", "google drive", "icloud drive")) and len(names) > 1:
        names, parts = names[1:], parts[1:]  # Desktop and so on inside a sync folder (on Windows, the desktop is inside OneDrive)
    names = [_fold(n) for n in names]
    if len(names) == 1 and (names[0] in {_fold(b) for b in BIG_FOLDERS} or names[0].startswith(("onedrive -", "dropbox ("))):
        raise FolderError(t(f"{parts[0]} の全体は選べません。その中の、プロジェクトのフォルダを選んでください。",
                            f"You cannot choose all of {parts[0]}. Choose a project folder inside it."))


def has_git(path: Path) -> bool:
    """Whether it is managed by git. Only look upward for .git (running git would run commands in the borrowed folder's settings)."""
    return any(os.path.exists(p / ".git") for p in (path, *path.parents))  # os.path raises no exception even for places it cannot read


def labels(paths: list[str]) -> dict[str, str]:
    """The names shown on screen. If the same name appears more than once, add the name of the folder one level up."""
    names = [Path(p).name for p in paths]
    return {p: n if names.count(n) == 1 else f"{Path(p).parent.name}/{n}" for p, n in zip(paths, names)}


# ── What is remembered ──────────────────────────────────────

def _load(strict: bool = False) -> dict:
    """What is remembered. Empty if missing or unreadable (with strict, OSError when unreadable). A broken file is renamed to folders.broken.json and kept."""
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
    except OSError as e:
        if strict and not isinstance(e, FileNotFoundError):  # writing while it is unreadable would wipe out everything from before
            raise
        data = {"version": VERSION}
    except (ValueError, RecursionError):
        data = None
    if not (isinstance(data, dict) and data.get("version") == VERSION and isinstance(data.get("projects", []), list)
            and isinstance(data.get("last", {}), dict)):
        store.set_aside(STORE)
        data = {}
    items = [p for p in data.get("projects", []) if isinstance(p, dict) and isinstance(p.get("path"), str)]
    return {
        "version": VERSION,
        "projects": [{"path": p["path"], "agents_md": p.get("agents_md") if _valid_decision(p.get("agents_md")) else None} for p in items],
        "last": {k: v for k, v in data.get("last", {}).items() if isinstance(v, str)},
    }


def _valid_decision(d) -> bool:
    return isinstance(d, dict) and isinstance(d.get("sha256"), str) and isinstance(d.get("use"), bool)


def _save(data: dict) -> None:
    store.write(STORE, data, ensure_ascii=False, indent=1)


@contextlib.contextmanager
def _changing():
    """Read what is remembered, change it, and write it. One at a time, so that what other threads wrote in the meantime is not erased."""
    with _lock:
        data = _load(strict=True)
        yield data
        _save(data)


def projects() -> list[dict]:
    """Local projects that have been chosen before (most recently used first)."""
    return _load()["projects"]


def remember(path: Path) -> None:
    with _changing() as data:
        old = [p for p in data["projects"] if p["path"] == str(path)]
        data["projects"] = (old or [{"path": str(path), "agents_md": None}]) + [p for p in data["projects"] if p["path"] != str(path)]


def forget(path: str) -> None:
    with _changing() as data:
        data["projects"] = [p for p in data["projects"] if p["path"] != path]


def decide(path: Path, sha256: str, use: bool) -> None:
    """Whether to make the AI follow an AGENTS.md with this content."""
    with _changing() as data:
        for p in data["projects"]:
            if p["path"] == str(path):
                p["agents_md"] = {"sha256": sha256, "use": use}


def last(root: Path) -> str:
    """The work folder last used in that workspace."""
    return _load()["last"].get(str(root.resolve()), "")


def set_last(root: Path, path: Path) -> None:
    with _changing() as data:
        data["last"][str(root.resolve())] = str(path)


# ── AGENTS.md ────────────────────────────────────────────

def rules(path: Path) -> dict | None:
    """The AGENTS.md directly under the work folder. None if there is none.

    text is what is shown to the person and sent to the AI (keys redacted, invisible characters turned into marks). decided is what the person decided
    (True means follow it, False means do not follow it, None means not decided yet, or the content changed after it was decided).
    """
    file = path / "AGENTS.md"
    if not os.path.lexists(file):
        return None
    bad = {"text": "", "sha256": "", "findings": [], "decided": None}
    try:
        target = resolve_in_workspace(path, "AGENTS.md")
        if secret_file(target.relative_to(path.resolve()).as_posix()):
            return {**bad, "error": t("AGENTS.md が、秘密の入ったファイルへのリンクなので、読みません。",
                                      "AGENTS.md is a link to a file that holds secrets, so it is not read.")}
        if not stat.S_ISREG(target.stat().st_mode):  # a folder, or a special file that blocks when read
            return {**bad, "error": t("AGENTS.md がファイルではないので、読みません。", "AGENTS.md is not a file, so it is not read.")}
        with open(target, "rb") as f:
            data = f.read(RULES_MAX + 1)
        if len(data) > RULES_MAX:
            return {**bad, "error": t(f"AGENTS.md が大きすぎる（{RULES_MAX:,} バイトまで）ので、読みません。",
                                      f"AGENTS.md is too large (up to {RULES_MAX:,} bytes), so it is not read.")}
        text = data.decode("utf-8-sig")
    except SandboxError:
        return {**bad, "error": t("AGENTS.md が、このフォルダの外へのリンクなので、読みません。",
                                  "AGENTS.md is a link to somewhere outside this folder, so it is not read.")}
    except UnicodeDecodeError:
        return {**bad, "error": t("AGENTS.md を文字として読めません（UTF-8 ではありません）。", "AGENTS.md cannot be read as text (it is not UTF-8).")}
    except (OSError, RuntimeError):
        return {**bad, "error": t("AGENTS.md を読めません。", "AGENTS.md cannot be read.")}
    sha256 = hashlib.sha256(data).hexdigest()
    decision = next((p["agents_md"] for p in projects() if p["path"] == str(path)), None)
    decided = decision["use"] if decision and decision["sha256"] == sha256 else None
    return {"text": redact(reveal(text)[0])[0], "sha256": sha256, "findings": inspect(text)[1], "decided": decided, "error": ""}


# ── The OS window ──────────────────────────────────────────────

PICK_TITLE = ("Rudinex：手元のプロジェクトを選ぶ", "Rudinex: Choose a local project")

# run in a separate process (tkinter only works in the first thread of its process). Write the chosen place on one line. {title} is the window's title
_PICK = """
import sys, tkinter
from tkinter import filedialog
root = tkinter.Tk()
root.withdraw()
root.attributes("-topmost", True)
root.lift()
root.focus_force()
sys.stdout.reconfigure(encoding="utf-8")
print(filedialog.askdirectory(parent=root, title={title}, mustexist=True) or "")
"""


# On macOS, do not use tkinter. An ordinary app window appears in a different Space when the browser is full screen, where it cannot be seen.
# It becomes a sheet attached to the parent window (which is hidden), so its bottom spills off the screen. An osascript window appears in the center, even over a full-screen window
_PICK_MAC = """
try
    return POSIX path of (choose folder with prompt "{title}")
on error number -128
    return ""
end try
"""


def pick() -> Path | None:
    """Open the OS's folder-choosing window. Wait until a folder is chosen. None if cancelled or timed out."""
    quoted = json.dumps(t(*PICK_TITLE), ensure_ascii=False)  # a quoted string for both Python and AppleScript (so " and \ are not broken)
    command = (["/usr/bin/osascript", "-e", _PICK_MAC.format(title=quoted[1:-1])] if sys.platform == "darwin"
               else [sys.executable, "-I", "-c", _PICK.format(title=quoted)])
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=PICK_SECONDS, env=env)
    except subprocess.TimeoutExpired:
        return None
    except OSError as e:
        raise PickUnavailable from e
    if done.returncode:
        raise PickUnavailable
    text = done.stdout.removesuffix("\n")  # do not strip a newline at the end of the name (so it does not become a neighboring folder. check refuses it)
    return Path(text) if text else None
