"""Keep the conversation: after each instruction finishes, write the conversation to a file, and load it at startup.

It lives in ~/.config/rudinex/conversations/ (like the ChatGPT login, out of reach of the AI's tools).
If it were inside the workspace, the AI could rewrite the conversation and add "human instructions" at the next startup.
One file per work folder (<folder name>-<12 characters made from the location>.json). When you change folders, it switches to that folder's conversation.

What is in the file (JSON you can read by opening it):
  history  The conversation sent to the AI. The vendor's reply itself (raw) is not stored
           (after a restart, it is rebuilt from the text and the tool calls and sent. Same as when the model is changed midway)
  earlier  The exchange from before it was shortened. Only for showing in the chat; it is not sent to the AI
  context  The breakdown of what was last sent to the AI (to restore the thickness of the context after a restart)
"""

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from rudinex import store

DIR = Path.home() / ".config" / "rudinex" / "conversations"
VERSION = 1


def path_for(root: Path, folder: Path | None = None) -> Path:
    """The conversation file for that work folder. Even with the same name, a different location gives a different file.

    For a local project (outside the workspace), the workspace's location is mixed in too
    (so that Rudinex in another place opening the same project does not overwrite the same file).
    """
    folder, base = folder or root, root.resolve()
    if folder == root or root in folder.parents:
        key = str(base / folder.relative_to(root))
    else:  # a local project. Do not resolve() (so that even if it turns into a link after it was chosen, it does not point at another folder's conversation)
        key = f"{base}\0{folder}"
    digest = hashlib.sha256(key.encode()).hexdigest()[:12]
    name = re.sub(r"[^\w\- ]", "_", folder.name)[:50]  # the name is only so a person can tell them apart
    return DIR / f"{name}-{digest}.json"


def trim(item: dict) -> dict:
    """Reduce it to a form only for showing in the chat (drop the contents of tool results and the reply itself)."""
    if item["role"] == "user":
        return {k: v for k, v in item.items() if k in ("role", "text", "summary", "evaluator", "before", "after")}
    if item["role"] == "assistant":
        return {"role": "assistant", "text": item["text"]}
    return {"role": "tool", "name": item["name"]}


def save(root: Path, *, folder: Path, earlier: list[dict], history: list[dict], context: dict | None) -> None:
    """Write it in a form only the user can read (store.py)."""
    path = path_for(root, folder)
    data = {
        "version": VERSION,
        "root": str(folder),
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "earlier": earlier,
        "history": [{k: v for k, v in h.items() if k != "raw"} for h in history],
        "context": context,
    }
    store.write(path, data, ensure_ascii=False, indent=1, default=str)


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
    """An item only for showing in the chat (earlier). Do not let in a form the screen cannot draw."""
    if not isinstance(h, dict):
        return False
    if h.get("role") in ("user", "assistant"):
        return isinstance(h.get("text"), str)
    return h.get("role") == "tool" and isinstance(h.get("name"), str)


def _valid_context(c) -> bool:
    """The breakdown of what was last sent. Whether it is in the form the counting (threshold, estimate) reads."""
    def rows(key, value_key, value_type):
        return isinstance(c.get(key), list) and all(
            isinstance(r, dict) and isinstance(r.get("kind"), str) and isinstance(r.get("label"), str)
            and type(r.get(value_key)) is value_type for r in c[key])

    return isinstance(c, dict) and type(c.get("total")) is int and rows("sections", "tokens", int) and rows("messages", "text", str)


def _valid(data) -> bool:
    """Whether a person editing by hand has broken the form. So that a broken conversation is not sent to the AI."""
    return (
        isinstance(data, dict)
        and data.get("version") == VERSION
        and isinstance(data.get("folder", ""), str)
        and isinstance(data.get("history"), list) and all(_valid_item(h) for h in data["history"])
        and isinstance(data.get("earlier", []), list) and all(_valid_shown(h) for h in data.get("earlier", []))
    )


def migrate(root: Path, folders: list[str]) -> Path | None:
    """Move the old form (one file in the workspace, with the work folder's name in folder) to that folder's file. If moved, return that folder.

    If a conversation already exists at the destination, rename the old one to <name>.old.json and keep it. If that folder no longer exists, do not move it.
    """
    path = path_for(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # missing, or broken (load reports broken ones)
        return None
    name = data.get("folder") if _valid(data) else ""
    if not name or name not in folders:
        return None
    target = path_for(root, root / name)
    if target.exists():
        store.set_aside(path, "old")
    else:
        os.replace(path, target)
    return root / name


def load(root: Path, folder: Path | None = None) -> dict:
    """The saved conversation for that work folder. Empty if missing or broken. folder is the work folder's name found in an old-form file.

    A broken file is renamed to <name>.broken.json and kept (so the next save does not overwrite it), and its path is put in broken.
    """
    empty = {"folder": "", "earlier": [], "history": [], "context": None, "saved_at": None, "broken": None}
    path = path_for(root, folder)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty
    except (OSError, ValueError, RecursionError):  # unreadable, not JSON, not UTF-8, or nested too deep
        data = None
    if not _valid(data):
        return {**empty, "broken": str(store.set_aside(path))}
    return {
        "folder": data.get("folder", ""),
        "earlier": data.get("earlier", []),
        "history": data["history"],
        # if the breakdown has the wrong form, drop only the breakdown (keep the conversation; the context's thickness comes back at the next instruction)
        "context": data.get("context") if _valid_context(data.get("context")) else None,
        "saved_at": data.get("saved_at"),
        "broken": None,
    }
