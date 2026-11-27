"""手足：エージェントが使える道具（ツール）。

Function Calling の仕組み：
  1. DECLARATIONS（道具の名前・説明・引数の形）を AI に渡す
  2. AI は「この道具を、この引数で使いたい」と返事をする（AI 自身は何も実行しない）
  3. Rudinex（このプログラム）が run_tool() で実際に実行し、結果を AI に返す

delegate（サブエージェント）だけは、ループそのものを使うので agent.py が処理します。
"""

import locale
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from rudinex.parts import load_skills
from rudinex.safety import SandboxError, make_diff, resolve_in_workspace

MAX_RESULT_CHARS = 10_000  # これより長い結果は切り詰める（トークンの節約）
COMMAND_TIMEOUT = 60  # コマンドは 60 秒で打ち切る


def _params(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required}


def _text(description: str) -> dict:
    return {"type": "string", "description": description}


# AI に渡す「道具の説明書」。どのモデルにも渡せるよう、ふつうの JSON Schema で書いています。
DECLARATIONS = [
    {
        "name": "list_files",
        "description": "workspace の中にあるファイルの一覧を返す。",
        "parameters": _params({"path": _text("一覧を見るフォルダ（workspace からの相対パス）。省略すると workspace 全体。")}, []),
    },
    {
        "name": "read_file",
        "description": "workspace の中のファイルを読んで、中身を返す。",
        "parameters": _params({"path": _text("読むファイルのパス（workspace からの相対パス）")}, ["path"]),
    },
    {
        "name": "write_file",
        "description": "workspace の中にファイルを作る。すでにあれば中身を全部置き換える。",
        "parameters": _params(
            {"path": _text("書くファイルのパス（workspace からの相対パス）"), "content": _text("ファイルの中身の全文")},
            ["path", "content"],
        ),
    },
    {
        "name": "run_command",
        "description": "workspace をカレントディレクトリにしてシェルのコマンドを実行し、出力を返す。実行の前に必ず人が承認する。",
        "parameters": _params({"command": _text("実行するコマンド")}, ["command"]),
    },
    {
        "name": "use_skill",
        "description": "スキル（作業の手順書）の本文を読み込む。スキルの一覧はシステムプロンプトにある。"
        "本文の最後に、スキルのフォルダにある資料の一覧が付いていれば、file でその資料も読める。",
        "parameters": _params(
            {"name": _text("読み込むスキルの名前"), "file": _text("スキルのフォルダの中の資料のパス。省略すると本文を読み込む。")},
            ["name"],
        ),
    },
    {
        "name": "delegate",
        "description": "調べ物や小さな作業を、サブエージェント（同僚）に任せる。"
        "サブエージェントはまっさらな状態から作業し、最後の報告だけを返す。",
        "parameters": _params(
            {
                "task": _text("任せる仕事の内容。必要な情報はすべてここに書く。"),
                "agent": _text("任せる相手（サブエージェントの一覧にある名前）。省くと、名前のない同僚に任せる。"),
            },
            ["task"],
        ),
    },
]


@dataclass
class ToolEnv:
    """道具が使う環境。"""

    workspace: Path
    ask: Callable[[str, dict], bool]  # 人に承認を求める（kind, detail）→ 許可なら True
    settings: dict  # {"confirm_write": bool}
    emit: Callable[[str, dict], None]  # 画面に知らせる
    agent: str = "main"  # "main"（親）か "sub"（サブエージェント）
    stop: threading.Event | None = None  # 停止ボタンの合図。動いているコマンドを止めるのに使う
    rules: Path | None = None  # skills/ を読むフォルダ（workspace の直下）。None なら workspace と同じ


# ── 道具の本体 ──────────────────────────────────────────


def list_files(env: ToolEnv, path: str = ".") -> str:
    folder = resolve_in_workspace(env.workspace, path)
    if not folder.is_dir():
        return f"エラー: フォルダではありません: {path}"
    root = env.workspace.resolve()
    files = sorted(p.relative_to(root).as_posix() for p in folder.rglob("*") if p.is_file())
    return "\n".join(files) or "（ファイルはありません）"


def read_file(env: ToolEnv, path: str) -> str:
    return resolve_in_workspace(env.workspace, path).read_text(encoding="utf-8", errors="replace")


def write_file(env: ToolEnv, path: str, content: str) -> str:
    target = resolve_in_workspace(env.workspace, path)
    old = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
    if env.settings.get("confirm_write", True):
        detail = {"path": path, "diff": make_diff(path, old, content), "new_file": not target.exists()}
        if not env.ask("write_file", detail):
            return "ユーザーが書き込みを拒否しました。"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    env.emit("file_written", {"agent": env.agent, "path": target.relative_to(env.workspace.resolve()).as_posix()})  # 画面に［開く］を出す
    return f"{path} に書き込みました（{len(content)} 文字）。"


def _decode(data: bytes, fallback: str | None = None) -> str:
    """コマンドの出力を文字に直す。まず UTF-8 で読み、読めなければ OS の文字コードで読み直す。

    日本語版 Windows の cmd.exe は、エラーメッセージなどを cp932（Shift_JIS の仲間）で出力するため。
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        encoding = fallback or ("oem" if os.name == "nt" else locale.getpreferredencoding(False))
        return data.decode(encoding, errors="replace")


def _kill_tree(proc: subprocess.Popen) -> None:
    """コマンドと、そこから起動されたプロセスをまとめて止める。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # ちょうど終わったところだった


def run_command(env: ToolEnv, command: str) -> str:
    # コマンドは毎回かならず人が承認する（この確認は設定で外せません）
    if not env.ask("run_command", {"command": command}):
        return "ユーザーがコマンドの実行を拒否しました。"
    # 新しいプロセスグループで起動しておくと、時間切れのときに子プロセスまでまとめて止められる
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    with subprocess.Popen(
        command,
        shell=True,
        cwd=env.workspace,
        stdin=subprocess.DEVNULL,  # 入力待ちで止まらないように、入力は渡さない
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONUTF8": "1"},  # 中で動く Python には UTF-8 で出力させる
        **group,
    ) as proc:
        # 少しずつ待ちながら、停止ボタンと時間切れを確かめる
        deadline = time.monotonic() + COMMAND_TIMEOUT
        while True:
            try:
                out, err = proc.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                stopped = env.stop is not None and env.stop.is_set()
                if stopped or time.monotonic() > deadline:
                    _kill_tree(proc)
                    out, err = proc.communicate()  # 止めるまでに出ていた出力は受け取る
                    reason = (
                        "停止ボタンが押されたので、コマンドを止めました。"
                        if stopped
                        else f"エラー: {COMMAND_TIMEOUT} 秒たっても終わらないので止めました。"
                        "サーバーのように動き続けるプログラムは、人に実行を任せてください。"
                    )
                    return f"{reason}\n--- 止めるまでの出力 ---\n{_decode(out)}\n--- エラー出力 ---\n{_decode(err)}"
    return f"終了コード: {proc.returncode}\n--- 出力 ---\n{_decode(out)}\n--- エラー出力 ---\n{_decode(err)}"


def use_skill(env: ToolEnv, name: str, file: str = "") -> str:
    skills = load_skills(env.rules or env.workspace)
    if name not in skills:
        return f"エラー: {name} というスキルはありません。あるのは: {', '.join(skills) or 'なし'}"
    skill = skills[name]
    if file:
        if skill["dir"] is None:
            return f"エラー: {name} は1つのファイルだけのスキルなので、ほかの資料はありません。"
        try:  # 読めるのは、そのスキルのフォルダの中だけ（作業フォルダの柵と同じ仕組みを使う）
            text = resolve_in_workspace(skill["dir"], file).read_text(encoding="utf-8", errors="replace")
        except SandboxError:
            raise SandboxError(f"スキル {name} のフォルダの外は読めません: {file}") from None
    else:
        text = skill["body"]
        if skill["files"]:
            text += "\n\n（このスキルのフォルダにある資料。use_skill の file で読めます）\n" + "\n".join(skill["files"])
    env.emit("skill_loaded", {"agent": env.agent, "name": name, "file": file, "chars": len(text), "icon": skill["icon"]})
    return text


_TOOLS = {f.__name__: f for f in (list_files, read_file, write_file, run_command, use_skill)}


def run_tool(name: str, args: dict, env: ToolEnv) -> str:
    """道具を実行して、結果を文字列で返す。失敗しても例外は出さず「エラー: …」を返す。

    エラーを文章で返すと、AI はそれを読んで別のやり方を考えられます。
    """
    func = _TOOLS.get(name)
    if func is None:
        return f"エラー: {name} という道具はありません。"
    try:
        result = func(env, **args)
    except SandboxError as e:
        env.emit("sandbox_blocked", {"agent": env.agent, "path": str(args.get("path") or args.get("file") or "")})
        return f"エラー: {e}"
    except TypeError as e:
        return f"エラー: 引数が正しくありません（{e}）"
    except Exception as e:  # ファイルが無い、など
        return f"エラー: {type(e).__name__}: {e}"
    if len(result) > MAX_RESULT_CHARS:
        cut = len(result) - MAX_RESULT_CHARS
        result = result[:MAX_RESULT_CHARS] + f"\n…（長すぎるので残りの {cut} 文字を切り詰めました）"
    return result
