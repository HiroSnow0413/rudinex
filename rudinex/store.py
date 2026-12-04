"""How the files we keep (conversations, the list of local projects, external servers, the ChatGPT login) are written, and how a broken one is kept.

  write      … write so only the owner can read it. Even if we crash midway or write at the same time, no broken file is left
  write_text … write like write, but with the text as is (work journal)
  set_aside  … rename a broken file and keep it (so the next save does not overwrite and lose it)
"""

import contextlib
import glob
import json
import os
import tempfile
import time
from pathlib import Path

STALE = 3600  # A temp file older than this was left behind when a write was stopped midway (seconds)


def write(path: Path, data, **style) -> None:
    """Write as JSON (folder 0700, file 0600). style is the way of writing passed to json.dump."""
    _replace(path, lambda f: json.dump(data, f, **style))


def write_text(path: Path, text: str) -> None:
    """Write the text as is in UTF-8 (newlines are not changed either). Written the same way as write."""
    _replace(path, lambda f: f.write(text))


def _replace(path: Path, fill) -> None:
    """Write to a temp file with fill, then swap it in. The temp file name changes on every write
    (with the same name, two running Rudinex would mix what the two wrote).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    for old in path.parent.glob(glob.escape(path.name) + ".????????.tmp"):  # it may hold a token, so do not leave it behind
        with contextlib.suppress(OSError):
            if old.stat().st_mtime < time.time() - STALE:
                old.unlink()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")  # 0600 from the start
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            fill(f)
        for wait in (0.02, 0.05, 0.1, 0.2, 0):  # Windows refuses to replace a file while another program is reading it
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if not wait:
                    raise
                time.sleep(wait)
    except BaseException:
        os.unlink(tmp)
        raise


def set_aside(path: Path, mark: str = "broken") -> Path:
    """Rename it to <name>.broken.json (MEMORY.broken.md for MEMORY.md) and return that location. If one was kept before, number it like .broken-2.json.

    If it cannot be renamed, make a copy (on Windows, when another program has it open). If it cannot be copied, return the original location.
    """
    kept, before = path.with_name(f"{path.stem}.{mark}{path.suffix}"), []
    while os.path.lexists(kept):
        before.append(kept)
        kept = path.with_name(f"{path.stem}.{mark}-{len(before) + 1}{path.suffix}")
    with contextlib.suppress(OSError):
        os.replace(path, kept)
        return kept
    with contextlib.suppress(OSError):
        data = path.read_bytes()
        for old in before:  # the original is still there, so do not add a copy on every read
            if old.is_file() and old.read_bytes() == data:
                return old
        fd = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            return kept
        except OSError:  # do not leave a half-written copy
            kept.unlink(missing_ok=True)
    return path  # cannot write to the folder. The next save cannot happen either, so there is no worry of overwriting
