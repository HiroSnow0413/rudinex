"""TODO.md: the plan kept in a file, shown on the room's board (docs/design-todo.md).

The chat scrolls away as work goes on, so the plan lives in a file instead. The AI writes it with its usual file tools
(the base rules and the plan skill tell it to), and the screen only reads it. Nothing here sends it to the AI.
"""

import re
from pathlib import Path

from .safety import SandboxError, redact, resolve_in_workspace

NAME = "TODO.md"  # only the one directly in the work folder
MAX_BYTES = 100 * 1024  # a bigger file is shown only up to here
ITEM = re.compile(r"^\s*[-*] \[([ xX])\]", re.M)  # "- [ ] to do" and "- [x] done"


def read(workspace: Path) -> dict:
    """The board's content: the text (keys hidden), how many items are done, and whether the end was cut off."""
    try:
        path = resolve_in_workspace(workspace, NAME)  # a link pointing outside the work folder is not read
        if not path.is_file():  # a folder, or a pipe (opening a pipe would wait forever)
            raise FileNotFoundError(path)
        with path.open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
    except (SandboxError, OSError):  # no file, not a file, no permission
        return {"exists": False, "text": "", "done": 0, "total": 0, "cut": False}
    cut = len(raw) > MAX_BYTES
    if cut:
        raw = raw[:MAX_BYTES]
        raw = raw[: raw.rfind(b"\n") + 1] or raw  # stop at a line end, not in the middle of a character
    text = redact(raw.decode("utf-8", "replace"))[0]
    marks = ITEM.findall(text)
    return {"exists": True, "text": text, "done": sum(m != " " for m in marks), "total": len(marks), "cut": cut}
