"""手元のプロジェクト：workspace の外のフォルダを、作業フォルダに選べるようにする。

  1. check  … 選んでよいフォルダかを調べる（ホーム全体や、秘密の置き場所、Rudinex 自身は選ばせない）
  2. 覚える … 選んだフォルダ、AGENTS.md を AI に従わせるか、最後に使ったフォルダ（~/.config/rudinex/folders.json）
  3. rules  … そのフォルダの AGENTS.md を、人に見せ、AI に送る形で読む
  4. pick   … OS の、フォルダを選ぶ窓を開く

借りたプロジェクトの AGENTS.md は、AI への指示になります。だから、人が中身を見て「従わせる」と決めたものだけを台本に入れ、
中身が変わったら（SHA-256 が変わったら）、もう一度決めてもらいます。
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
RULES_MAX = 100_000  # AGENTS.md の大きさの上限（バイト）。毎回 AI に送るので、大きすぎるものは入れない
PICK_SECONDS = 300

PACKAGE = Path(__file__).resolve().parent
# Rudinex のコードと守り、.env。AI が書き換えられないように、そのもの、その中、それを含むフォルダを選ばせない
PROTECTED = [PACKAGE, PACKAGE.parent] if (PACKAGE.parent / "pyproject.toml").is_file() else [PACKAGE]

# ホームの直下の、いろいろなものが入っているフォルダ。そのものは選ばせない（中のフォルダは選べる）
BIG_FOLDERS = {"desktop", "documents", "downloads", "pictures", "movies", "videos", "music", "public", "templates", "library", "dropbox", "onedrive",
               "icloud drive", "google drive", "appdata",
               "デスクトップ", "ドキュメント", "書類", "ダウンロード", "ピクチャ", "画像", "ムービー", "ビデオ", "動画", "ミュージック", "音楽", "公開", "テンプレート"}
BUNDLES = (".app", ".bundle", ".framework", ".pkg", ".workflow", ".photoslibrary", ".xcodeproj")  # フォルダに見えて、開くと動くもの


class FolderError(Exception):
    """選べないフォルダ。文は、画面に出す理由。"""


class PickUnavailable(Exception):
    """OS の窓を出せない（tkinter がない、画面がない）。macOS は osascript を使うので、tkinter がなくてもよい。"""


# ── 選んでよいフォルダか ────────────────────────────────

def real(path: Path) -> Path:
    """リンクをたどり、ディスク上の表記にそろえた場所。

    macOS の resolve() は大文字と小文字、濁点の形を直さないので、上のフォルダの一覧と見比べて直す
    （~/library と ~/Library を、ちがうフォルダだと思わないように）。
    """
    path = path.resolve()
    out = Path(path.anchor)
    for name in path.parts[1:]:
        try:
            names = os.listdir(out)
        except OSError:  # 一覧を見られないフォルダは、そのまま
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
    """path が other と同じか、その中か。文字ではなく、同じ場所かで比べる。"""
    return any(_same(p, other) for p in (path, *path.parents))


def _readable(name: str) -> bool:
    """名前に、制御文字や見えない文字がないか。名前は AI への台本に入るので、指示のような文も断る。"""
    return not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in name) and not inspect(name)[1]


def _place(path: Path) -> list[str] | None:
    """path が、ホームの中か外付けのディスクの中にあるときの、そこからの名前の並び。どちらでもなければ None。"""
    home = real(HOME)
    if path != home and path.is_relative_to(home):
        return list(path.relative_to(home).parts)
    skip = {"Volumes": 3, "mnt": 3, "media": 4}  # /Volumes/<名前>/…、/mnt/<名前>/…、/media/<名前>/<名前>/…
    parts = path.parts
    if os.name == "nt":
        system = os.environ.get("SystemDrive", "C:").casefold()
        return list(parts[1:]) if len(parts) > 1 and path.drive.casefold() != system and len(path.drive) == 2 else None
    if len(parts) > 2 and parts[1] in skip and len(parts) > skip[parts[1]]:
        return list(parts[skip[parts[1]]:])
    return None


def check(path: str, *, root: Path) -> Path:
    """作業フォルダに選んでよければ、本当の場所を返す。だめなら FolderError（文は画面に出す）。root は workspace。"""
    def full(text: str) -> str:
        return str(HOME) + text[1:] if text == "~" or text.startswith(("~/", "~\\")) else text

    # 前後の空白は、貼りまちがいなら取る。書いてあるとおりのフォルダがあれば、名前の一部なので取らない（隣のフォルダを選ばないように）。
    # Windows は、名前の終わりの空白を無視するので、いつも取る
    texts = [full(t) for t in ((path, path.strip("\r\n"), path.strip()) if os.name != "nt" else (path.strip(" \t\r\n"),))]
    text = next((t for t in texts if Path(t).is_absolute() and os.path.isdir(t)), texts[-1])
    if not text or "\0" in text or not Path(text).is_absolute():
        raise FolderError(t("フォルダの場所を、/ や C:\\ から始まる形（絶対パス）で書いてください。",
                            "Write the folder's place starting with / or C:\\ (an absolute path)."))
    try:
        folder = real(Path(text))
        ok = os.path.isdir(folder)
    except (OSError, RuntimeError, ValueError):  # 読めない、リンクが輪になっている、名前が長すぎる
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
    """選んだときと同じ場所のままか。選んだあとで、フォルダがリンクに変わることがある（借りたリポジトリの git pull など）。"""
    try:
        return check(str(path), root=root) == path
    except FolderError:
        return False


def _check_home(parts: list[str]) -> None:
    names = [_fold(p) for p in parts]
    if names[0] == "appdata":
        raise FolderError(t("AppData の中は選べません（アプリの設定の置き場所のため）。",
                            "You cannot choose anything inside AppData (apps keep their settings there)."))
    if names[0] == "library":  # macOS。Dropbox や iCloud に置いたプロジェクトは、この中にある
        if len(names) < 4 or names[1] not in ("cloudstorage", "mobile documents"):
            raise FolderError(t("ライブラリ（Library）の中で選べるのは、CloudStorage と Mobile Documents のサービスの中のフォルダだけです。",
                                "Inside Library, you can only choose folders inside the services in CloudStorage and Mobile Documents."))
        names, parts = names[3:], parts[3:]
    elif _fold(parts[0]).startswith(("onedrive", "dropbox", "google drive", "icloud drive")) and len(names) > 1:
        names, parts = names[1:], parts[1:]  # 同期フォルダの中の Desktop など（Windows では、デスクトップが OneDrive の中にある）
    names = [_fold(n) for n in names]
    if len(names) == 1 and (names[0] in {_fold(b) for b in BIG_FOLDERS} or names[0].startswith(("onedrive -", "dropbox ("))):
        raise FolderError(t(f"{parts[0]} の全体は選べません。その中の、プロジェクトのフォルダを選んでください。",
                            f"You cannot choose all of {parts[0]}. Choose a project folder inside it."))


def has_git(path: Path) -> bool:
    """git で管理しているか。上へ .git を探すだけ（git を動かすと、借りたフォルダの設定にあるコマンドが動くため）。"""
    return any(os.path.exists(p / ".git") for p in (path, *path.parents))  # os.path は、読めない場所でも例外を出さない


def labels(paths: list[str]) -> dict[str, str]:
    """画面に出す名前。同じ名前があれば、1つ上のフォルダの名前も付ける。"""
    names = [Path(p).name for p in paths]
    return {p: n if names.count(n) == 1 else f"{Path(p).parent.name}/{n}" for p, n in zip(paths, names)}


# ── 覚えておくもの ──────────────────────────────────────

def _load(strict: bool = False) -> dict:
    """覚えているもの。ない、読めないときは空（strict なら、読めないときは OSError）。壊れたファイルは folders.broken.json に名前を変えて残す。"""
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
    except OSError as e:
        if strict and not isinstance(e, FileNotFoundError):  # 読めないまま書くと、前のものが全部消える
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
    """覚えているものを読み、書き換えて、書く。その間に、ほかのスレッドが書いたものを消さないように、1つずつ。"""
    with _lock:
        data = _load(strict=True)
        yield data
        _save(data)


def projects() -> list[dict]:
    """選んだことのある手元のプロジェクト（新しく使った順）。"""
    return _load()["projects"]


def remember(path: Path) -> None:
    with _changing() as data:
        old = [p for p in data["projects"] if p["path"] == str(path)]
        data["projects"] = (old or [{"path": str(path), "agents_md": None}]) + [p for p in data["projects"] if p["path"] != str(path)]


def forget(path: str) -> None:
    with _changing() as data:
        data["projects"] = [p for p in data["projects"] if p["path"] != path]


def decide(path: Path, sha256: str, use: bool) -> None:
    """この中身の AGENTS.md に、AI を従わせるか。"""
    with _changing() as data:
        for p in data["projects"]:
            if p["path"] == str(path):
                p["agents_md"] = {"sha256": sha256, "use": use}


def last(root: Path) -> str:
    """その workspace で、最後に使った作業フォルダ。"""
    return _load()["last"].get(str(root.resolve()), "")


def set_last(root: Path, path: Path) -> None:
    with _changing() as data:
        data["last"][str(root.resolve())] = str(path)


# ── AGENTS.md ────────────────────────────────────────────

def rules(path: Path) -> dict | None:
    """作業フォルダの直下の AGENTS.md。なければ None。

    text は、人に見せ、AI に送るもの（キーを伏せ、見えない文字を印に変えてある）。decided は、人が決めたこと
    （True は従わせる、False は従わせない、None はまだ決めていないか、決めたあとで中身が変わった）。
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
        if not stat.S_ISREG(target.stat().st_mode):  # フォルダや、読むと止まる特別なファイル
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


# ── OS の窓 ──────────────────────────────────────────────

PICK_TITLE = ("Rudinex：手元のプロジェクトを選ぶ", "Rudinex: Choose a local project")

# 別のプロセスで動かす（tkinter は、そのプロセスの最初のスレッドでしか動かないため）。選んだ場所を1行で書く。{title} は窓のタイトル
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


# macOS では tkinter を使わない。ふつうのアプリの窓は、ブラウザを全画面にしていると別のスペースに出て、見えない。
# 親の窓（隠してある）に付くシートになるので、下が画面の外にはみ出す。osascript の窓は、全画面の上でも、中央に出る
_PICK_MAC = """
try
    return POSIX path of (choose folder with prompt "{title}")
on error number -128
    return ""
end try
"""


def pick() -> Path | None:
    """OS の、フォルダを選ぶ窓を開く。選ぶまで待つ。やめたときと、時間切れのときは None。"""
    quoted = json.dumps(t(*PICK_TITLE), ensure_ascii=False)  # Python と AppleScript の、引用符で囲んだ文字（" と \ を崩さない）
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
    text = done.stdout.removesuffix("\n")  # 名前の終わりの改行は取らない（隣のフォルダにならないように。check が断る）
    return Path(text) if text else None
