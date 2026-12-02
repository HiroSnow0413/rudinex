"""残すファイル（会話、手元のプロジェクトの一覧、外のサーバー、ChatGPT のログイン）の、書き方と、壊れていたときの残し方。

  write      … 本人だけが読める形で書く。書いている途中で落ちても、同時に書いても、壊れたファイルを置かない
  write_text … write と同じ書き方で、文をそのまま書く（業務日誌）
  set_aside  … 壊れたファイルを、名前を変えて残す（次の保存で、上書きして消さないように）
"""

import contextlib
import glob
import json
import os
import tempfile
import time
from pathlib import Path

STALE = 3600  # これより古い一時ファイルは、書いている途中で止められて残ったもの（秒）


def write(path: Path, data, **style) -> None:
    """JSON で書く（フォルダは 0700、ファイルは 0600）。style は json.dump に渡す書き方。"""
    _replace(path, lambda f: json.dump(data, f, **style))


def write_text(path: Path, text: str) -> None:
    """文をそのまま UTF-8 で書く（改行も変えない）。書き方は write と同じ。"""
    _replace(path, lambda f: f.write(text))


def _replace(path: Path, fill) -> None:
    """一時ファイルに fill で書いてから置き換える。一時ファイルの名前は書くたびに変える
    （同じ名前だと、Rudinex を2つ動かしたときに、2人の書いたものが混ざる）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    for old in path.parent.glob(glob.escape(path.name) + ".????????.tmp"):  # トークンが入っていることがあるので、残さない
        with contextlib.suppress(OSError):
            if old.stat().st_mtime < time.time() - STALE:
                old.unlink()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")  # 初めから 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            fill(f)
        for wait in (0.02, 0.05, 0.1, 0.2, 0):  # Windows は、ほかのプログラムが読んでいる間の置き換えを断る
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
    """<名前>.broken.json（MEMORY.md なら MEMORY.broken.md）に名前を変えて、その場所を返す。前に残したものがあれば、.broken-2.json のように番号を付ける。

    名前を変えられなければ、写しを取る（Windows で、ほかのプログラムが開いているとき）。写しも取れなければ、もとの場所を返す。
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
        for old in before:  # 元が残っているので、読むたびに写しを増やさない
            if old.is_file() and old.read_bytes() == data:
                return old
        fd = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            return kept
        except OSError:  # 途中までの写しを残さない
            kept.unlink(missing_ok=True)
    return path  # フォルダに書けない。次の保存もできないので、上書きの心配はない
