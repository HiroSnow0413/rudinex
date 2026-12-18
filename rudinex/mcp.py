"""MCP communication: talk to external tool servers over JSON-RPC.

MCP (Model Context Protocol) is a standard for connecting tools made by other people to an AI.
Every exchange is a single JSON. For example, to call a tool, you send this.

  {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "dice", "arguments": {"count": 2}}}

There are two ways to carry it.
  Stdio ... start a program on this PC, write one JSON per line to its standard input, and read from its standard output
  Http  ... send each request to a server on the network as one POST (the answer is JSON or Server-Sent Events)

There are also two versions (the design changed a lot on 2026-07-28).
  New version ... every request is sent with the version written in it
  Old version ... say hello with initialize first, then send requests
The Client tells them apart by whether the server answers server/discover (as in the spec's "Backward Compatibility").

This file only fetches the tool list and calls tools.
Which servers to connect to and which tools to give the AI are in mcp_servers.py; human approval is in tools.py and safety.py.
"""

import base64
import http.client
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from rudinex import __version__
from rudinex.lang import t

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # the old versions we know (newest first)
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "rudinex", "version": __version__},
    "io.modelcontextprotocol/clientCapabilities": {},  # no features such as asking the person partway through
}
MAX_BYTES = 8_000_000  # size of one answer
MAX_PAGES = 20
MAX_STATE = 3  # how many times to resend when told there is more
DISCOVER_SECONDS = 10
INITIALIZE_SECONDS = 50
CLOSE_SECONDS = 2
MAX_REPLIES = 20  # how many replies to server requests (such as ping) to hold back; extras are dropped
# Where the empty folders for running server programs live. npx also looks at node_modules in parent folders, so they are not put in /tmp, which anyone can write to
RUN_DIR = Path.home() / ".config" / "rudinex" / "mcp"
# Environment variables passed to the started program. Only fixed names, so Rudinex's keys are not passed on
ENV_NAMES = (("APPDATA", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE", "PROGRAMDATA",
              "PROGRAMFILES", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "USERNAME", "USERPROFILE") if os.name == "nt" else
             ("HOME", "LANG", "LC_ALL", "LOGNAME", "PATH", "SHELL", "TERM", "TMPDIR", "TZ", "USER"))


class McpError(Exception):
    """A failure in MCP communication. The message is written by Rudinex (only RpcError's is written by the server)."""


class RpcError(McpError):
    """An error the server returned."""

    def __init__(self, code, message: str, data=None):
        super().__init__(message)
        self.code, self.data = code, data


class LoginNeeded(McpError):
    """A login or a key is needed."""


class Unreachable(McpError):
    """Cannot connect."""


class HttpStatus(McpError):
    """The server returned a failure that is not an MCP error (such as 500)."""


class SessionLost(McpError):
    """An old-version server forgot its connection with us."""


class Closed(McpError):
    """The server stopped, or the connection was cut."""


class TimedOut(McpError):
    """The waiting time ran out."""


class Stopped(McpError):
    """The stop button was pressed."""


OLD_OR_NEW = ("Rudinex が対応していない版の MCP のサーバーです。", "This MCP server uses a version that Rudinex does not support.")
NO_INPUT = ("このツールは、途中で人の入力を求めました。Rudinex は対応していません。",
            "This tool asked for input from the person partway through. Rudinex does not support that.")
STILL_RUNNING = ("サーバーの中では、まだ動いているかもしれません。", "It may still be running inside the server.")


def _clean(value):
    """Clean the received text. A single character that cannot be UTF-8 (such as \\ud800) would stop saving and notifying the screen."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode()
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()}
    return value


def _parse(data: bytes) -> dict | None:
    """Read one message. Anything unreadable (a startup greeting, nesting that is too deep, and so on) gives None."""
    try:
        message = _clean(json.loads(data))
    except (ValueError, RecursionError):
        return None
    return message if isinstance(message, dict) else None


def _wait(box: queue.Queue, deadline: float, stop: threading.Event | None):
    """Wait until an answer arrives. Stop waiting on the stop button or the deadline."""
    while True:
        try:
            return box.get(timeout=0.05)
        except queue.Empty:
            if stop is not None and stop.is_set():
                raise Stopped(t("停止ボタンが押されたので、待つのをやめました。", "Stopped waiting because the stop button was pressed. ") + t(*STILL_RUNNING)) from None
            if time.monotonic() > deadline:
                raise TimedOut(t("時間内に答えがありませんでした。", "No answer came in time. ") + t(*STILL_RUNNING)) from None


def base_env() -> dict[str, str]:
    """The environment every server gets: only ENV_NAMES (no keys), plus Rudinex's language (the sample server follows it)."""
    return {k: v for k, v in os.environ.items() if k.upper() in ENV_NAMES or k == "RUDINEX_LANG"}


def sample_command() -> list[str]:
    """The command that starts the sample server (mcp_sample.py). -I keeps it from loading .py files from the current folder."""
    return [sys.executable, "-I", str(Path(__file__).resolve().with_name("mcp_sample.py"))]


class Stdio:
    """A server run on this PC."""

    web = False
    version = ""

    def __init__(self, command: list[str], env: dict[str, str]):
        env = {**base_env(), **env}
        program = shutil.which(command[0], path=env.get("PATH"))
        if not program or not os.path.isabs(program):  # Windows may find a program in the current folder first
            raise McpError(t(f"{command[0]} を起動できません（プログラムが見つかりません）。", f"Cannot start {command[0]} (the program was not found)."))
        self.on_message = lambda message: None  # requests and notifications from the server
        self.on_close = lambda: None  # the server stopped on its own
        self._waiting: dict = {}
        self._lock = threading.Lock()
        self._out: queue.Queue = queue.Queue()
        self._err = b""
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        RUN_DIR.chmod(0o700)
        self._folder = tempfile.mkdtemp(dir=RUN_DIR)  # run in an empty folder so it cannot use node_modules and the like from the current folder
        self.alive = True
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        try:
            self._proc = subprocess.Popen([program, *command[1:]], cwd=self._folder, env=env, stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group)
        except (OSError, ValueError) as e:
            shutil.rmtree(self._folder, ignore_errors=True)
            raise McpError(t(f"{command[0]} を起動できません（{getattr(e, 'strerror', None) or type(e).__name__}）。",
                             f"Cannot start {command[0]} ({getattr(e, 'strerror', None) or type(e).__name__}).")) from e
        for work in (self._read, self._write, self._read_err):  # the writing side stalls if the server does not read, so use separate threads
            threading.Thread(target=work, daemon=True).start()

    @property
    def stderr(self) -> str:
        """The tail of standard error (shown to the person when it cannot connect)."""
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
        ended, self.alive = self.alive, False  # already False if we closed it ourselves
        with self._lock:
            boxes, self._waiting = list(self._waiting.values()), {}
        for box in boxes:
            box.put(None)
        stream.close()
        if ended:
            self.on_close()

    def _write(self) -> None:
        stream = self._proc.stdin
        try:
            while (line := self._out.get()) is not None:
                stream.write(line)
                stream.flush()
            stream.close()
        except OSError:  # the server closed first
            pass

    def _read_err(self) -> None:
        stream = self._proc.stderr
        while data := stream.read1(4096):
            self._err = (self._err + data)[-16_000:]
        stream.close()

    def send(self, message: dict) -> None:
        if "method" not in message and self._out.qsize() > MAX_REPLIES:  # do not keep piling up replies for a server that does not read
            return
        self._out.put(json.dumps(message).encode() + b"\n")

    def cancel(self, message: dict, era: str) -> None:
        self.send(message)

    def request(self, message: dict, deadline: float, stop=None, headers: dict | None = None) -> dict:
        box: queue.Queue = queue.Queue()
        with self._lock:
            if not self.alive:
                raise Closed(t("サーバーが止まっています。", "The server is stopped."))
            self._waiting[message["id"]] = box
        self.send(message)
        try:
            answer = _wait(box, deadline, stop)
        finally:
            with self._lock:
                self._waiting.pop(message["id"], None)
        if answer is None:
            raise Closed(t("サーバーが止まりました。", "The server stopped."))
        return answer

    def _signal(self, sig) -> bool:
        """Signal the group (children and grandchildren too). False if none is left."""
        try:
            os.killpg(self._proc.pid, sig)
            return True
        except OSError:
            return False

    def close(self) -> None:
        """Close standard input and wait for it to finish. If it does not, stop it, children included."""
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


# ── Servers on the network ────────────────────────────────────

TOKEN = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")  # characters allowed in an HTTP header name
SSE_START = (b"event:", b"data:", b"id:", b"retry:", b":")


def header_value(value) -> str:
    """Turn an argument value into a form that fits in an HTTP header (Base64 unless it is plain ASCII)."""
    text = ("true" if value else "false") if isinstance(value, bool) else str(value)
    plain = re.fullmatch(r"[\x20-\x7e\t]*", text) and text == text.strip() and not (text.startswith("=?base64?") and text.endswith("?="))
    return text if plain else f"=?base64?{base64.b64encode(text.encode('utf-8', 'replace')).decode()}?="


def header_params(schema) -> list[tuple[tuple[str, ...], str]] | None:
    """The x-mcp-header in a tool's manual (a mark meaning this argument is also copied into a header). A list of (argument location, header name). None if it breaks the rules."""
    found: list[tuple[tuple[str, ...], str]] = []

    def walk(node, path: tuple[str, ...] | None) -> bool:  # path is None: a place that cannot be reached through properties alone
        if isinstance(node, list):
            return all(walk(x, None) for x in node)
        if not isinstance(node, dict):
            return True
        if "x-mcp-header" in node:
            name = node["x-mcp-header"]
            if not path or node.get("type") not in ("string", "integer", "boolean") or not isinstance(name, str) or not TOKEN.fullmatch(name):
                return False
            found.append((path, name))
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict) and path is not None:
                if not all(walk(v, (*path, str(k))) for k, v in value.items()):
                    return False
            elif key != "x-mcp-header" and not walk(value, None):
                return False
        return True

    try:
        ok = walk(schema, ())
    except RecursionError:
        return None
    names = [name.casefold() for _, name in found]
    return found if ok and len(names) == len(set(names)) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not follow redirects (so a pasted key is not passed on somewhere else)."""

    def redirect_request(self, *args):
        return None


class Http:
    """A server on the network. Each request is sent as one POST."""

    web = True
    stderr = ""

    def __init__(self, url: str, headers: dict[str, str]):
        self.on_message = lambda message: None
        self.on_close = lambda: None  # not called: a network server is not kept connected
        self.version = ""  # the version settled on in the old versions (added to the request headers)
        self.alive = True
        self._url, self._headers, self._session = url, headers, ""
        self._replies: queue.Queue = queue.Queue(MAX_REPLIES)
        self._replier: threading.Thread | None = None
        self._opener = urllib.request.build_opener(_NoRedirect)

    def _post(self, message: dict | None, headers: dict | None, seconds: float, method: str = "POST"):
        extra = {"MCP-Protocol-Version": self.version} if self.version else {}
        if self._session:
            extra["Mcp-Session-Id"] = self._session
        request = urllib.request.Request(self._url, None if message is None else json.dumps(message).encode(), method=method, headers={
            **self._headers, "User-Agent": f"rudinex/{__version__}", **extra, **(headers or {}),
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        return self._opener.open(request, timeout=max(1.0, seconds))

    def _later(self, message: dict) -> None:
        """Send something that needs no answer (carry on even if it fails)."""
        try:
            self._post(message, None, 10).close()
        except (OSError, ValueError, http.client.HTTPException):
            pass

    def send(self, message: dict) -> None:
        if message.get("method"):  # wait until a notification is sent, so it arrives before the next request
            self._later(message)
            return
        try:  # replies to requests go out in order on a single thread (so a flood of requests cannot use up the threads)
            self._replies.put_nowait(message)
        except queue.Full:
            return
        if self._replier is None:
            self._replier = threading.Thread(target=self._reply, daemon=True)
            self._replier.start()

    def _reply(self) -> None:
        while (message := self._replies.get()) is not None and self.alive:
            self._later(message)

    def cancel(self, message: dict, era: str) -> None:
        if era == "legacy":  # in the new version, cutting the connection is the signal to cancel
            threading.Thread(target=self._later, args=(message,), daemon=True).start()

    def request(self, message: dict, deadline: float, stop=None, headers: dict | None = None) -> dict:
        if not self.alive:
            raise Closed(t("サーバーとのつながりを切りました。", "Disconnected from the server."))
        box: queue.Queue = queue.Queue()
        job = {"cancelled": False, "response": None}
        threading.Thread(target=self._exchange, args=(message, headers, deadline, box, job), daemon=True).start()
        try:
            answer = _wait(box, deadline, stop)
        except McpError:
            job["cancelled"] = True
            self._cut(job["response"])
            raise
        if isinstance(answer, Exception):
            raise answer
        return answer

    @staticmethod
    def _cut(response) -> None:
        """Cut the connection that is being read (to wake the reading thread from its wait)."""
        try:
            response.fp.raw._sock.shutdown(socket.SHUT_RDWR)
        except (AttributeError, OSError):
            pass

    def _exchange(self, message: dict, headers: dict | None, deadline: float, box: queue.Queue, job: dict) -> None:
        try:
            box.put(self._answer(message, headers, deadline, job))
        except McpError as e:
            box.put(e)
        except TimeoutError:
            box.put(TimedOut(t("時間内に答えがありませんでした。", "No answer came in time. ") + t(*STILL_RUNNING)))
        except urllib.error.URLError as e:
            timed_out = isinstance(e.reason, TimeoutError)
            box.put(TimedOut(t("時間内に答えがありませんでした。", "No answer came in time. ") + t(*STILL_RUNNING)) if timed_out else
                    Unreachable(t(f"サーバーにつながりません（{getattr(e.reason, 'strerror', None) or type(e.reason).__name__}）。",
                                  f"Cannot connect to the server ({getattr(e.reason, 'strerror', None) or type(e.reason).__name__}).")))
        except (OSError, http.client.HTTPException, ValueError):
            box.put(Closed(t("サーバーからの答えが、途中で切れました。", "The server's answer was cut off partway.")))

    def _answer(self, message: dict, headers: dict | None, deadline: float, job: dict) -> dict:
        try:
            response = self._post(message, headers, deadline - time.monotonic())
        except urllib.error.HTTPError as e:
            response = e
        with response:
            job["response"] = response
            if job["cancelled"]:
                self._cut(response)
                raise Closed(t("待つのをやめました。", "Stopped waiting."))
            status = response.status
            if status in (401, 403):
                raise LoginNeeded(t(f"ログインか、キーが要るサーバーです（{status}）。キーがあれば、外して、キーを入れて付け直してください。"
                                    "ブラウザでログインするサーバーには、まだ対応していません。",
                                    f"This server needs a login or a key ({status}). If you have a key, remove the server and add it again with the key. "
                                    "Servers that log in through a browser are not supported yet."))
            if 300 <= status < 400:
                raise HttpStatus(t(f"サーバーが、別の場所へ移るように言いました（{status}）。安全のため、付いていきません。正しい URL を貼ってください。",
                                   f"The server said to move to another place ({status}). For safety, Rudinex does not follow it. Paste the correct URL."))
            answer = None
            for found in self._messages(response, job):
                if "method" in found:
                    self.on_message(found)
                elif found.get("id") == message["id"] or (found.get("id") is None and "error" in found):
                    answer = found
                    break
            if status == 200:
                if message.get("method") == "initialize":
                    self._session = response.headers.get("Mcp-Session-Id") or ""
                if answer is None:
                    raise McpError(t("サーバーから、読めない答えが届きました。", "The server sent an answer that cannot be read."))
                return answer
            if answer is not None and isinstance(answer.get("error"), dict):
                return answer
            if status == 404 and self._session:
                raise SessionLost(t("サーバーが、こちらとのつながりを忘れました。", "The server forgot this connection."))
            raise HttpStatus(t(f"サーバーが失敗を返しました（{status}）。", f"The server returned a failure ({status})."))

    def _messages(self, response, job: dict):
        """Split the answer body into messages. Either one JSON, or SSE (lines of "data: JSON" separated by empty lines)."""
        sse = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower() == "text/event-stream"
        first, total, rest, data = True, 0, b"", []
        whole: list[bytes] = []
        while chunk := response.read1(65536):
            total += len(chunk)
            if job["cancelled"]:
                raise Closed(t("待つのをやめました。", "Stopped waiting."))
            if total > MAX_BYTES:
                raise McpError(t("サーバーの答えが大きすぎるので、切りました。", "The server's answer was too large, so it was cut off."))
            if first:
                first, sse = False, sse or (not response.headers.get("Content-Type") and chunk.lstrip().startswith(SSE_START))
            if not sse:
                whole.append(chunk)
                continue
            *lines, rest = (rest + chunk).split(b"\n")
            for line in lines:
                line = line.rstrip(b"\r")
                if line.startswith(b"data:"):
                    data.append(line[5:].removeprefix(b" "))
                elif not line and data:
                    if message := _parse(b"\n".join(data)):
                        yield message
                    data = []
        if sse:
            line = rest.rstrip(b"\r")
            data += [line[5:]] if line.startswith(b"data:") else []
            whole = [b"\n".join(data)]
        if message := _parse(b"".join(whole)):
            yield message

    def close(self) -> None:
        self.alive = False
        try:
            self._replies.put_nowait(None)
        except queue.Full:  # the sending thread ends when it takes the next item
            pass
        if self._session:  # old versions: tell the server we are done
            try:
                self._post(None, None, 3, method="DELETE").close()
            except (OSError, ValueError, http.client.HTTPException):
                pass
            self._session = ""


class Client:
    """Communication with one server. It tells new from old version, fetches the tool list, and calls tools."""

    def __init__(self, transport):
        self.transport = transport
        transport.on_message = self._on_message
        self.era = ""  # "modern" or "legacy"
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
        """Whether the server has said the tools changed (cleared once read)."""
        changed, self._changed = self._changed, False
        return changed

    def close(self) -> None:
        self.transport.close()

    # ── Connecting ──

    def connect(self, stop: threading.Event | None = None) -> None:
        late = False
        try:
            return self._discover(stop)
        except TimedOut:  # slow to start, or an old server that does not answer requests it does not know
            late = True
        except RpcError as e:
            if e.code == -32022:
                supported = e.data.get("supported") if isinstance(e.data, dict) else None
                return self._older(supported, stop)
            if e.code in (-32020, -32021):  # an error from a new-version server; do not greet in the old way
                raise McpError(t(f"サーバーにつながりませんでした（{e.code}）。", f"Could not connect to the server ({e.code}).")) from e
        except HttpStatus:  # a server that does not know the new version returns a bodyless 400 or the like
            pass
        try:
            self._initialize(LEGACY[0], INITIALIZE_SECONDS, stop)
        except (RpcError, HttpStatus):
            if not late:
                raise
            self._discover(stop)  # a new-version-only server that was slow to start

    def _discover(self, stop) -> None:
        result = self._request("server/discover", {}, DISCOVER_SECONDS, stop, era="modern")
        versions = result.get("supportedVersions")
        if not isinstance(versions, list) or MODERN not in versions:
            return self._older(versions, stop)
        self.era = "modern"

    def _older(self, versions, stop) -> None:
        version = next((v for v in LEGACY if isinstance(versions, list) and v in versions), None)
        if version is None:
            raise McpError(t(*OLD_OR_NEW))
        self._initialize(version, INITIALIZE_SECONDS, stop)

    def _initialize(self, version: str, seconds: float, stop=None) -> None:
        self.transport.version = ""  # do not attach a version to the greeting yet
        params = {"protocolVersion": version, "capabilities": {}, "clientInfo": META["io.modelcontextprotocol/clientInfo"]}
        result = self._request("initialize", params, seconds, stop, era="legacy")
        if result.get("protocolVersion") not in LEGACY:
            raise McpError(t(*OLD_OR_NEW))
        self.era = "legacy"
        self.transport.version = result["protocolVersion"]
        self.transport.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    # ── Exchanges ──

    def _on_message(self, message: dict) -> None:
        """Requests and notifications from the server."""
        if "id" in message:
            if self.era != "modern":  # in the new version, we must not write a reply
                answer = {"result": {}} if message["method"] == "ping" else {"error": {"code": -32601, "message": "Method not found"}}
                self.transport.send({"jsonrpc": "2.0", "id": message["id"], **answer})
        elif message["method"] == "notifications/tools/list_changed":
            self._changed = True

    def _request(self, method: str, params: dict, seconds: float, stop=None, *, era: str = "", headers: dict | None = None) -> dict:
        try:
            return self._once(method, params, seconds, stop, era=era or self.era, headers=headers)
        except SessionLost:  # old versions: reconnect and resend just once
            if method == "initialize":
                raise
            self._initialize(self.transport.version or LEGACY[0], INITIALIZE_SECONDS, stop)
            return self._once(method, params, seconds, stop, era="legacy", headers=headers)

    def _once(self, method: str, params: dict, seconds: float, stop, *, era: str, headers: dict | None) -> dict:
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
            raise McpError(t("サーバーから、読めない答えが届きました。", "The server sent an answer that cannot be read."))
        return result

    def _cancel(self, number: int, era: str) -> None:
        self.transport.cancel({"jsonrpc": "2.0", "method": "notifications/cancelled",
                               "params": {"requestId": number, **({"_meta": META} if era == "modern" else {})}}, era)

    def list_tools(self, seconds: float, stop=None) -> tuple[list[dict], float]:
        """The tool list, and how many seconds it stays valid (as the server says)."""
        tools, cursor, ttl, deadline = [], None, 0.0, time.monotonic() + seconds
        for _ in range(MAX_PAGES):
            result = self._request("tools/list", {"cursor": cursor} if cursor else {}, deadline - time.monotonic(), stop)
            page = result.get("tools")
            tools += [t for t in page if isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"]
                      and (not self.transport.web or header_params(t.get("inputSchema")) is not None)] if isinstance(page, list) else []
            if type(result.get("ttlMs")) in (int, float):
                ttl = result["ttlMs"] / 1000
            cursor = result.get("nextCursor")
            if not isinstance(cursor, str) or not cursor:
                break
        return tools, ttl

    def call_tool(self, name: str, args: dict, *, seconds: float, stop=None, schema: dict | None = None) -> dict:
        """Call a tool and return the result (content and so on)."""
        params, deadline = {"name": name, "arguments": args}, time.monotonic() + seconds
        headers = {"Mcp-Name": header_value(name)}
        for path, header in header_params(schema) or []:
            value = args
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            if isinstance(value, (str, int)):
                headers[f"Mcp-Param-{header}"] = header_value(value)
        for _ in range(MAX_STATE + 1):
            try:
                result = self._request("tools/call", params, deadline - time.monotonic(), stop, headers=headers if self.era == "modern" else None)
            except RpcError as e:
                if e.code == -32021:  # refused because it needs the feature of asking the person partway through
                    raise McpError(t(*NO_INPUT)) from e
                raise
            kind = result.get("resultType", "complete")  # not written in old versions
            if kind == "complete":
                return result
            if kind != "input_required":
                raise McpError(t("サーバーから、Rudinex の知らない形の結果が届きました。", "The server sent a result in a form Rudinex does not know."))
            if result.get("inputRequests") or not isinstance(result.get("requestState"), str):
                raise McpError(t(*NO_INPUT))
            params = {**params, "requestState": result["requestState"]}  # there is more: resend with the mark we were given
        raise McpError(t("サーバーが、何度も送り直しを求めました。", "The server asked to resend too many times."))
