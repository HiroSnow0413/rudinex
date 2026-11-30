"""会話を残す：1つの指示が終わるたびに会話をファイルに書き、起動したときに読み込む。

置き場所は ~/.config/rudinex/conversations/（ChatGPT のログインと同じ、AI の道具の手が届かないところ）。
workspace の中に置くと、AI が会話を書き換えて、次の起動で「人の指示」を足せてしまうため。
作業フォルダごとに1つのファイル（<フォルダの名前>-<場所から作った12文字>.json）。フォルダを変えると、そのフォルダの会話に切り替わる。

ファイルの中身（開けば読める JSON）：
  history  AI に送る会話。その会社の返事そのもの（raw）は入れない
           （起動し直したあとは、文章と道具の呼び出しから作り直して送る。モデルを途中で替えたときと同じ）
  earlier  縮める前のやりとり。チャットに出すためだけのもので、AI には送らない
  context  最後に AI に送った中身の内訳（起動し直したときに、資料の束の厚さを戻すため）
"""

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

DIR = Path.home() / ".config" / "rudinex" / "conversations"
VERSION = 1


def path_for(root: Path, folder: Path | None = None) -> Path:
    """その作業フォルダの会話のファイル。名前が同じでも、場所が違えば別のファイル。

    手元のプロジェクト（workspace の外）は、workspace の場所も混ぜる
    （別の場所の Rudinex で同じプロジェクトを開いても、同じファイルを上書きし合わないように）。
    """
    folder, base = folder or root, root.resolve()
    if folder == root or root in folder.parents:
        key = str(base / folder.relative_to(root))
    else:  # 手元のプロジェクト。resolve() しない（選んだあとでリンクに変わっても、ほかのフォルダの会話を指さないように）
        key = f"{base}\0{folder}"
    digest = hashlib.sha256(key.encode()).hexdigest()[:12]
    name = re.sub(r"[^\w\- ]", "_", folder.name)[:50]  # 名前は、人が見て分かるようにするためだけ
    return DIR / f"{name}-{digest}.json"


def trim(item: dict) -> dict:
    """チャットに出すだけの形にする（道具の結果の中身や、返事そのものは落とす）。"""
    if item["role"] == "user":
        return {k: v for k, v in item.items() if k in ("role", "text", "summary", "before", "after")}
    if item["role"] == "assistant":
        return {"role": "assistant", "text": item["text"]}
    return {"role": "tool", "name": item["name"]}


def save(root: Path, *, folder: Path, earlier: list[dict], history: list[dict], context: dict | None) -> None:
    """本人だけが読める形で書く。一時ファイルに書いてから置き換える（書いている途中で落ちても、壊れたファイルを残さない）。"""
    path = path_for(root, folder)
    data = {
        "version": VERSION,
        "root": str(folder),
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "earlier": earlier,
        "history": [{k: v for k, v in h.items() if k != "raw"} for h in history],
        "context": context,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)
    os.replace(tmp, path)
    path.chmod(0o600)


def _valid_item(h) -> bool:
    if not isinstance(h, dict):
        return False
    if h.get("role") == "user":
        return isinstance(h.get("text"), str)
    if h.get("role") == "assistant":
        calls = h.get("tool_calls")
        return isinstance(h.get("text"), str) and isinstance(calls, list) and all(
            isinstance(c, dict) and isinstance(c.get("name"), str) and isinstance(c.get("args"), dict) for c in calls)
    if h.get("role") == "tool":
        return isinstance(h.get("name"), str) and isinstance(h.get("result"), str)
    return False


def _valid_shown(h) -> bool:
    """チャットに出すだけの項目（earlier）。画面が描けない形を入れない。"""
    if not isinstance(h, dict):
        return False
    if h.get("role") in ("user", "assistant"):
        return isinstance(h.get("text"), str)
    return h.get("role") == "tool" and isinstance(h.get("name"), str)


def _valid_context(c) -> bool:
    """最後に送った中身の内訳。数え方（しきい、推定）が読む形か。"""
    def rows(key, value_key, value_type):
        return isinstance(c.get(key), list) and all(
            isinstance(r, dict) and isinstance(r.get("kind"), str) and isinstance(r.get("label"), str)
            and type(r.get(value_key)) is value_type for r in c[key])

    return isinstance(c, dict) and type(c.get("total")) is int and rows("sections", "tokens", int) and rows("messages", "text", str)


def _valid(data) -> bool:
    """人が手で書き換えて形が崩れていないか。崩れた会話を AI に送らないため。"""
    return (
        isinstance(data, dict)
        and data.get("version") == VERSION
        and isinstance(data.get("folder", ""), str)
        and isinstance(data.get("history"), list) and all(_valid_item(h) for h in data["history"])
        and isinstance(data.get("earlier", []), list) and all(_valid_shown(h) for h in data.get("earlier", []))
    )


def migrate(root: Path, folders: list[str]) -> Path | None:
    """前の形（workspace に1つのファイルで、folder に作業フォルダの名前）を、そのフォルダのファイルに移す。移したら、そのフォルダ。

    移り先にもう会話があれば、古いほうを <名前>.old.json に変えて残す。そのフォルダがもうなければ、移さない。
    """
    path = path_for(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # ない、壊れている（壊れたものは、load が知らせる）
        return None
    name = data.get("folder") if _valid(data) else ""
    if not name or name not in folders:
        return None
    target = path_for(root, root / name)
    os.replace(path, path.with_name(path.stem + ".old.json") if target.exists() else target)
    return root / name


def load(root: Path, folder: Path | None = None) -> dict:
    """その作業フォルダの、保存した会話。ない、壊れているときは空。folder は、前の形のファイルにある作業フォルダの名前。

    壊れたファイルは <名前>.broken.json に名前を変えて残し（次の保存で上書きしないため）、broken にそのパスを入れる。
    """
    empty = {"folder": "", "earlier": [], "history": [], "context": None, "saved_at": None, "broken": None}
    path = path_for(root, folder)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty
    except (OSError, ValueError, RecursionError):  # 読めない、JSON でない、UTF-8 でない、入れ子が深すぎる
        data = None
    if not _valid(data):
        broken = path.with_name(path.stem + ".broken.json")
        try:
            os.replace(path, broken)
        except OSError:  # 名前を変えられない（フォルダに書けない）ときは、次の保存もできないので、上書きの心配はない
            broken = path
        return {**empty, "broken": str(broken)}
    return {
        "folder": data.get("folder", ""),
        "earlier": data.get("earlier", []),
        "history": data["history"],
        # 内訳の形が違うときは、内訳だけ捨てる（会話は残す。束の厚さは次の指示で戻る）
        "context": data.get("context") if _valid_context(data.get("context")) else None,
        "saved_at": data.get("saved_at"),
        "broken": None,
    }
