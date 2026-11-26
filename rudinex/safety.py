"""安全装置：エージェントが勝手なことをしないための仕組み。

ここにあるのは3つです。
  1. resolve_in_workspace  … ファイルを触れるのは workspace の中だけにする
  2. make_diff             … 書き込む前に「どこがどう変わるか」を見せる
  3. Approvals             … 人が［許可］か［拒否］を押すまで待つ（Human-in-the-Loop）

【安全装置の限界】
run_command はコマンドを workspace の中で実行するだけです。コマンド自体は
PC 全体に触れられます（たとえば「cat ../.env」で設定ファイルを読めます）。
コマンドに対する守りは、毎回の人の承認だけです。承認する前に、必ずコマンドを読んでください。
"""

import difflib
import threading
import uuid
from pathlib import Path
from typing import Callable


class SandboxError(Exception):
    """workspace の外を指すパスが渡されたときのエラー。"""


def resolve_in_workspace(workspace: Path, path: str) -> Path:
    """path を workspace の中の実際の場所に直す。外を指していたら SandboxError。

    resolve() は「../」やシンボリックリンクをたどった先の、本当の場所を返します。
    その場所が workspace の中にあるかどうかで判定するので、どんな書き方でも外には出られません。
    （絶対パス "/etc/passwd" は、workspace / "/etc/passwd" が "/etc/passwd" になるので、ここで弾かれます）
    """
    root = workspace.resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        raise SandboxError(f"workspace の外は触れません: {path}")
    return target


def make_diff(path: str, old: str, new: str) -> str:
    """書き込みの前後の違いを、unified diff（- が消える行、+ が増える行）で返す。"""
    lines = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"{path}（今）",
        tofile=f"{path}（書き込み後）",
    )
    return "".join(lines)


class Approvals:
    """人の承認を待つ窓口。

    エージェントのスレッドが ask() を呼ぶと、画面に承認カードを出す知らせを送り、
    人がボタンを押して answer() が呼ばれるまで止まって待ちます。
    """

    def __init__(self, emit: Callable[[str, dict], None], stop: threading.Event | None = None):
        self._emit = emit
        self._stop = stop  # 停止ボタンの合図。押されたあとの承認は、待たずに「拒否」にする
        self._lock = threading.Lock()
        self._waiting: dict[str, dict] = {}  # id → {"event", "ok", "request"}

    def ask(self, agent: str, kind: str, detail: dict) -> bool:
        request = {"id": uuid.uuid4().hex[:8], "agent": agent, "kind": kind, "detail": detail}
        slot = {"event": threading.Event(), "ok": False, "request": request}
        with self._lock:
            self._waiting[request["id"]] = slot
        # 登録してから停止を確かめる。停止と同時でも、cancel_all() かここのどちらかで必ず解ける
        if self._stop is not None and self._stop.is_set():
            with self._lock:
                self._waiting.pop(request["id"], None)
            return False
        self._emit("approval_request", request)
        slot["event"].wait()  # ここで人の答えを待つ
        with self._lock:
            self._waiting.pop(request["id"], None)
        return slot["ok"]

    def answer(self, request_id: str, ok: bool) -> None:
        with self._lock:
            slot = self._waiting.get(request_id)
        if slot:
            slot["ok"] = ok
            slot["event"].set()

    def cancel_all(self) -> None:
        """停止ボタン用：待っているものを全部「拒否」で解く。"""
        with self._lock:
            slots = list(self._waiting.values())
        for slot in slots:
            slot["ok"] = False
            slot["event"].set()

    def pending(self) -> list[dict]:
        """まだ答えが出ていない承認（画面を再読み込みしたときの描き直し用）。"""
        with self._lock:
            return [s["request"] for s in self._waiting.values() if not s["event"].is_set()]
