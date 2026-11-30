"""MCP の通信：外の道具のサーバーと、JSON-RPC でやりとりする。

MCP（Model Context Protocol）は、ほかの人が作った道具を AI につなぐための決まりです。
やりとりは、どれも1つの JSON です。たとえば、道具を呼ぶときは、こう送ります。

  {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "dice", "arguments": {"count": 2}}}

運び方は2通りあります。
  Stdio … この PC でプログラムを起動し、標準入力に1行1つの JSON を書き、標準出力から読む
  Http  … ネットのサーバーに、1つの要求を1つの POST で送る（答えは JSON か、Server-Sent Events）

版も2通りあります（2026-07-28 に、作りが大きく変わりました）。
  新しい版 … 要求の1つ1つに、版を書いて送る
  古い版   … はじめに initialize であいさつをして、そのあと要求を送る
Client が、server/discover に答えるかどうかで見分けます（仕様の「Backward Compatibility」のとおり）。

ここでは、道具の一覧を取ることと、道具を呼ぶことだけをします。
どのサーバーにつなぐか、どの道具を AI に渡すかは mcp_servers.py、人の承認は tools.py と safety.py にあります。
"""

import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from rudinex import __version__

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # 知っている古い版（新しい順）
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "rudinex", "version": __version__},
    "io.modelcontextprotocol/clientCapabilities": {},  # 途中で人に聞く、などの機能は持たない
}
MAX_BYTES = 8_000_000  # 1つの答えの大きさ
MAX_PAGES = 20
MAX_STATE = 3  # 「続きがある」と言われて送り直す回数
DISCOVER_SECONDS = 10
INITIALIZE_SECONDS = 50
CLOSE_SECONDS = 2
# 起動するプログラムに渡す環境変数。Rudinex のキーを渡さないように、決まった名前だけにする
ENV_NAMES = (("APPDATA", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE", "PROGRAMDATA",
              "PROGRAMFILES", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "USERNAME", "USERPROFILE") if os.name == "nt" else
             ("HOME", "LANG", "LC_ALL", "LOGNAME", "PATH", "SHELL", "TERM", "TMPDIR", "TZ", "USER"))


class McpError(Exception):
    """MCP のやりとりの失敗。文は Rudinex が書いたもの（RpcError だけは、サーバーが書いたもの）。"""


class RpcError(McpError):
    """サーバーが返したエラー。"""

    def __init__(self, code, message: str, data=None):
        super().__init__(message)
        self.code, self.data = code, data


class LoginNeeded(McpError):
    """ログインか、キーが要る。"""


class Unreachable(McpError):
    """つながらない。"""


class Closed(McpError):
    """サーバーが止まった、つながりが切れた。"""


class TimedOut(McpError):
    """待つ時間が過ぎた。"""


class Stopped(McpError):
    """停止ボタンが押された。"""


OLD_OR_NEW = "Rudinex が対応していない版の MCP のサーバーです。"
NO_INPUT = "この道具は、途中で人の入力を求めました。Rudinex は対応していません。"
STILL_RUNNING = "サーバーの中では、まだ動いているかもしれません。"


def _clean(value):
    """受け取った文字を洗う。UTF-8 にできない文字（\\ud800 など）が1つでもあると、保存や画面への知らせが止まるため。"""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode()
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()}
    return value


def _parse(data: bytes) -> dict | None:
    """1つのメッセージを読む。読めないもの（起動のあいさつ、深すぎる入れ子など）は None。"""
    try:
        message = _clean(json.loads(data))
    except (ValueError, RecursionError):
        return None
    return message if isinstance(message, dict) else None


def _wait(box: queue.Queue, deadline: float, stop: threading.Event | None):
    """答えが届くまで待つ。停止ボタンと、締め切りで、待つのをやめる。"""
    while True:
        try:
            return box.get(timeout=0.05)
        except queue.Empty:
            if stop is not None and stop.is_set():
                raise Stopped("停止ボタンが押されたので、待つのをやめました。" + STILL_RUNNING) from None
            if time.monotonic() > deadline:
                raise TimedOut("時間内に答えがありませんでした。" + STILL_RUNNING) from None


def base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.upper() in ENV_NAMES}


def sample_command() -> list[str]:
    """見本のサーバー（mcp_sample.py）を起動するコマンド。-I で、いる場所の .py を読み込ませない。"""
    return [sys.executable, "-I", str(Path(__file__).resolve().with_name("mcp_sample.py"))]


class Stdio:
    """この PC で動かすサーバー。"""

    def __init__(self, command: list[str], env: dict[str, str]):
        env = {**base_env(), **env}
        program = shutil.which(command[0], path=env.get("PATH"))
        if not program or not os.path.isabs(program):  # Windows は、いる場所のプログラムを先に見つけることがある
            raise McpError(f"{command[0]} を起動できません（プログラムが見つかりません）。")
        self.on_message = lambda message: None  # サーバーからの要求と知らせ
        self._waiting: dict = {}
        self._lock = threading.Lock()
        self._out: queue.Queue = queue.Queue()
        self._err = b""
        self._folder = tempfile.mkdtemp(prefix="rudinex-mcp-")  # いる場所の node_modules などを使わせないように、空のフォルダで動かす
        self.alive = True
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        try:
            self._proc = subprocess.Popen([program, *command[1:]], cwd=self._folder, env=env, stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group)
        except (OSError, ValueError) as e:
            shutil.rmtree(self._folder, ignore_errors=True)
            raise McpError(f"{command[0]} を起動できません（{getattr(e, 'strerror', None) or type(e).__name__}）。") from e
        for work in (self._read, self._write, self._read_err):  # サーバーが読まないと書く側が止まるので、別のスレッドにする
            threading.Thread(target=work, daemon=True).start()

    @property
    def stderr(self) -> str:
        """標準エラーの終わり（つながらないときに、人に見せる）。"""
        return self._err.decode("utf-8", "replace")[-4000:]

    def _read(self) -> None:
        stream = self._proc.stdout
        while line := stream.readline(MAX_BYTES + 1):
            if len(line) > MAX_BYTES:
                break
            message = _parse(line)
            if message is None:
                continue
            if "method" in message:
                self.on_message(message)
                continue
            with self._lock:
                box = self._waiting.pop(message.get("id"), None) if isinstance(message.get("id"), int) else None
            if box:
                box.put(message)
        self.alive = False
        with self._lock:
            boxes, self._waiting = list(self._waiting.values()), {}
        for box in boxes:
            box.put(None)
        stream.close()

    def _write(self) -> None:
        stream = self._proc.stdin
        try:
            while (line := self._out.get()) is not None:
                stream.write(line)
                stream.flush()
            stream.close()
        except OSError:  # サーバーが先に閉じた
            pass

    def _read_err(self) -> None:
        stream = self._proc.stderr
        while data := stream.read1(4096):
            self._err = (self._err + data)[-16_000:]
        stream.close()

    def send(self, message: dict) -> None:
        self._out.put(json.dumps(message).encode() + b"\n")

    def cancel(self, message: dict, era: str) -> None:
        self.send(message)

    def request(self, message: dict, deadline: float, stop=None, headers: dict | None = None) -> dict:
        box: queue.Queue = queue.Queue()
        with self._lock:
            if not self.alive:
                raise Closed("サーバーが止まっています。")
            self._waiting[message["id"]] = box
        self.send(message)
        try:
            answer = _wait(box, deadline, stop)
        finally:
            with self._lock:
                self._waiting.pop(message["id"], None)
        if answer is None:
            raise Closed("サーバーが止まりました。")
        return answer

    def _signal(self, sig) -> bool:
        """グループ（子や孫も）に知らせる。もう1つも残っていなければ False。"""
        try:
            os.killpg(self._proc.pid, sig)
            return True
        except OSError:
            return False

    def close(self) -> None:
        """標準入力を閉じて、終わるのを待つ。終わらなければ、子まで含めて止める。"""
        self.alive = False
        self._out.put(None)
        try:
            self._proc.wait(CLOSE_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self._proc.pid)], capture_output=True)
        elif self._signal(signal.SIGTERM):
            end = time.monotonic() + CLOSE_SECONDS
            while time.monotonic() < end and self._signal(0):
                self._proc.poll()
                time.sleep(0.05)
            self._signal(signal.SIGKILL)
        try:
            self._proc.wait(CLOSE_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        shutil.rmtree(self._folder, ignore_errors=True)


class Client:
    """1つのサーバーとのやりとり。新しい版か古い版かを見分け、道具の一覧を取り、道具を呼ぶ。"""

    def __init__(self, transport):
        self.transport = transport
        transport.on_message = self._on_message
        self.era = ""  # "modern" か "legacy"
        self._next = 0
        self._lock = threading.Lock()
        self._changed = False

    @property
    def alive(self) -> bool:
        return self.transport.alive

    @property
    def stderr(self) -> str:
        return self.transport.stderr

    @property
    def changed(self) -> bool:
        """「道具が変わった」と知らせてきたか（読んだら消える）。"""
        changed, self._changed = self._changed, False
        return changed

    def close(self) -> None:
        self.transport.close()

    # ── つなぐ ──

    def connect(self, stop: threading.Event | None = None) -> None:
        late = False
        try:
            return self._discover(stop)
        except TimedOut:  # 起動に時間がかかっているか、知らない要求に答えない古いサーバー
            late = True
        except RpcError as e:
            if e.code == -32022:
                supported = e.data.get("supported") if isinstance(e.data, dict) else None
                return self._older(supported, stop)
            if e.code in (-32020, -32021):  # 新しい版のサーバーのエラー。古い版のあいさつはしない
                raise McpError(f"サーバーにつながりませんでした（{e.code}）。") from e
        try:
            self._initialize(LEGACY[0], INITIALIZE_SECONDS, stop)
        except RpcError:
            if not late:
                raise
            self._discover(stop)  # 起動に時間がかかった、新しい版だけのサーバー

    def _discover(self, stop) -> None:
        result = self._request("server/discover", {}, DISCOVER_SECONDS, stop, era="modern")
        versions = result.get("supportedVersions")
        if not isinstance(versions, list) or MODERN not in versions:
            return self._older(versions, stop)
        self.era = "modern"

    def _older(self, versions, stop) -> None:
        version = next((v for v in LEGACY if isinstance(versions, list) and v in versions), None)
        if version is None:
            raise McpError(OLD_OR_NEW)
        self._initialize(version, INITIALIZE_SECONDS, stop)

    def _initialize(self, version: str, seconds: float, stop=None) -> None:
        params = {"protocolVersion": version, "capabilities": {}, "clientInfo": META["io.modelcontextprotocol/clientInfo"]}
        result = self._request("initialize", params, seconds, stop, era="legacy")
        if result.get("protocolVersion") not in LEGACY:
            raise McpError(OLD_OR_NEW)
        self.era = "legacy"
        self.transport.version = result["protocolVersion"]
        self.transport.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    # ── やりとり ──

    def _on_message(self, message: dict) -> None:
        """サーバーからの要求と知らせ。"""
        if "id" in message:
            if self.era != "modern":  # 新しい版では、こちらから答えを書いてはいけない
                answer = {"result": {}} if message["method"] == "ping" else {"error": {"code": -32601, "message": "Method not found"}}
                self.transport.send({"jsonrpc": "2.0", "id": message["id"], **answer})
        elif message["method"] == "notifications/tools/list_changed":
            self._changed = True

    def _request(self, method: str, params: dict, seconds: float, stop=None, *, era: str = "", headers: dict | None = None) -> dict:
        era = era or self.era
        with self._lock:
            self._next += 1
            number = self._next
        if era == "modern":
            params = {**params, "_meta": META}
            headers = {"MCP-Protocol-Version": MODERN, "Mcp-Method": method, **(headers or {})}
        message = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        try:
            answer = self.transport.request(message, time.monotonic() + seconds, stop, headers)
        except (TimedOut, Stopped):
            if method.startswith("tools/"):
                self._cancel(number, era)
            raise
        error = answer.get("error")
        if isinstance(error, dict):
            raise RpcError(error.get("code"), str(error.get("message") or ""), error.get("data"))
        result = answer.get("result")
        if not isinstance(result, dict):
            raise McpError("サーバーから、読めない答えが届きました。")
        return result

    def _cancel(self, number: int, era: str) -> None:
        self.transport.cancel({"jsonrpc": "2.0", "method": "notifications/cancelled",
                               "params": {"requestId": number, **({"_meta": META} if era == "modern" else {})}}, era)

    def list_tools(self, seconds: float, stop=None) -> tuple[list[dict], float]:
        """道具の一覧と、それが使える秒数（サーバーが言うもの）。"""
        tools, cursor, ttl, deadline = [], None, 0.0, time.monotonic() + seconds
        for _ in range(MAX_PAGES):
            result = self._request("tools/list", {"cursor": cursor} if cursor else {}, deadline - time.monotonic(), stop)
            page = result.get("tools")
            tools += [t for t in page if isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"]] if isinstance(page, list) else []
            if type(result.get("ttlMs")) in (int, float):
                ttl = result["ttlMs"] / 1000
            cursor = result.get("nextCursor")
            if not isinstance(cursor, str) or not cursor:
                break
        return tools, ttl

    def call_tool(self, name: str, args: dict, *, seconds: float, stop=None, schema: dict | None = None) -> dict:
        """道具を呼び、結果（content など）を返す。"""
        params, deadline = {"name": name, "arguments": args}, time.monotonic() + seconds
        for _ in range(MAX_STATE + 1):
            try:
                result = self._request("tools/call", params, deadline - time.monotonic(), stop)
            except RpcError as e:
                if e.code == -32021:  # 途中で人に聞く機能が要る、と断られた
                    raise McpError(NO_INPUT) from e
                raise
            kind = result.get("resultType", "complete")  # 古い版には書いていない
            if kind == "complete":
                return result
            if kind != "input_required":
                raise McpError("サーバーから、Rudinex の知らない形の結果が届きました。")
            if result.get("inputRequests") or not isinstance(result.get("requestState"), str):
                raise McpError(NO_INPUT)
            params = {**params, "requestState": result["requestState"]}  # 続きがある：もらった印を付けて、送り直す
        raise McpError("サーバーが、何度も送り直しを求めました。")
