"""窓口：ブラウザの画面と、エージェントをつなぐ小さな Web サーバー。

Python に最初から入っている http.server だけで作っています。
  ・画面（web/index.html）を配る
  ・エージェントの様子を、Server-Sent Events（SSE）で画面に流し続ける
  ・画面からの指示、承認、停止を受け取る

【安全のための決まり】
  ・待ち受けるのは 127.0.0.1（このPC）だけ。ほかのPCからはつながらない
  ・起動のたびに合言葉（トークン）を作り、それを知らない相手の操作は受け付けない
    （ブラウザで開いている別の Web ページが、勝手に「許可」を押せないように）
  ・Host ヘッダーも確かめる（DNS リバインディングという攻撃への対策）
  ・workspace の中のファイルは配らない（AI が書いた JS がこの画面と同じ扱いで動かないように）
    作ったものは、［開く］で OS に開かせる（HTML はブラウザで、ほかは Finder などで場所だけを見せる）
  ・ChatGPT のログインの戻り（/auth/callback）だけは合言葉なしで受ける（auth.openai.com から戻るブラウザは合言葉を持たない）。
    代わりに、ログインを始めたときの乱数（state）が合うかを chatgpt.py が確かめる
"""

import argparse
import hmac
import html
import json
import os
import queue
import re
import secrets
import signal
import subprocess
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dotenv import dotenv_values, set_key

from rudinex import __version__, chatgpt, conversation, folders, limits, mcp, mcp_servers, memory
from rudinex.lang import LANGS, both, current, t
from rudinex.agent import PARENT_ONLY, UNSEEN_TOOLS, can_compact, compact, conversation_tokens, run_agent, sub_tools
from rudinex.brain import (
    auth_method, available_models, key_hint, maker, model_name, openai_auth, openai_key_hint, price_page, reset_client,
)
from rudinex.parts import (
    PartError, delete_agent, delete_custom_tool, delete_skill, load_agents, load_builtin, load_skills,
    map_tools, save_agent, save_builtin, save_custom_tool, save_skill,
)
from rudinex.safety import Approvals, SandboxError, Seen, redact, resolve_in_workspace, sendable
from rudinex.tools import BUILTIN_ICONS, DECLARATIONS, DEFAULT_TOOL_ICON, MCP_ICON, custom_declaration, custom_tools, stop_commands

WEB = Path(__file__).parent / "web"


def forbidden_text() -> bytes:
    return t("合言葉（トークン）が違います。Rudinex を起動し直した場合は、"
             "ターミナルに出た新しい URL（?token= で終わるもの）から開き直してください。",
             "Wrong token. If you restarted Rudinex, open it again from the new URL shown in the terminal "
             "(the one ending in ?token=).").encode()
PROJECT_FORM = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")  # Google Cloud のプロジェクト ID の決まり（6〜30 文字）
PLACEHOLDER_PROJECT = "your-project-id"  # .env.example の見本の値
API_KEY_FORM = re.compile(r"[A-Za-z0-9._-]{10,300}")  # 改行や記号を入れさせない（.env に別の行を書き込ませないため）
FOLDER_NAME = re.compile(r"[\w\- ]{1,50}")  # 作業フォルダの名前。「.」や「/」を入れさせない（外に出ない、.app を開かない）
HOME = Path(__file__).resolve().parent.parent  # rudinex フォルダ（pyproject.toml があるところ）
PART_FOLDERS = ("skills", "agents", "tools")  # 部品の置き場所（workspace の直下）。作業フォルダには選ばせない
# サブエージェントの tools: の1つと model:。改行（や改行として読まれる文字）とカンマは断る。ほかの記号は引用符で囲んで書く
TOOL_NAME = re.compile(r"[^\x00-\x1f\x7f\x85\u2028\u2029,]{1,100}")
MODEL_NAME = re.compile(r"[^\x00-\x1f\x7f\x85\u2028\u2029]{1,100}")
ICONS = WEB / "img" / "icons"  # 部品のアイコンの候補（選んでいない部品の絵は、画面が決める）
OPENAI_AUTHS = ("api_key", "chatgpt")  # OpenAI へのつなぎ方
# ChatGPT のログインから戻ってきたタブに出す、小さなページ（Rudinex の画面とは別。トークンは入れない）
CALLBACK_PAGE = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rudinex</title><link rel="icon" href="/img/logo.png">
<style>body{{font:16px/1.7 system-ui,sans-serif;max-width:36em;margin:15vh auto;padding:0 1.5em;color:#222}}</style>
</head><body><h1>Rudinex</h1><p>{message}</p></body></html>
"""
CONTENT_TYPES = {".png": "image/png", ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp"}


_saving = threading.Lock()  # .env は「読んで、書き換えて、書く」。重なると、先に書いた行（API キーなど）が消える


def save_env(path: Path | None, **values: str) -> None:
    """設定を、いまの起動に効かせ、.env にも書いて次の起動に残す（path が None なら書かない）。"""
    with _saving:
        if path is not None and path.exists():
            path.chmod(0o600)  # API キーが入るので、書く前に自分だけが読めるようにしておく（新しく作るときは最初から 600）
        for key, value in values.items():
            os.environ[key] = value
            if path is not None:
                set_key(path, key, value, quote_mode="never")


# ［設定］が .env に書くキーとつなぎ方。シェルの環境変数より .env を優先する（起動し直すたびに、別のキーに戻らないように）
ENV_FIRST = ("GEMINI_API_KEY", "OPENAI_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_CLOUD_PROJECT", "RUDINEX_OPENAI_AUTH")


def shown_project() -> str | None:
    """画面に出すプロジェクト ID（秘密ではないので、全部を出す）。見本の値は、入れていないのと同じに扱う。"""
    project = os.getenv("GOOGLE_CLOUD_PROJECT")
    return project if project and project != PLACEHOLDER_PROJECT else None


def load_env(path: Path) -> None:
    """rudinex フォルダの .env を読む（画面の［設定］も、ここに書き込む）。"""
    try:
        for name, value in dotenv_values(path).items():
            if value is not None and (name not in os.environ or (name in ENV_FIRST and value)):
                os.environ[name] = value
    except ValueError:  # UTF-8 でない、NUL がある（UTF-16 で保存した）
        raise SystemExit(both(f"{path} を読めません。文字コードを UTF-8 にして、保存し直してください。",
                              f"Cannot read {path}. Save it again with the UTF-8 encoding."))


def icon_names() -> list[str]:
    return sorted(p.stem for p in ICONS.glob("*.png"))


def home_dir() -> Path:
    """.env と workspace を置くフォルダ。どこで起動しても rudinex フォルダを使う（見つからなければ、起動したフォルダ）。"""
    return HOME if (HOME / "pyproject.toml").is_file() else Path.cwd()


def open_in_os(path: Path, reveal: bool = False) -> None:
    """作ったものを OS で開く。フォルダは Finder などで、HTML はブラウザで開く。

    reveal なら、開かずに Finder などで場所だけを見せる。
    .command や .bat のようなファイルは、開くとそのまま実行されてしまうため。
    """
    if not reveal and path.is_file():
        webbrowser.open(path.as_uri())
        return
    if sys.platform == "darwin":
        command = ["open", "-R", str(path)] if reveal else ["open", str(path)]
    elif os.name == "nt":
        command = ["explorer", f"/select,{path}"] if reveal else ["explorer", str(path)]
    else:
        command = ["xdg-open", str(path.parent if reveal else path)]
    subprocess.run(command, timeout=10, capture_output=True)


class BusyError(Exception):
    """AI が動いているので、いまはできない。"""


class Session:
    """1台のPCで1人が使う前提の、ただ1つの会話。指示が終わるたびにファイルに残し、起動したときに戻す（conversation.py）。"""

    def __init__(self, workspace: Path):
        self.root = workspace  # workspace フォルダ。AGENTS.md と skills/ はいつもここから読む
        self.workspace = workspace  # AI がファイルを触れるフォルダ（root か、その中のフォルダか、手元のプロジェクト）
        self.history: list[dict] = []
        self.earlier: list[dict] = []  # 縮める前のやりとり。チャットに出すためだけのもので、AI には送らない
        self.totals = {"input": 0, "cached": 0, "output": 0, "thoughts": 0, "cost_usd": 0.0, "cost_known": True}
        self.settings = {
            "confirm_write": True, "model": model_name(), "lang": current(),  # None：まだ選ばれていない（画面がブラウザの言語で選ぶ）
            "limits": limits.from_env(),  # エージェントの上限（.env にあれば、その値）
        }
        self.stop = threading.Event()
        self.running = False
        self.last_context: dict | None = None
        self.usage_log: list[dict] = []  # ステップごとのトークンと料金（画面を再読み込みしても表を描き直せるように）
        self.turn = 0  # 何番目の指示か（指示ごとの料金の合計を出すため）
        self.seq = 0  # 知らせの通し番号（再読み込みのとき、/state より前の知らせを見分けるため）
        self.subscribers: list[queue.Queue] = []
        self._lock = threading.Lock()
        self.approvals = Approvals(self.emit, self.stop)
        self.restored: dict | None = None  # 前回の会話を読み込んだときの {saved_at, count, folder_missing}
        self.broken: str | None = None  # 読めなかった会話のファイル（名前を変えて残したもの）
        self.port: int | None = None  # 画面のポート（外のサーバーの道具に、Rudinex 自身を触らせないため）
        self.seen = Seen()  # AI がこの会話で読んだもの（外のサーバーに渡す引数を見張る）
        self.mcp = mcp_servers.Servers(self.emit, writable=self.writable, port=lambda: self.port)  # 作るだけでは、どのサーバーも動かない
        self.sub: dict | None = None  # いま動いているサブエージェントの {name, icon}（再読み込みしても、部屋で寝た姿に戻らないように）
        memory.start()  # 起動したときの業務日誌は信じる。このあと外で変わったら、人が確かめるまで台本に入れない
        self._restore()

    def _restore(self) -> None:
        """前回の作業フォルダと、そのフォルダの会話、最後に送った中身の内訳を戻す。"""
        try:
            moved = conversation.migrate(self.root, self.folders())
            if moved:
                folders.set_last(self.root, moved.resolve())
        except OSError:  # 移せなくても、起動は止めない
            pass
        self.workspace, missing = self._last_folder()
        self._enter(conversation.load(self.root, self.workspace), missing)

    def _last_folder(self) -> tuple[Path, str]:
        """最後に使った作業フォルダと、戻れなかったときのその名前（消された、選べなくなった、一覧から外した）。"""
        saved = folders.last(self.root)
        last = Path(saved)
        if not saved or last == self.root.resolve():
            return self.root, ""
        if last.parent == self.root.resolve() and last.name in self.folders():
            return self.root / last.name, ""
        if any(p["path"] == saved for p in folders.projects()):  # 人が確かめたものだけ
            try:
                if folders.still(last, root=self.root):  # 選んだあとでリンクに変わっていたら、戻さない
                    return last, ""
            except OSError:
                pass
        return self.root, last.name

    def _enter(self, data: dict, missing: str = "") -> None:
        """読み込んだ会話を、いまの会話にする。手元のプロジェクトなら、守りを強くする。"""
        self.broken = data["broken"]
        self.history, self.earlier, self.last_context = data["history"], data["earlier"], data["context"]
        missing = missing or (data["folder"] if self.workspace == self.root else "")  # 前の形で、そのフォルダがもうない
        count = len(self.earlier) + len(self.history)
        self.restored = {"saved_at": data["saved_at"], "count": count, "folder_missing": missing} if count or missing else None
        self.approvals.ask_commands = self.outside
        self._remember()
        if self.outside:  # workspace でゆるめた守りを、手元のプロジェクトに持ち込まない
            self.settings["confirm_write"] = True

    def _remember(self) -> None:
        """読んだものの記録を、残っている会話から作り直す。"""
        self.seen.clear()
        for h in self.earlier + self.history:
            if h["role"] == "user" and not h.get("summary"):
                self.seen.say(h["text"])
            elif h["role"] == "tool" and h.get("result") and h["name"] not in UNSEEN_TOOLS:
                server = h["name"].split("__")[1] if h["name"].startswith("mcp__") and h["name"].count("__") > 1 else ""
                self.seen.add(t(f"前の会話の、MCP の {server} の結果", f"MCP {server} result, earlier in the conversation") if server
                              else t(f"前の会話の、{h['name']} の結果", f"{h['name']} result, earlier in the conversation"),
                              h["result"], server)

    def writable(self) -> list[Path]:
        """AI が書き換えられる場所（workspace と、手元のプロジェクト）。ここのプログラムをつなぐときは、人に知らせる。"""
        return [folders.real(self.root), *(Path(p["path"]) for p in folders.projects())]

    def _write(self) -> None:
        conversation.save(self.root, folder=self.workspace, earlier=self.earlier, history=self.history, context=self.last_context)

    def save(self) -> None:
        """会話をファイルに残す。書けなくても AI は止めず、画面に知らせる。"""
        try:
            self._write()
        except (OSError, ValueError) as e:  # ValueError：UTF-8 で書けない文字がある（ここで落ちると「実行中」のまま戻らない）
            why = getattr(e, "strerror", None) or type(e).__name__
            self.emit("error", {"agent": "main", "message": t(f"会話を保存できませんでした（{why}）。起動し直すと、この会話は戻りません。",
                                                              f"Could not save the conversation ({why}). If you restart, this conversation will not come back.")})

    @property
    def outside(self) -> bool:
        """手元のプロジェクト（workspace の外のフォルダ）を触っているか。"""
        return self.workspace != self.root and self.root not in self.workspace.parents  # リンクをたどらない（選んだときのまま）

    def folder_name(self) -> str:
        """workspace の中で選んだフォルダの名前。workspace そのものと、手元のプロジェクトのときは空。"""
        return "" if self.workspace == self.root or self.outside else self.workspace.name

    def begin(self) -> bool:
        """「実行中」を確保する（別のタブの指示と重ならないように）。もう実行中なら False。"""
        with self._lock:
            if self.running:
                return False
            self.running = True
            return True

    def switch(self, target: Path) -> None:
        """作業フォルダを変える。いまの会話を保存し、変えた先の会話に切り替える。

        先に保存と読み込みを済ませ、全部できたら変える（保存に失敗したら、変えずに OSError。会話が消えないように）。
        """
        if not self.begin():
            raise BusyError
        try:
            if self.history or self.earlier or conversation.path_for(self.root, self.workspace).exists():
                self._write()
            data = conversation.load(self.root, target)
            inside = target == self.root or self.root in target.parents
            if not inside:
                folders.remember(target)
            folders.set_last(self.root, target.resolve() if inside else target)
            self.approvals.allow_all(False)
            self.workspace = target
            self._enter(data)
        finally:
            self.running = False
        self.emit("folder", {"agent": "main"})

    def emit(self, event: str, data: dict) -> None:
        """知らせを、つながっている画面すべてに配る。"""
        if event == "usage":
            data = {**data, "turn": self.turn}
            self.usage_log.append(data)
            for key in ("input", "cached", "output", "thoughts"):
                self.totals[key] += data[key]
            if data["cost_usd"] is None:
                self.totals["cost_known"] = False
            else:
                self.totals["cost_usd"] += data["cost_usd"]
        if event == "context" and data["agent"] == "main":
            self.last_context = data
        if event == "sub_start":
            self.sub = {"name": data["name"], "icon": data["icon"]}
        elif event in ("sub_end", "idle"):
            self.sub = None
        self._broadcast(event, data)
        if event == "usage":
            self._broadcast("totals", self.totals_view())

    def _broadcast(self, event: str, data: dict) -> None:
        with self._lock:  # 番号を振る順と、画面に届く順をそろえる
            self.seq += 1
            message = json.dumps({"event": event, "data": data, "seq": self.seq}, ensure_ascii=False, default=str)
            for q in self.subscribers:
                q.put(message)

    def subscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self.subscribers.append(q)

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def totals_view(self) -> dict:
        from rudinex.brain import USD_TO_JPY

        known = self.totals["cost_known"]
        return {**self.totals, "cost_jpy": self.totals["cost_usd"] * USD_TO_JPY if known else None}

    def start(self, text: str) -> bool:
        """エージェントを別スレッドで動かす。すでに動いていれば False。"""
        with self._lock:
            if self.running:
                return False
            self.running = True
            self.turn += 1
        self.stop.clear()
        threading.Thread(target=self._run, args=(text,), daemon=True).start()
        return True

    def _compact(self, auto: bool) -> None:
        compact(self.history, self.earlier, self.last_context, emit=self.emit, approvals=self.approvals,
                settings=self.settings, auto=auto)

    def start_compact(self) -> HTTPStatus:
        """［今すぐ縮める］：会話を要約1つに縮める。指示1つとして数える（指示ごとの料金のまとめがずれないように）。"""
        with self._lock:
            if self.running:
                return HTTPStatus.CONFLICT
            if not can_compact(self.history):
                return HTTPStatus.BAD_REQUEST
            self.running = True
            self.turn += 1
        self.stop.clear()
        threading.Thread(target=self._run_compact, daemon=True).start()
        return HTTPStatus.OK

    def _run_compact(self) -> None:
        try:
            self._compact(auto=False)
        except Exception as e:  # 想定外のエラーでも、画面が固まらないようにする
            self.emit("error", {"agent": "main", "message": t(f"想定外のエラー: {type(e).__name__}: {e}",
                                                              f"Unexpected error: {type(e).__name__}: {e}")})
        finally:
            self.save()
            self.running = False
            self.emit("idle", {"agent": "main"})

    def _project(self) -> dict | None:
        """手元のプロジェクトのとき、台本に入れるもの。AGENTS.md は、人が従わせると決めた中身のままのときだけ入れる。"""
        if not self.outside:
            return None
        rules = folders.rules(self.workspace)
        if rules and rules["decided"] is None:  # まだ決めていないか、決めたあとで変わった
            self.emit("rules_changed", {"agent": "main", "name": self.workspace.name, "error": rules["error"]})
        return {"name": self.workspace.name, "agents_md": rules["text"] if rules and rules["decided"] else ""}

    def _run(self, text: str) -> None:
        try:
            # 会話の部分がしきいを超えていたら、指示を送る前に縮める（失敗しても、指示はそのまま動かす）
            if can_compact(self.history) and conversation_tokens(self.last_context) >= limits.get(self.settings, "compact_tokens"):
                self._compact(auto=True)
                self.save()  # 要約を払ったので、指示の途中で止められても残るように、ここで書く（会話は要約1つで、組は崩れていない）
            self.mcp.refresh(self.stop)  # 説明文が変わった道具を、渡さないように
            run_agent(
                text, self.history, emit=self.emit, approvals=self.approvals,
                settings=self.settings, stop=self.stop, workspace=self.workspace, rules=self.root, project=self._project(),
                mcp=self.mcp, seen=self.seen,
            )
        except Exception as e:  # 想定外のエラーでも、画面が固まらないようにする
            self.emit("error", {"agent": "main", "message": t(f"想定外のエラー: {type(e).__name__}: {e}",
                                                              f"Unexpected error: {type(e).__name__}: {e}")})
        finally:
            self.save()  # 「実行中」を外す前に書く（外したあとだと、リセットと重なるため）
            self.running = False
            self.emit("idle", {"agent": "main"})

    def reset(self) -> None:
        """会話を消して、資料の束を空にする。全て許可も元に戻す。"""
        self.approvals.allow_all(False)
        self.history.clear()
        self.earlier.clear()
        self.last_context = None
        self.restored = self.broken = None
        self.seen.clear()
        self.save()  # 保存した会話も空にする
        self.emit("reset", {"agent": "main"})

    def fit_model(self) -> None:
        """つなぎ方を変えたあと、選んでいたモデルが選べなくなっていたら、既定のモデルに戻す。"""
        if self.settings["model"] not in available_models():
            self.settings["model"] = model_name()

    def folders(self) -> list[str]:
        """作業フォルダに選べる、workspace の中のフォルダ（skills/ と、外を指すリンクは除く）。"""
        return sorted(
            p.name for p in self.root.iterdir()
            if p.is_dir() and not p.is_symlink() and FOLDER_NAME.fullmatch(p.name) and p.name.casefold() not in PART_FOLDERS
        )

    def projects_view(self) -> list[dict]:
        paths = [p["path"] for p in folders.projects()]
        names = folders.labels(paths)
        return [{"path": p, "label": names[p], "missing": not os.path.isdir(p)} for p in paths]

    def project_view(self) -> dict | None:
        """いまの手元のプロジェクト（workspace のときは None）。AGENTS.md の中身は入れない。"""
        if not self.outside:
            return None
        path = str(self.workspace)
        rules = folders.rules(self.workspace)
        return {"path": path, "name": self.workspace.name, "label": folders.labels([p["path"] for p in folders.projects()]).get(path, self.workspace.name),
                "git": folders.has_git(self.workspace), "agents_md": {k: v for k, v in rules.items() if k != "text"} if rules else None}

    def memory_view(self) -> dict:
        """部屋の札に出す、業務日誌の項目の数と、Rudinex の外で変わったか。"""
        view = memory.view(limits.get(self.settings, "memory_chars"))
        return {"entries": view["entries"], "changed": view["changed"]}

    def state(self) -> dict:
        """画面を描き直すための、今の状態のすべて。"""
        with self._lock:
            seq = self.seq  # 最初に読む。これより後の番号の知らせは、画面がこのあと足し込む
        history = [{k: v for k, v in h.items() if k != "raw"} for h in self.history]
        return {
            "history": history,
            "earlier": self.earlier,
            "restored": self.restored,
            "broken": self.broken,
            "totals": self.totals_view(),
            "settings": self.settings,
            "limits_table": limits.table(),  # 上限の入力欄を作るための、名前・単位・範囲
            "running": self.running,
            "sub": self.sub,
            "pending_approvals": self.approvals.pending(),
            "context": self.last_context,
            "usage": self.usage_log,
            "turn": self.turn,
            "seq": seq,
            "models": available_models(),
            "makers": {m: maker(m) for m in available_models()},  # モデルの会社（画面でまとめて並べるため）
            "auth": {"method": auth_method(), "key_hint": key_hint(), "project": shown_project(), "openai_key_hint": openai_key_hint(),  # キーそのものは返さない
                     "openai_method": openai_auth(), "chatgpt": chatgpt.status()},  # ChatGPT はログインの有無と隠したメールだけ
            "price_pages": {m: price_page(m) for m in available_models()},
            "allow_all": self.approvals.all_allowed,
            "root_name": self.root.name,
            "folder": self.folder_name(),
            "folders": self.folders(),
            "project": self.project_view(),
            "projects": self.projects_view(),
            "mcp": self.mcp.view(),
            "memory": self.memory_view(),
            "version": __version__,
        }


class Handler(BaseHTTPRequestHandler):
    server: "RudinexServer"

    def log_message(self, format, *args):  # アクセスのたびにログを出さない
        pass

    # ── 共通の確認 ──

    answered = False  # 返事を送り始めたか

    def send_response(self, *args) -> None:
        self.answered = True
        super().send_response(*args)

    def _answer(self, handle) -> None:
        """要求を処理する。想定外のエラーでも、返事はする（返事をせずに切ると、画面は「つながらない」と取り違える）。"""
        self.answered = False
        try:
            handle()
        except ConnectionError:
            pass  # 画面が閉じられた
        except Exception as e:
            if self.answered:
                raise
            text = t(f"Rudinex の中でエラーが起きました（{type(e).__name__}: {e}）",
                     f"An error occurred inside Rudinex ({type(e).__name__}: {e})")
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, redact(sendable(text))[0].encode())

    def do_GET(self) -> None:
        self._answer(self._get)

    def do_POST(self) -> None:
        self._answer(self._post)

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in self.server.allowed_hosts

    def _token_ok(self, token: str | None) -> bool:
        # バイト列で比べる（文字列のままだと、英数字以外が来たときに compare_digest がエラーになる）
        return token is not None and hmac.compare_digest(token.encode(), self.server.token.encode())

    def _send(self, status: int, body: bytes = b"", content_type: str = "text/plain; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: dict, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False, default=str).encode(), "application/json; charset=utf-8")

    def _body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            return data if isinstance(data, dict) else None
        except (ValueError, json.JSONDecodeError):
            return None

    # ── GET ──

    def _get(self) -> None:
        if not self._host_ok():
            return self._send(HTTPStatus.FORBIDDEN, t("Host が正しくありません", "Bad Host header").encode())
        url = urlparse(self.path)
        session = self.server.session
        if url.path == "/":
            return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if url.path.startswith("/img/"):
            return self._image(url.path[len("/img/"):])
        if url.path == "/auth/callback":
            return self._callback(url.query)
        if url.path == "/events":
            # EventSource は独自ヘッダーを付けられないので、SSE だけはトークンをクエリで受け取る
            if not self._token_ok(parse_qs(url.query).get("token", [None])[0]):
                return self._send(HTTPStatus.FORBIDDEN, forbidden_text())
            return self._events()
        if url.path == "/state":
            if not self._token_ok(self.headers.get("X-Rudinex-Token")):
                return self._send(HTTPStatus.FORBIDDEN, forbidden_text())
            return self._json(session.state())
        if url.path == "/mcp":
            if not self._token_ok(self.headers.get("X-Rudinex-Token")):
                return self._send(HTTPStatus.FORBIDDEN, forbidden_text())
            return self._json({"servers": session.mcp.detail()})
        if url.path == "/memory":
            if not self._token_ok(self.headers.get("X-Rudinex-Token")):
                return self._send(HTTPStatus.FORBIDDEN, forbidden_text())
            return self._json(memory.view(limits.get(session.settings, "memory_chars")))
        if url.path.startswith("/parts/"):
            if not self._token_ok(self.headers.get("X-Rudinex-Token")):
                return self._send(HTTPStatus.FORBIDDEN, forbidden_text())
            return self._parts_list(url.path[len("/parts/"):])
        self._send(HTTPStatus.NOT_FOUND)

    def _memory(self, path: str, body: dict) -> None:
        """人が業務日誌を保存する（/memory）か、Rudinex の外で変わった中身を確かめて使う（/memory/accept）。"""
        text, sha = body.get("text"), body.get("sha256")
        if not isinstance(sha, str) or (path == "/memory" and not isinstance(text, str)):
            return self._send(HTTPStatus.BAD_REQUEST, t("text と sha256 は文字で送ってください", "Send text and sha256 as strings").encode())
        try:
            memory.save(text, sha) if path == "/memory" else memory.accept(sha)
        except memory.Stale as e:
            return self._send(HTTPStatus.CONFLICT, str(e).encode())
        except memory.JournalError as e:
            return self._send(HTTPStatus.BAD_REQUEST, str(e).encode())
        return self._json({"ok": True})

    def _parts_list(self, kind: str) -> None:
        """部品の一覧と中身。workspace の直下から読む（作業フォルダを変えても同じものを使う）。"""
        root, outside = self.server.session.root, self.server.session.mcp
        if kind == "skills":
            skills = load_skills(root).values()
            items = [{k: s[k] for k in ("name", "description", "body", "icon", "files", "legacy")} for s in skills]
            return self._json({"items": items, "icons": icon_names()})
        if kind == "agents":
            subs = sub_tools(root) + outside.declarations()
            known, models = [d["name"] for d in subs], available_models()
            every = [d["name"] for d in DECLARATIONS if d["name"] not in PARENT_ONLY] + list(custom_tools(root)) + outside.names()  # オフのものも含む
            items = []
            for name, a in load_agents(root).items():
                mapped, unknown = map_tools(a["tools"], known)
                off = [t for t in unknown if map_tools([t], every)[0]]  # 道具はあるが、オフになっている
                items.append({
                    "name": name, **{k: a[k] for k in ("description", "body", "icon", "tools", "model")},
                    "mapped": mapped if a["tools"] else known,  # 実際に渡す道具（tools: がなければ、すべて）
                    "unknown_tools": [t for t in unknown if t not in off],  # Rudinex にない道具（使わない）
                    "off_tools": off,  # ［ツール］でオフにした道具（使わない）
                    # 名前ごとの読み替え（Read → read_file、Grep → None）。画面が、もとの名前のまま保存できるように
                    "tool_map": {t: (map_tools([t], known)[0] or [None])[0] for t in a["tools"]},
                    "model_ok": not a["model"] or a["model"] in models,  # 選べないモデルなら、親と同じモデルで動く
                })
            tools = [{"name": d["name"], "description": d["description"]} for d in subs]
            return self._json({"items": items, "icons": icon_names(), "tools": tools, "models": models})
        if kind == "tools":
            return self._json({"items": self._tool_items(root) + self._mcp_items(outside), "icons": icon_names()})
        return self._send(HTTPStatus.NOT_FOUND)

    @staticmethod
    def _tool_items(root: Path) -> list[dict]:
        """最初からある道具（変えた説明とオン・オフ）と、新しい道具。declaration は AI に届く説明書。"""
        overrides, items = load_builtin(root), []
        for d in DECLARATIONS:
            change = overrides.get(d["name"], {})
            items.append({
                "name": d["name"], "kind": "builtin",
                "description": change.get("description", ""), "default_description": d["description"],  # 空なら元の説明
                "enabled": change.get("enabled", True),
                "parameters": {k: v["description"] for k, v in d["parameters"]["properties"].items()},
                "command": "", "icon": BUILTIN_ICONS.get(d["name"], DEFAULT_TOOL_ICON),
                "declaration": {**d, "description": change.get("description", d["description"])},
            })
        for name, t in custom_tools(root).items():
            items.append({
                "name": name, "kind": "custom", "description": t["description"], "default_description": "", "enabled": True,
                "parameters": t["parameters"], "command": t["command"], "icon": t["icon"], "declaration": custom_declaration(name, t),
            })
        return items

    @staticmethod
    def _mcp_items(servers: mcp_servers.Servers) -> list[dict]:
        """いま AI に渡している、外のサーバー（MCP）の道具。見るだけで、変えるのは部屋の MCP から。"""
        return [{"name": d["name"], "kind": "mcp", "description": "", "default_description": "", "enabled": True, "parameters": {}, "command": "",
                 "icon": MCP_ICON, "declaration": d, **(servers.owner(d["name"]) or {})} for d in servers.declarations()]

    def _image(self, name: str) -> None:
        try:
            path = resolve_in_workspace(WEB / "img", name)  # 作業場の外に出さない仕組みを、画像フォルダにも使う
        except SandboxError:
            return self._send(HTTPStatus.NOT_FOUND)
        if not path.is_file():
            return self._send(HTTPStatus.NOT_FOUND)
        self._send(200, path.read_bytes(), CONTENT_TYPES.get(path.suffix, "application/octet-stream"))

    def _events(self) -> None:
        """SSE：つながっている間、知らせを「data: …」の行で流し続ける。"""
        q: queue.Queue = queue.Queue()
        session = self.server.session
        session.subscribe(q)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                try:
                    message = q.get(timeout=15)
                    self.wfile.write(f"data: {message}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")  # つながっているかの確認
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # 画面が閉じられた
        finally:
            session.unsubscribe(q)

    # ── POST ──

    def _post(self) -> None:
        if not self._host_ok():
            return self._send(HTTPStatus.FORBIDDEN, t("Host が正しくありません", "Bad Host header").encode())
        if not self._token_ok(self.headers.get("X-Rudinex-Token")):
            return self._send(HTTPStatus.FORBIDDEN, forbidden_text())
        body = self._body()
        if body is None:
            return self._send(HTTPStatus.BAD_REQUEST, t("JSON が読めません", "Cannot read the JSON").encode())
        session = self.server.session
        path = urlparse(self.path).path

        if path == "/chat":
            text = str(body.get("text", "")).strip()
            if not text:
                return self._send(HTTPStatus.BAD_REQUEST, t("指示が空です", "The request is empty").encode())
            if session.outside and not folders.still(session.workspace, root=session.root) and os.path.isdir(session.workspace):
                return self._send(HTTPStatus.CONFLICT, t("作業フォルダが、選んだときと変わりました（リンクに変わったなど）。作業フォルダを選び直してください",
                                                         "The work folder has changed since you chose it (for example, it became a link). Choose the work folder again").encode())
            if not os.path.isdir(session.workspace):  # 消された、外付けのディスクが外れた（書き込みで、空のフォルダを作り直さないように）
                return self._send(HTTPStatus.CONFLICT, t("作業フォルダが見つかりません。消されたか、ディスクが外れているかもしれません。作業フォルダを選び直してください",
                                                         "The work folder was not found. It may have been deleted, or its disk may be disconnected. Choose the work folder again").encode())
            if not session.start(text):
                return self._send(HTTPStatus.CONFLICT, t("まだ前の指示を実行中です", "The previous request is still running").encode())
            return self._json({"ok": True})
        if path == "/approve":
            session.approvals.answer(str(body.get("id", "")), bool(body.get("ok")))
            return self._json({"ok": True})
        if path == "/stop":
            session.stop.set()
            session.approvals.cancel_all()  # 承認待ちは「拒否」で解く
            return self._json({"ok": True})
        if path == "/reset":
            if not session.begin():
                return self._send(HTTPStatus.CONFLICT, t("実行中はリセットできません", "Cannot reset while running").encode())
            try:
                session.reset()
            finally:
                session.running = False
            return self._json({"ok": True})
        if path == "/compact":
            status = session.start_compact()
            if status == HTTPStatus.CONFLICT:
                return self._send(status, t("AI が動いている間は、縮められません", "You cannot compact the conversation while the AI is running").encode())
            if status == HTTPStatus.BAD_REQUEST:
                return self._send(status, t("縮める会話がありません", "There is no conversation to compact").encode())
            return self._json({"ok": True})
        if path in ("/memory", "/memory/accept"):  # AI が動いている間も受け付ける（効くのは次の指示から）
            return self._memory(path, body)
        if path == "/settings":
            return self._settings(body)
        if path == "/allow_all":
            on = bool(body.get("on"))
            session.approvals.allow_all(on)
            session.emit("allow_all", {"agent": "main", "on": on})
            return self._json({"ok": True})
        if path == "/folder":
            return self._project_folder(body) if "project" in body else self._folder(body)
        if path == "/folder/look":
            return self._look(body)
        if path in ("/folder/pick", "/folder/rules", "/folder/forget"):
            if session.running:
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、作業フォルダを変えられません",
                                                         "You cannot change the work folder while the AI is running").encode())
            return {"/folder/pick": self._pick, "/folder/rules": self._rules, "/folder/forget": self._forget}[path](body)
        if path in ("/chatgpt/login", "/chatgpt/logout"):
            if session.running:
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、つなぎ方を変えられません",
                                                         "You cannot change the connection while the AI is running").encode())
            if path == "/chatgpt/login":
                return self._json({"url": chatgpt.start_login(self.server.server_address[1])})
            chatgpt.logout()
            save_env(self.server.env_path, RUDINEX_OPENAI_AUTH="api_key")
            session.fit_model()
            return self._json({"ok": True})
        if path == "/open":
            return self._open(body)
        if path.startswith("/parts/"):
            return self._parts_save(path[len("/parts/"):], body)
        if path.startswith("/mcp/"):
            return self._mcp(path[len("/mcp/"):], body)
        self._send(HTTPStatus.NOT_FOUND)

    # ── 外のサーバー（MCP） ──

    def _mcp_config(self, body: dict) -> dict:
        if body.get("sample") is True:
            return {"name": "sample", "type": "stdio", "command": mcp.sample_command(), "env": {}}
        fields = [body.get(k, "") for k in ("text", "name", "keys")]
        if not all(isinstance(v, str) for v in fields):
            raise mcp_servers.SetupError(t("設定、名前、渡すキーは、文字で送ってください。", "Send the settings, name and keys as strings."))
        return mcp_servers.parse(*fields)

    def _mcp(self, action: str, body: dict) -> None:
        """外のサーバーを確かめる・足す・つなぐ・切る・外す、渡す道具を選ぶ。変えるものは、AI が動いている間は断る。"""
        session = self.server.session
        actions = {"look": None, "add": self._mcp_add, "on": self._mcp_on, "last": lambda s, b: s.connect_last(),
                   "remove": lambda s, b: s.remove(str(b.get("name", ""))), "tools": self._mcp_tools}
        if action not in actions:
            return self._send(HTTPStatus.NOT_FOUND)
        try:
            if action == "look":  # 見るだけ。何も変えない
                return self._json(mcp_servers.look(self._mcp_config(body), writable=session.writable(), port=session.port))
            if not session.begin():
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、MCP のサーバーと道具を変えられません",
                                                         "You cannot change MCP servers or tools while the AI is running").encode())
            try:
                actions[action](session.mcp, body)
            finally:
                session.running = False
        except mcp_servers.SetupError as e:
            return self._send(HTTPStatus.BAD_REQUEST, str(e).encode())
        except OSError as e:
            return self._send(HTTPStatus.INTERNAL_SERVER_ERROR, t(f"保存できませんでした（{e.strerror or type(e).__name__}）",
                                                                  f"Could not save ({e.strerror or type(e).__name__})").encode())
        return self._json({"ok": True})

    def _mcp_add(self, servers: mcp_servers.Servers, body: dict) -> None:
        servers.add(self._mcp_config(body), str(body.get("sha256", "")))

    @staticmethod
    def _mcp_on(servers: mcp_servers.Servers, body: dict) -> None:
        if not isinstance(body.get("on"), bool):
            raise mcp_servers.SetupError(t("つなぐか、切るかを送ってください。", "Send whether to connect or disconnect."))
        (servers.connect if body["on"] else servers.disconnect)(str(body.get("name", "")))

    @staticmethod
    def _mcp_tools(servers: mcp_servers.Servers, body: dict) -> None:
        tools = body.get("tools")
        if not isinstance(tools, dict) or not all(isinstance(v, str) for v in tools.values()):
            raise mcp_servers.SetupError(t("渡す道具を、名前と SHA-256 で送ってください。", "Send the tools to hand over, by name and SHA-256."))
        servers.choose(str(body.get("name", "")), tools)

    def _parts_save(self, path: str, body: dict) -> None:
        """部品を作る・書き換える（skills、agents）、消す（skills/delete、agents/delete）。

        AI が動いている間も受け付ける。効くのは次の指示から（システムプロンプトは指示ごとに組み立て直すため）。
        """
        session = self.server.session
        bad = lambda text: self._send(HTTPStatus.BAD_REQUEST, text.encode())  # noqa: E731
        kind, _, action = path.partition("/")
        if kind not in PART_FOLDERS or action not in ("", "delete"):
            return self._send(HTTPStatus.NOT_FOUND)
        create = bool(body.get("create"))
        builtin_names = [d["name"] for d in DECLARATIONS]
        try:
            if action == "delete":
                name = str(body.get("name", ""))
                if kind == "tools" and name in builtin_names:
                    return bad(t("最初からある道具は消せません（オフにはできます）", "Built-in tools cannot be deleted (you can turn them off)"))
                {"skills": delete_skill, "agents": delete_agent, "tools": delete_custom_tool}[kind](session.root, name)
            else:
                fields = {k: body.get(k, "") for k in ("name", "description", "body", "icon")}
                if not all(isinstance(v, str) for v in fields.values()):
                    return bad(t("名前、説明、本文、アイコンは文字で送ってください", "Send the name, description, body and icon as strings"))
                if fields["icon"] and fields["icon"] not in icon_names():
                    return bad(t("そのアイコンは選べません", "That icon is not available"))
                if kind == "skills":
                    save_skill(session.root, **fields, create=create)
                elif kind == "tools" and body.get("kind") == "builtin":
                    if not isinstance(body.get("enabled", True), bool):
                        return bad(t("オンかオフ（true か false）で送ってください", "Send on or off (true or false)"))
                    save_builtin(session.root, name=fields["name"], description=fields["description"],
                                 enabled=body.get("enabled", True), builtin_names=builtin_names)
                elif kind == "tools":
                    save_custom_tool(session.root, name=fields["name"], description=fields["description"],
                                     parameters=body.get("parameters", {}), command=body.get("command", ""), icon=fields["icon"],
                                     create=create, reserved=builtin_names)
                else:
                    tools, model = body.get("tools", []), body.get("model", "")
                    if not isinstance(tools, list) or not all(isinstance(t, str) and TOOL_NAME.fullmatch(t) and t.strip() == t for t in tools):
                        return bad(t("道具は、名前のリストで送ってください（名前にカンマや改行は使えません）",
                                     "Send tools as a list of names (names cannot contain commas or line breaks)"))
                    if not isinstance(model, str) or (model and not MODEL_NAME.fullmatch(model)):
                        return bad(t("そのモデルの名前は使えません", "That model name cannot be used"))
                    save_agent(session.root, **fields, tools=tools, model=model, create=create)
        except PartError as e:
            return self._send(e.status, e.message.encode())
        except OSError as e:
            return self._send(HTTPStatus.INTERNAL_SERVER_ERROR, t(f"保存できませんでした（{e.strerror or e}）",
                                                                  f"Could not save ({e.strerror or e})").encode())
        session.emit("parts_changed", {"agent": "main", "kind": kind})
        return self._json({"ok": True})

    def _folder(self, body: dict) -> None:
        """作業フォルダを変える。name が空なら workspace そのもの。create なら新しく作る。"""
        session = self.server.session
        bad = lambda text: self._send(HTTPStatus.BAD_REQUEST, text.encode())  # noqa: E731
        if session.running:
            return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、作業フォルダを変えられません",
                                                     "You cannot change the work folder while the AI is running").encode())
        name = str(body.get("name") or "").strip()
        target = session.root
        if name:
            if not FOLDER_NAME.fullmatch(name) or name.casefold() in PART_FOLDERS:  # casefold：toolſ も tools とみなす
                return bad(t("フォルダの名前に使えるのは、文字と数字と「-」「_」と空白です（50文字まで）",
                             "A folder name may use letters, digits, \"-\", \"_\" and spaces (up to 50 characters)"))
            try:
                target = resolve_in_workspace(session.root, name)  # リンクで外を指していたら、ここで弾く
            except SandboxError:
                return bad(t("そのフォルダは選べません", "That folder cannot be chosen"))
            if target.parent != session.root.resolve():
                return bad(t("そのフォルダは選べません", "That folder cannot be chosen"))
            if body.get("create"):
                try:
                    target.mkdir(exist_ok=True)
                except OSError:
                    return bad(t("そのフォルダを作れませんでした（同じ名前のファイルがあるかもしれません）",
                                 "Could not create that folder (a file with the same name may exist)"))
            elif not target.is_dir():
                return bad(t("そのフォルダはありません", "That folder does not exist"))
            target = session.root / folders.real(target).name  # ディスク上の表記にそろえる（Weather と打っても、weather の会話に）
        return self._switch(target)

    def _switch(self, target: Path) -> None:
        """作業フォルダを変えて、答えを返す。前のフォルダのファイルはもう触れないので、会話もそのフォルダのものに切り替わる。"""
        session = self.server.session
        if target != session.workspace:
            try:
                session.switch(target)
            except BusyError:
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、作業フォルダを変えられません",
                                                         "You cannot change the work folder while the AI is running").encode())
            except OSError as e:
                text = t(f"保存できないので、作業フォルダを変えませんでした（{e.strerror or type(e).__name__}）",
                         f"Could not save, so the work folder was not changed ({e.strerror or type(e).__name__})")
                return self._send(HTTPStatus.INTERNAL_SERVER_ERROR, text.encode())
        return self._json({"ok": True, "folder": session.folder_name()})

    # ── 手元のプロジェクト（workspace の外のフォルダ） ──

    def _checked(self, path) -> Path | None:
        """選んでよいフォルダなら、その場所。だめなら、理由を返して None。"""
        try:
            return folders.check(path if isinstance(path, str) else "", root=self.server.session.root)
        except folders.FolderError as e:
            self._send(HTTPStatus.BAD_REQUEST, str(e).encode())
            return None

    def _look(self, body: dict) -> None:
        """選ぶ前に、中身を見せる（何も変えない）。"""
        path = self._checked(body.get("path"))
        if path is None:
            return None
        known = any(p["path"] == str(path) for p in folders.projects())
        return self._json({"path": str(path), "name": path.name, "git": folders.has_git(path), "known": known, "agents_md": folders.rules(path)})

    def _project_folder(self, body: dict) -> None:
        """手元のプロジェクトを作業フォルダにする。初めてなら、人が確かめた印（confirm）と、AGENTS.md に従わせるかが要る。"""
        session = self.server.session
        if session.running:
            return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、作業フォルダを変えられません",
                                                     "You cannot change the work folder while the AI is running").encode())
        path = self._checked(body.get("project"))
        if path is None:
            return None
        if body.get("confirm") is not True and not any(p["path"] == str(path) for p in folders.projects()):
            return self._send(HTTPStatus.BAD_REQUEST, t("初めてのフォルダは、確かめてから選んでください", "Check a new folder before choosing it").encode())
        rules = folders.rules(path)
        if rules and not rules["error"] and (rules["decided"] is None or "agents_md" in body):
            if not self._decide(path, rules, body.get("agents_md")):
                return None
            if path == session.workspace:  # フォルダは変わらないので、決めたことだけを画面に知らせる
                session.emit("folder", {"agent": "main"})
        return self._switch(path)

    def _decide(self, path: Path, rules: dict | None, decision) -> bool:
        """AGENTS.md に従わせるかを覚える。人が見た中身（SHA-256）と、いまの中身がちがえば断る。"""
        decision = decision if isinstance(decision, dict) else {}
        if not rules or not rules["sha256"] or decision.get("sha256") != rules["sha256"]:
            self._send(HTTPStatus.CONFLICT, t("AGENTS.md が変わったか、まだ決めていません。中身を見て、決めてください",
                                              "AGENTS.md has changed, or you have not decided yet. Read it, then decide").encode())
            return False
        if not isinstance(decision.get("use"), bool):
            self._send(HTTPStatus.BAD_REQUEST, t("AGENTS.md に従わせるかを、選んでください", "Choose whether the AI should follow AGENTS.md").encode())
            return False
        try:
            folders.remember(path)
            folders.decide(path, rules["sha256"], decision["use"])
        except OSError as e:
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, t(f"保存できませんでした（{e.strerror or type(e).__name__}）",
                                                           f"Could not save ({e.strerror or type(e).__name__})").encode())
            return False
        return True

    def _rules(self, body: dict) -> None:
        """いまの手元のプロジェクトの AGENTS.md に、従わせるかを決め直す。"""
        session = self.server.session
        if not session.outside:
            return self._send(HTTPStatus.BAD_REQUEST, t("手元のプロジェクトを選んでいるときだけ、決められます",
                                                        "You can decide this only while a local project is chosen").encode())
        if not folders.still(session.workspace, root=session.root):
            return self._send(HTTPStatus.CONFLICT, t("作業フォルダが、見つからないか、選んだときと変わりました。選び直してください",
                                                     "The work folder is missing or has changed since you chose it. Choose it again").encode())
        if not self._decide(session.workspace, folders.rules(session.workspace), body):
            return None
        session.emit("folder", {"agent": "main"})  # ほかのタブのドアの説明も、描き直す
        return self._json({"ok": True})

    def _forget(self, body: dict) -> None:
        """一覧から外す。いまのフォルダなら workspace に戻る。会話のファイルは残す（もう一度選べば、続きから話せる）。"""
        session, path = self.server.session, body.get("project")
        if not isinstance(path, str):
            return self._send(HTTPStatus.BAD_REQUEST, t("どのフォルダかが分かりません", "Unknown folder").encode())
        try:
            if session.outside and str(session.workspace) == path:
                session.switch(session.root)
            folders.forget(path)
        except BusyError:
            return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、作業フォルダを変えられません",
                                                     "You cannot change the work folder while the AI is running").encode())
        except OSError as e:
            return self._send(HTTPStatus.INTERNAL_SERVER_ERROR, t(f"保存できませんでした（{e.strerror or type(e).__name__}）",
                                                                  f"Could not save ({e.strerror or type(e).__name__})").encode())
        session.emit("folder", {"agent": "main"})
        return self._json({"ok": True})

    def _pick(self, body: dict) -> None:
        """OS の、フォルダを選ぶ窓を開き、選ぶまで待つ。窓は1つだけ。"""
        if not self.server.pick_lock.acquire(blocking=False):
            return self._send(HTTPStatus.CONFLICT, t("フォルダを選ぶ窓が、もう開いています（ほかの窓の後ろかもしれません）",
                                                     "The folder picker is already open (it may be behind another window)").encode())
        try:
            path = folders.pick()
        except folders.PickUnavailable:
            return self._send(HTTPStatus.NOT_IMPLEMENTED, t("この PC では、フォルダを選ぶ窓を出せません。場所（パス）を貼ってください",
                                                            "This PC cannot show a folder picker. Paste the path instead").encode())
        finally:
            self.server.pick_lock.release()
        return self._json({"path": str(path)} if path else {"cancelled": True})

    def _open(self, body: dict) -> None:
        """作業フォルダか、その中のファイルを OS で開く。"""
        session = self.server.session
        path = body.get("path")
        try:
            if not path:
                target, reveal = session.workspace, session.outside  # 手元のプロジェクトは、開かずに場所だけを見せる
            else:
                target = resolve_in_workspace(session.workspace, str(path))
                if not target.exists():
                    return self._send(HTTPStatus.NOT_FOUND, t("ファイルが見つかりません。消されたか、名前が変わったのかもしれません",
                                                              "File not found. It may have been deleted or renamed").encode())
                reveal = not (target.is_file() and target.suffix.lower() in (".html", ".htm"))
            open_in_os(target, reveal)
        except SandboxError:
            return self._send(HTTPStatus.BAD_REQUEST, t("作業フォルダの外は開けません", "Cannot open anything outside the work folder").encode())
        except (OSError, subprocess.SubprocessError):
            return self._send(HTTPStatus.INTERNAL_SERVER_ERROR, t("開けませんでした", "Could not open it").encode())
        return self._json({"ok": True})

    def _callback(self, query: str) -> None:
        """ChatGPT のログインから、ブラウザが戻ってきたところ。結果を小さなページで見せ、Rudinex の画面にも知らせる。"""
        result = chatgpt.finish_login({k: v[0] for k, v in parse_qs(query).items()})
        if result["ok"] and result["plan"]:  # ログインしたら、そのまま ChatGPT のプランで動かす（API キーを保存したときと同じ）
            save_env(self.server.env_path, RUDINEX_OPENAI_AUTH="chatgpt")
            self.server.session.fit_model()
        if result["message"] != chatgpt.NOT_OURS:  # 合わない戻り（タブの読み込み直しなど）で、画面の知らせを上書きしない
            self.server.session.emit("chatgpt_login", {"agent": "main", **result})
        self._send(200, CALLBACK_PAGE.format(lang=t("ja", "en"), message=html.escape(result["message"])).encode(), "text/html; charset=utf-8")

    def _settings(self, body: dict) -> None:
        """設定を変える。先に全部を確かめてから変える（途中まで変わった状態を残さない）。"""
        session, env_path = self.server.session, self.server.env_path
        bad = lambda text: self._send(HTTPStatus.BAD_REQUEST, text.encode())  # noqa: E731
        if "model" in body and body["model"] not in available_models():  # 決めたモデル以外は受け付けない
            return bad(t("そのモデルは選べません", "That model is not available"))
        lang, key, auth, openai_key = body.get("lang"), body.get("api_key"), body.get("auth"), body.get("openai_key")
        openai_method = body.get("openai_auth")
        project = body.get("project")
        if lang is not None and lang not in LANGS:
            return bad(t("その言語は選べません", "That language is not available"))
        new_limits = None
        if "limits" in body:
            if session.running:  # 動いている途中で変わると、どこから効いたのかが分からなくなる
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、上限を変えられません",
                                                         "You cannot change the limits while the AI is running").encode())
            try:
                new_limits = limits.check(body["limits"])
            except ValueError as e:
                return bad(str(e))
        if key is not None or auth is not None:
            if session.running:
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、つなぎ方を変えられません",
                                                         "You cannot change the connection while the AI is running").encode())
            if key is not None:
                key = key.strip() if isinstance(key, str) else ""
                if not API_KEY_FORM.fullmatch(key):
                    return bad(t("API キーの形が正しくありません。コピーし直して、もう一度貼り付けてください",
                                 "That does not look like an API key. Copy it again and paste it once more"))
            if auth not in (None, "vertex", "api_key"):
                return bad(t("そのつなぎ方は選べません", "That connection is not available"))
            if auth == "api_key" and key is None and not os.getenv("GEMINI_API_KEY"):
                return bad(t("先に API キーを入れてください", "Enter an API key first"))
        if project is not None:
            if session.running:
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、つなぎ方を変えられません",
                                                         "You cannot change the connection while the AI is running").encode())
            project = project.strip() if isinstance(project, str) else ""
            if project == PLACEHOLDER_PROJECT:
                return bad(t("それは見本のプロジェクト ID です。Google Cloud のコンソールで、自分のプロジェクトの ID を確かめてください",
                             "That is the sample project ID. Check your own project ID in the Google Cloud console"))
            if not PROJECT_FORM.fullmatch(project):
                return bad(t("プロジェクト ID の形が正しくありません。小文字の英字で始まる 6〜30 文字（小文字、数字、-）です。名前ではなく ID を入れてください",
                             "That does not look like a project ID. It is 6 to 30 characters (lowercase letters, digits, -) and starts with a lowercase letter. Enter the ID, not the name"))
        if openai_method is not None:
            if session.running:
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、つなぎ方を変えられません",
                                                         "You cannot change the connection while the AI is running").encode())
            if openai_method not in OPENAI_AUTHS:
                return bad(t("そのつなぎ方は選べません", "That connection is not available"))
            if openai_method == "chatgpt" and not chatgpt.status()["plan"]:
                return bad(t("先に Continue with ChatGPT でログインしてください", "Log in with Continue with ChatGPT first"))
        if openai_key is not None:
            if session.running:
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、キーを変えられません",
                                                         "You cannot change the key while the AI is running").encode())
            openai_key = openai_key.strip() if isinstance(openai_key, str) else ""
            if not API_KEY_FORM.fullmatch(openai_key):
                return bad(t("API キーの形が正しくありません。コピーし直して、もう一度貼り付けてください",
                             "That does not look like an API key. Copy it again and paste it once more"))

        if "model" in body:
            session.settings["model"] = body["model"]
        if "confirm_write" in body:
            session.settings["confirm_write"] = bool(body["confirm_write"])
        if lang is not None:
            session.settings["lang"] = lang
            save_env(env_path, RUDINEX_LANG=lang)
        if openai_key is not None:  # キーを入れたら、そのキーで動かす（Gemini のキーと同じ）
            save_env(env_path, OPENAI_API_KEY=openai_key, RUDINEX_OPENAI_AUTH=openai_method or "api_key")
            session.fit_model()
        if openai_method is not None:
            save_env(env_path, RUDINEX_OPENAI_AUTH=openai_method)
            session.fit_model()
        if new_limits:
            session.settings["limits"] = {**session.settings["limits"], **new_limits}
            save_env(env_path, **{limits.LIMITS[name].env: str(value) for name, value in new_limits.items()})
        if key is not None:  # キーを入れたら、そのキーで動かす
            save_env(env_path, GEMINI_API_KEY=key, GOOGLE_GENAI_USE_VERTEXAI="false")
            reset_client()
        elif project is not None:  # プロジェクト ID を入れたら、方式A で動かす
            save_env(env_path, GOOGLE_CLOUD_PROJECT=project, GOOGLE_GENAI_USE_VERTEXAI="true")
            reset_client()
        elif auth is not None:
            save_env(env_path, GOOGLE_GENAI_USE_VERTEXAI="true" if auth == "vertex" else "false")
            reset_client()
        return self._json({"ok": True, "settings": session.settings})
        self._send(HTTPStatus.NOT_FOUND)


WINDOWS = os.name == "nt"


class RudinexServer(ThreadingHTTPServer):
    request_queue_size = 128  # つながるのを待つ列の長さ。既定の 5 だと、画面が絵をまとめて読むときにあふれて、絵が欠ける
    daemon_threads = True  # 終了するときに、SSE のスレッドを待たない

    def __init__(self, port: int, workspace: Path, token: str, env_path: Path | None = None):
        # 起動し直したとき、すぐに同じポートを使うための設定。Windows では、動いている Rudinex と同じポートにも重ねて入れてしまうので、使わない
        self.allow_reuse_address = not WINDOWS
        super().__init__(("127.0.0.1", port), Handler)
        self.token = token
        self.pick_lock = threading.Lock()  # フォルダを選ぶ窓を、2つ開かない
        self.env_path = env_path  # 設定を書き込む .env（None なら、起動している間だけ変える）
        self.session = Session(workspace)
        real_port = self.server_address[1]
        self.session.port = real_port
        self.allowed_hosts = {f"127.0.0.1:{real_port}", f"localhost:{real_port}"}


    def server_close(self) -> None:
        """終わるとき。動いているコマンドと、外のサーバーのプログラムも止める（ポートが使えなかったときは、まだ session がない）。"""
        if session := getattr(self, "session", None):
            session.stop.set()  # 次のコマンドを始めないように、先に合図する
            stop_commands()
            session.mcp.close()
        super().server_close()


def make_server(port: int, workspace: Path, token: str, env_path: Path | None = None) -> RudinexServer:
    return RudinexServer(port, workspace, token, env_path)


def main(argv: list[str] | None = None) -> None:
    home = home_dir()
    env_path = home / ".env"
    load_env(env_path)

    parser = argparse.ArgumentParser(prog="rudinex", description=both("教育用 AI コーディングエージェント Rudinex",
                                                                      "Rudinex, an AI coding agent for learning"))
    port = (os.getenv("RUDINEX_PORT") or "8765").strip()
    if not (port.isascii() and port.isdigit() and int(port) <= 65535):
        raise SystemExit(both(f".env の RUDINEX_PORT（今は {port}）を、8766 のような 65535 までの数に直してください。",
                              f"Set RUDINEX_PORT in .env (now {port}) to a number up to 65535, such as 8766."))
    parser.add_argument("--port", type=int, default=int(port),
                        help=both("待ち受けるポート（既定は .env の RUDINEX_PORT。なければ 8765）",
                                  "port to listen on (default: RUDINEX_PORT in .env, or 8765)"))
    parser.add_argument("--no-browser", action="store_true", help=both("ブラウザを自動で開かない", "do not open the browser automatically"))
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        raise SystemExit(both(f"ポート {args.port} は使えません。--port 8766 のように、65535 までの数にしてください。",
                              f"Port {args.port} cannot be used. Use a number up to 65535, such as --port 8766."))
    workspace = home / "workspace"
    workspace.mkdir(exist_ok=True)
    token = secrets.token_urlsafe(16)
    try:
        server = make_server(args.port, workspace, token, env_path)
    except OSError:
        raise SystemExit(both(f"ポート {args.port} はほかのプログラムが使っています。--port 8766 のように別の番号で起動してください。",
                              f"Port {args.port} is used by another program. Start with another number, such as --port 8766."))

    url = f"http://127.0.0.1:{server.server_address[1]}/?token={token}"
    print(both(f"Rudinex {__version__} を起動しました（モデル: {model_name()}）", f"Started Rudinex {__version__} (model: {model_name()})"))
    print(both("作業場", "Workspace") + f": {workspace}")
    print(both("画面", "Screen") + f": {url}")
    print(both("終了するには Ctrl+C を押してください。", "Press Ctrl+C to stop."))
    if not args.no_browser:
        webbrowser.open(url)
    for name in ("SIGTERM", "SIGHUP"):  # 止められたとき、ターミナルが閉じられたときも、下の finally を通す
        if hasattr(signal, name) and signal.getsignal(getattr(signal, name)) != signal.SIG_IGN:  # nohup で無視しているものは、そのまま
            signal.signal(getattr(signal, name), lambda *_: sys.exit(0))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n" + both("終了します。", "Stopping."))
    finally:
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):  # 待ちきれずにもう一度押されても、外のサーバーのプログラムを止め終える
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_IGN)
        server.server_close()
