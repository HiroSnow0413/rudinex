"""安全装置：エージェントが勝手なことをしないための仕組み。

ここにあるのは、柵（ガードレール）の部品です。
  1. resolve_in_workspace  … ファイルを触れるのは workspace の中だけにする
  2. make_diff             … 書き込む前に「どこがどう変わるか」を見せる
  3. Approvals             … 人が［許可］か［拒否］を押すまで待つ（Human-in-the-Loop）
                             人が［全て許可］を選んだら、そのあとは待たずに許可する（危ないものは除く）
  4. redact                … 道具の結果から API キーを伏せる（AI にも画面にも出さない）
  5. reveal                … 人には見えないが AI には読める文字を、[U+202E] のような印に変える
  6. inspect               … 道具の結果に、AI への指示のような文（プロンプトインジェクション）がないかを見る
  7. danger, danger_path   … 危ないコマンドと書き込み先を見つけ、承認のカードに理由を出す

【安全装置の限界】
run_command はコマンドを workspace の中で実行するだけです。コマンド自体は
PC 全体に触れられます（たとえば「cat ../.env」で設定ファイルを読めます。結果のキーは伏せますが、
結果を見せずにキーを外へ送るコマンドは作れます）。コマンドに対する守りは、毎回の人の承認だけです。
承認する前に、必ずコマンドを読んでください。
画面の［ツール］で作った新しい道具（コマンドのひな形）も同じです。引数がパスでも、外を指すかは確かめません。
4〜7 の見張りは、決まった書き方の表で探すだけです。言い換えれば、すり抜けられます。最後の守りは、人の承認です。
"""

import difflib
import os
import re
import threading
import uuid
from collections.abc import Mapping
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
    # 行の終わりの改行を外して比べる（最後に改行のないファイルでも、- の行と + の行がつながらないように）
    lines = difflib.unified_diff(
        old.splitlines(),
        new.splitlines(),
        fromfile=f"{path}（今）",
        tofile=f"{path}（書き込み後）",
        lineterm="",
    )
    # 差分は画面に出すので、キーを伏せ、見えない文字を印に変える（前後の行に、ディスクにある本物のキーが出ないように）
    return redact(reveal("\n".join(lines))[0])[0]


# ── キーを伏せる ────────────────────────────────────────

SECRET_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY")  # Rudinex のキー。値をそのまま探して伏せる
REDACTED = "[伏せたキー]"

# よくある形のキー（学ぶ人が自分のアプリに入れたキーも、画面に映さないため）
SECRET_PATTERNS = [
    re.compile(r"(?<![0-9A-Za-z])AIza[0-9A-Za-z_-]{35}"),  # Google の API キー
    re.compile(r"(?<![0-9A-Za-z])sk-[0-9A-Za-z_-]{20,}"),  # OpenAI などのキー（risk-… のような語の途中では当てない）
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),  # 秘密鍵
    re.compile(r"ya29\.[0-9A-Za-z_-]{20,}"),  # Google のアクセストークン（gcloud auth print-access-token）
    re.compile(r"(?<![0-9A-Za-z/:])1//[0-9A-Za-z_-]{30,}"),  # Google のリフレッシュトークン（~/.config/gcloud/ のログイン情報）
]


def redact(text: str, environ: Mapping[str, str] = os.environ) -> tuple[str, int]:
    """text の中の API キーを REDACTED に変える。変えた文と、変えた数を返す。"""
    count = 0
    for name in SECRET_ENV:
        value = environ.get(name) or ""
        if len(value) >= 8 and value in text:  # 短すぎる値は、ふつうの文まで伏せてしまうので探さない
            count += text.count(value)
            text = text.replace(value, REDACTED)
    for pattern in SECRET_PATTERNS:
        text, n = pattern.subn(REDACTED, text)
        count += n
    return text, count


# ── 見えない文字を見せる ────────────────────────────────

# 人には見えないが、AI には読める文字。タグ文字は ASCII の文を丸ごと隠せる。向きを変える文字は、見た目の順番を入れ替える。
# U+200D（ゼロ幅接合子）は絵文字の組み合わせ（👨‍👩‍👧）に使うので入れない。U+FEFF はファイルの先頭（BOM）なら入れない
INVISIBLE = re.compile("[\U000E0000-\U000E007F\u202A-\u202E\u2066-\u2069\u200E\u200F\u200B\u200C\u2060]|(?<!^)\uFEFF")


def reveal(text: str) -> tuple[str, list[str]]:
    """見えない文字を [U+202E] のような印に変える。変えた文と、見つけた文字の一覧（重ならず、見つけた順）を返す。"""
    found: list[str] = []

    def mark(m: re.Match) -> str:
        code = f"U+{ord(m.group()):04X}"
        if code not in found:
            found.append(code)
        return f"[{code}]"

    return INVISIBLE.sub(mark, text), found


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
        self.all_allowed = False  # 全て許可（人が選んでから、会話をリセットするまで）

    def ask(self, agent: str, kind: str, detail: dict) -> bool:
        request = {"id": uuid.uuid4().hex[:8], "agent": agent, "kind": kind, "detail": detail}
        slot = {"event": threading.Event(), "ok": False, "request": request}
        with self._lock:
            self._waiting[request["id"]] = slot
        # 登録してから停止と全て許可を確かめる。同時に切り替わっても、cancel_all() や allow_all() か、ここのどちらかで必ず解ける
        stopped = self._stop is not None and self._stop.is_set()
        if stopped or self.all_allowed:
            with self._lock:
                self._waiting.pop(request["id"], None)
            if stopped:
                return False
            self._emit("auto_approved", request)  # 何を確認なしで許可したかは、画面に残す
            return True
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

    def allow_all(self, on: bool) -> None:
        """全て許可を切り替える。オンにしたら、いま待っている承認も許可で解く。"""
        self.all_allowed = on
        if on:
            with self._lock:
                slots = list(self._waiting.values())
            for slot in slots:
                slot["ok"] = True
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
