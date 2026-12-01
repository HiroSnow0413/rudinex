"""残すファイル（会話、手元のプロジェクトの一覧、外のサーバー、ChatGPT のログイン）の、書き方と、壊れていたときの残し方。

  write      … 本人だけが読める形で書く。書いている途中で落ちても、同時に書いても、壊れたファイルを置かない
  set_aside  … 壊れたファイルを、名前を変えて残す（次の保存で、上書きして消さないように）
"""

import json
import os
import tempfile
from pathlib import Path


def write(path: Path, data, **style) -> None:
    """JSON で書く（フォルダは 0700、ファイルは 0600）。style は json.dump に渡す書き方。

    一時ファイルに書いてから置き換える。一時ファイルの名前は書くたびに変える
    （同じ名前だと、Rudinex を2つ動かしたときに、2人の書いたものが混ざる）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")  # 初めから 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, **style)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def set_aside(path: Path, mark: str = "broken") -> Path:
    """<名前>.broken.json に名前を変えて、その場所を返す。前に残したものがあれば、.broken-2.json のように番号を付ける。"""
    kept, number = path.with_name(f"{path.stem}.{mark}.json"), 1
    while os.path.lexists(kept):
        number += 1
        kept = path.with_name(f"{path.stem}.{mark}-{number}.json")
    try:
        os.replace(path, kept)
    except OSError:  # 名前を変えられない（フォルダに書けない）ときは、次の保存もできないので、上書きの心配はない
        return path
    return kept
