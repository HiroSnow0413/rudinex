"""The entry point: a small web server that connects the browser screen to the agent.

Built with only http.server, which comes with Python.
  - Serves the screen (web/index.html)
  - Keeps streaming the agent's activity to the screen with Server-Sent Events (SSE)
  - Receives instructions, approvals, and stops from the screen

[Rules for safety]
  - It listens on 127.0.0.1 (this PC) only. It cannot be reached from other PCs
  - A secret word (token) is made at every startup, and operations from anyone who does not know it are not accepted
    (so that another web page open in the browser cannot press "Allow" on its own)
  - The Host header is also checked (a defense against an attack called DNS rebinding)
  - Files inside the workspace are not served (so that JS the AI wrote does not run with the same standing as this screen)
    What was made is opened by the OS with [Open] (HTML in the browser; for others, only the location is shown in Finder and so on)
  - Only the ChatGPT login's return (/auth/callback) is accepted without the secret word (the browser coming back from auth.openai.com has no secret word).
    Instead, chatgpt.py checks that the random number (state) from when the login was started matches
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

from rudinex import __version__, chatgpt, conversation, evaluator, folders, limits, mcp, mcp_servers, memory, todo
from rudinex.lang import LANGS, both, current, t
from rudinex.agent import PARENT_ONLY, UNSEEN_TOOLS, can_compact, compact, conversation_tokens, run_agent, sub_tools
from rudinex.brain import (
    auth_method, available_models, key_hint, maker, model_name, openai_auth, openai_key_hint, price_page, reset_client,
)
from rudinex.parts import (
    PartError, delete_agent, delete_custom_tool, delete_skill, load_agents, load_builtin, load_skills,
    map_tools, save_agent, save_builtin, save_custom_tool, save_skill, switch_samples,
)
from rudinex.safety import Approvals, SandboxError, Seen, redact, resolve_in_workspace, sendable
from rudinex.tools import BUILTIN_ICONS, DECLARATIONS, DEFAULT_TOOL_ICON, MCP_ICON, custom_declaration, in_lang, custom_tools, stop_commands

WEB = Path(__file__).parent / "web"


def forbidden_text() -> bytes:
    return t("合言葉（トークン）が違います。Rudinex を起動し直した場合は、"
             "ターミナルに出た新しい URL（?token= で終わるもの）から開き直してください。",
             "Wrong token. If you restarted Rudinex, open it again from the new URL shown in the terminal "
             "(the one ending in ?token=).").encode()
PROJECT_FORM = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")  # the rules for a Google Cloud project ID (6 to 30 characters)
PLACEHOLDER_PROJECT = "your-project-id"  # the sample value in .env.example
API_KEY_FORM = re.compile(r"[A-Za-z0-9._-]{10,300}")  # do not let newlines or symbols in (so another line cannot be written into .env)
FOLDER_NAME = re.compile(r"[\w\- ]{1,50}")  # the work folder's name. Do not let "." or "/" in (so it cannot go outside, and does not open a .app)
HOME = Path(__file__).resolve().parent.parent  # the rudinex folder (where pyproject.toml is)
PART_FOLDERS = ("skills", "agents", "tools")  # where the parts live (directly under the workspace). Not allowed as a work folder
# one item of a sub-agent's tools: and its model:. Newlines (and characters read as newlines) and commas are refused. Other symbols are written inside quotes
TOOL_NAME = re.compile(r"[^\x00-\x1f\x7f\x85\u2028\u2029,]{1,100}")
MODEL_NAME = re.compile(r"[^\x00-\x1f\x7f\x85\u2028\u2029]{1,100}")
ICONS = WEB / "img" / "icons"  # candidates for part icons (the picture for a part that is not chosen is decided by the screen)
OPENAI_AUTHS = ("api_key", "chatgpt")  # how to connect to OpenAI
# a small page shown in the tab that comes back from the ChatGPT login (separate from Rudinex's screen. No token goes in)
CALLBACK_PAGE = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rudinex</title><link rel="icon" href="/img/logo.png">
<style>body{{font:16px/1.7 system-ui,sans-serif;max-width:36em;margin:15vh auto;padding:0 1.5em;color:#222}}</style>
</head><body><h1>Rudinex</h1><p>{message}</p></body></html>
"""
CONTENT_TYPES = {".png": "image/png", ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp"}


_saving = threading.Lock()  # .env is "read, change, write". If these overlap, the lines written first (the API key and so on) vanish


def save_env(path: Path | None, **values: str) -> None:
    """Make the settings take effect for the current run, and also write them to .env to keep them for the next startup (if path is None, do not write)."""
    with _saving:
        if path is not None and path.exists():
            path.chmod(0o600)  # an API key goes in, so before writing, make it readable by the owner only (when newly created, it is 600 from the start)
        for key, value in values.items():
            os.environ[key] = value
            if path is not None:
                set_key(path, key, value, quote_mode="never")


# the keys and the connection that [Settings] writes to .env. .env takes priority over shell environment variables (so it does not go back to another key every time it is restarted)
ENV_FIRST = ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_CLOUD_PROJECT", "RUDINEX_OPENAI_AUTH")


def shown_project() -> str | None:
    """The project ID shown on screen (not a secret, so all of it is shown). A sample value is treated the same as not entered."""
    project = os.getenv("GOOGLE_CLOUD_PROJECT")
    return project if project and project != PLACEHOLDER_PROJECT else None


def load_env(path: Path) -> None:
    """Read the .env in the rudinex folder (the screen's [Settings] also write here)."""
    try:
        for name, value in dotenv_values(path).items():
            if value is not None and (name not in os.environ or (name in ENV_FIRST and value)):
                os.environ[name] = value
    except ValueError:  # not UTF-8, or has a NUL (saved as UTF-16)
        raise SystemExit(both(f"{path} を読めません。文字コードを UTF-8 にして、保存し直してください。",
                              f"Cannot read {path}. Save it again with the UTF-8 encoding."))


def icon_names() -> list[str]:
    return sorted(p.stem for p in ICONS.glob("*.png"))


def home_dir() -> Path:
    """The folder where .env and the workspace are kept. The rudinex folder is used wherever it is started (if it cannot be found, the folder it was started in)."""
    return HOME if (HOME / "pyproject.toml").is_file() else Path.cwd()


def open_in_os(path: Path, reveal: bool = False) -> None:
    """Open what was made with the OS. A folder in Finder and so on, HTML in the browser.

    With reveal, do not open it; only show where it is in Finder and so on.
    Because a file like .command or .bat would be run as is when opened.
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
    """The AI is running, so it cannot be done now."""


class Session:
    """The one and only conversation, assuming one person on one PC. It is saved to a file each time an instruction finishes, and restored at startup (conversation.py)."""

    def __init__(self, workspace: Path):
        self.root = workspace  # the workspace folder. AGENTS.md and skills/ are always read from here
        self.workspace = workspace  # the folder the AI can touch files in (the root, a folder inside it, or a local project)
        self.history: list[dict] = []
        self.earlier: list[dict] = []  # the exchange from before it was shortened. Only for showing in the chat; it is not sent to the AI
        self.totals = {"input": 0, "cached": 0, "output": 0, "thoughts": 0, "cost_usd": 0.0, "cost_known": True}
        self.settings = {
            "confirm_write": True, "model": model_name(), "lang": current(),  # None: not chosen yet (the screen chooses by the browser's language)
            "limits": limits.from_env(),  # the agent's limits (the values in .env, if any)
        }
        self.stop = threading.Event()
        self.running = False
        self.last_context: dict | None = None
        self.usage_log: list[dict] = []  # tokens and cost per step (so the table can be redrawn even after the screen is reloaded)
        self.turn = 0  # which instruction this is (to total the cost per instruction)
        self.seq = 0  # serial number of notices (on reload, to tell notices from before /state)
        self.subscribers: list[queue.Queue] = []
        self._lock = threading.Lock()
        self.approvals = Approvals(self.emit, self.stop)
        self.restored: dict | None = None  # {saved_at, count, folder_missing} for when the previous conversation was loaded
        self.broken: str | None = None  # the conversation file that could not be read (the one that was renamed and kept)
        self.port: int | None = None  # the screen's port (so that external server tools cannot be used to touch Rudinex itself)
        self.seen = Seen()  # what the AI has read in this conversation (to watch the arguments passed to external servers)
        self.mcp = mcp_servers.Servers(self.emit, writable=self.writable, port=lambda: self.port)  # just creating it does not start any server
        self.sub: dict | None = None  # {name, icon} of the sub-agent running now (so that after a reload it does not go back to looking asleep in its room)
        self.eval_last: dict | None = None  # the last eval_end notice (the Evaluator's result shown on the board after a reload)
        if self.settings["lang"]:  # samples follow the saved language (English chosen before they did). Edited ones are left as they are
            switch_samples(self.root, self.settings["lang"])
        memory.start()  # trust the memory as it was at startup. If it changes outside after this, it is not put in the system prompt until a person confirms it
        self._restore()
        self.todo = todo.read(self.workspace)  # the work folder's TODO.md as the screen last got it (to tell it only when it changes)

    def _restore(self) -> None:
        """Restore the last work folder, that folder's conversation, and the breakdown of what was last sent."""
        try:
            moved = conversation.migrate(self.root, self.folders())
            if moved:
                folders.set_last(self.root, moved.resolve())
        except OSError:  # startup is not stopped even if it cannot be moved
            pass
        self.workspace, missing = self._last_folder()
        self._enter(conversation.load(self.root, self.workspace), missing)

    def _last_folder(self) -> tuple[Path, str]:
        """The last work folder used, and its name if we could not go back to it (deleted, no longer choosable, removed from the list)."""
        saved = folders.last(self.root)
        last = Path(saved)
        if not saved or last == self.root.resolve():
            return self.root, ""
        if last.parent == self.root.resolve() and last.name in self.folders():
            return self.root / last.name, ""
        if any(p["path"] == saved for p in folders.projects()):  # only ones a person has confirmed
            try:
                if folders.still(last, root=self.root):  # if it has turned into a link since it was chosen, do not restore it
                    return last, ""
            except OSError:
                pass
        return self.root, last.name

    def _enter(self, data: dict, missing: str = "") -> None:
        """Make the loaded conversation the current conversation. For a local project, strengthen the guards."""
        self.broken = data["broken"]
        self.history, self.earlier, self.last_context = data["history"], data["earlier"], data["context"]
        missing = missing or (data["folder"] if self.workspace == self.root else "")  # in the old form, that folder no longer exists
        count = len(self.earlier) + len(self.history)
        self.restored = {"saved_at": data["saved_at"], "count": count, "folder_missing": missing} if count or missing else None
        self.approvals.ask_commands = self.outside
        self._remember()
        if self.outside:  # do not carry guards relaxed in the workspace over to a local project
            self.settings["confirm_write"] = True

    def _remember(self) -> None:
        """Rebuild the record of what was read from the remaining conversation."""
        self.seen.clear()
        for h in self.earlier + self.history:
            if h["role"] == "user" and h.get("evaluator"):  # written by Rudinex from the command's output, not by the person
                self.seen.add(t("前の会話の、検品の出力", "Evaluator output, earlier in the conversation"), h["text"])
            elif h["role"] == "user" and not h.get("summary"):
                self.seen.say(h["text"])
            elif h["role"] == "tool" and h.get("result") and h["name"] not in UNSEEN_TOOLS:
                server = h["name"].split("__")[1] if h["name"].startswith("mcp__") and h["name"].count("__") > 1 else ""
                self.seen.add(t(f"前の会話の、MCP の {server} の結果", f"MCP {server} result, earlier in the conversation") if server
                              else t(f"前の会話の、{h['name']} の結果", f"{h['name']} result, earlier in the conversation"),
                              h["result"], server)

    def writable(self) -> list[Path]:
        """The places the AI can rewrite (the workspace and local projects). When programs here are connected, the person is told."""
        return [folders.real(self.root), *(Path(p["path"]) for p in folders.projects())]

    def _write(self) -> None:
        conversation.save(self.root, folder=self.workspace, earlier=self.earlier, history=self.history, context=self.last_context)

    def save(self) -> None:
        """Save the conversation to a file. Even if it cannot be written, the AI is not stopped, and the screen is told."""
        try:
            self._write()
        except (OSError, ValueError) as e:  # ValueError: there is a character that cannot be written in UTF-8 (if we crash here, it stays "running" and never returns)
            why = getattr(e, "strerror", None) or type(e).__name__
            self.emit("error", {"agent": "main", "message": t(f"会話を保存できませんでした（{why}）。起動し直すと、この会話は戻りません。",
                                                              f"Could not save the conversation ({why}). If you restart, this conversation will not come back.")})

    @property
    def outside(self) -> bool:
        """Whether it is touching a local project (a folder outside the workspace)."""
        return self.workspace != self.root and self.root not in self.workspace.parents  # do not follow links (as it was when chosen)

    def folder_name(self) -> str:
        """The name of the folder chosen inside the workspace. Empty for the workspace itself and for a local project."""
        return "" if self.workspace == self.root or self.outside else self.workspace.name

    def begin(self) -> bool:
        """Claim "running" (so it does not overlap with an instruction from another tab). False if it is already running."""
        with self._lock:
            if self.running:
                return False
            self.running = True
            return True

    def switch(self, target: Path) -> None:
        """Change the work folder. Save the current conversation and switch to the conversation at the new folder.

        Finish saving and loading first, and change only when everything is done (if saving fails, raise OSError without changing, so the conversation is not lost).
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
            self.eval_last = None  # the last check was for the other folder
            self._enter(data)
        finally:
            self.running = False
        self.emit("folder", {"agent": "main"})

    def emit(self, event: str, data: dict) -> None:
        """Deliver the notice to every connected screen."""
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
        if event == "eval_end":
            self.eval_last = data
        self._broadcast(event, data)
        if event == "tool_end":  # the AI may have changed TODO.md (with a file tool, or with a command)
            now = todo.read(self.workspace)
            if now != self.todo:
                self.todo = now
                self._broadcast("todo", now)
        if event == "usage":
            self._broadcast("totals", self.totals_view())

    def _broadcast(self, event: str, data: dict) -> None:
        with self._lock:  # so that the order of numbering and the order of arrival at the screen match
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
        """Run the agent in a separate thread. False if it is already running."""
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
        """[Shorten now]: shorten the conversation into one summary. Counted as one instruction (so the cost totals per instruction do not drift)."""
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
        except Exception as e:  # even for an unexpected error, do not let the screen freeze
            self.emit("error", {"agent": "main", "message": t(f"想定外のエラー: {type(e).__name__}: {e}",
                                                              f"Unexpected error: {type(e).__name__}: {e}")})
        finally:
            self.save()
            self.running = False
            self.emit("idle", {"agent": "main"})

    def _project(self) -> dict | None:
        """For a local project, what goes into the system prompt. AGENTS.md goes in only while it is still the content a person decided to make it follow."""
        if not self.outside:
            return None
        rules = folders.rules(self.workspace)
        if rules and rules["decided"] is None:  # not decided yet, or it changed after it was decided
            self.emit("rules_changed", {"agent": "main", "name": self.workspace.name, "error": rules["error"]})
        return {"name": self.workspace.name, "agents_md": rules["text"] if rules and rules["decided"] else ""}

    def _run(self, text: str) -> None:
        try:
            # if the conversation part is over the threshold, shorten it before sending the instruction (even if that fails, run the instruction as is)
            if can_compact(self.history) and conversation_tokens(self.last_context) >= limits.get(self.settings, "compact_tokens"):
                self._compact(auto=True)
                self.save()  # the summary has been paid for, so write it here so it stays even if the instruction is stopped midway (the conversation is one summary, and the pairs are not broken)
            self.mcp.refresh(self.stop)  # so that tools whose descriptions changed are not handed over
            run_agent(
                text, self.history, emit=self.emit, approvals=self.approvals,
                settings=self.settings, stop=self.stop, workspace=self.workspace, rules=self.root, project=self._project(),
                mcp=self.mcp, seen=self.seen,
            )
        except Exception as e:  # even for an unexpected error, do not let the screen freeze
            self.emit("error", {"agent": "main", "message": t(f"想定外のエラー: {type(e).__name__}: {e}",
                                                              f"Unexpected error: {type(e).__name__}: {e}")})
        finally:
            self.save()  # write before clearing "running" (if after, it would overlap with a reset)
            self.running = False
            self.emit("idle", {"agent": "main"})

    def reset(self) -> None:
        """Clear the conversation and empty the context. Also put [Allow all] back."""
        self.approvals.allow_all(False)
        self.history.clear()
        self.earlier.clear()
        self.last_context = None
        self.restored = self.broken = None
        self.seen.clear()
        self.save()  # also empty the saved conversation
        self.emit("reset", {"agent": "main"})

    def fit_model(self) -> None:
        """After the connection is changed, if the chosen model can no longer be chosen, go back to the default model."""
        if self.settings["model"] not in available_models():
            self.settings["model"] = model_name()

    def folders(self) -> list[str]:
        """Folders inside the workspace that can be chosen as the work folder (excluding skills/ and links that point outside)."""
        return sorted(
            p.name for p in self.root.iterdir()
            if p.is_dir() and not p.is_symlink() and FOLDER_NAME.fullmatch(p.name) and p.name.casefold() not in PART_FOLDERS
        )

    def projects_view(self) -> list[dict]:
        paths = [p["path"] for p in folders.projects()]
        names = folders.labels(paths)
        return [{"path": p, "label": names[p], "missing": not os.path.isdir(p)} for p in paths]

    def project_view(self) -> dict | None:
        """The current local project (None for the workspace). The content of AGENTS.md is not included."""
        if not self.outside:
            return None
        path = str(self.workspace)
        rules = folders.rules(self.workspace)
        return {"path": path, "name": self.workspace.name, "label": folders.labels([p["path"] for p in folders.projects()]).get(path, self.workspace.name),
                "git": folders.has_git(self.workspace), "agents_md": {k: v for k, v in rules.items() if k != "text"} if rules else None}

    def memory_view(self) -> dict:
        """The number of memory entries shown on the room's sign, and whether it changed outside Rudinex."""
        view = memory.view(limits.get(self.settings, "memory_chars"))
        return {"entries": view["entries"], "changed": view["changed"]}

    def read_todo(self) -> dict:
        """Read the work folder's TODO.md again (when the screen opens, the folder changes, or the board is pressed)."""
        self.todo = todo.read(self.workspace)
        return self.todo

    def state(self) -> dict:
        """Everything about the current state, for redrawing the screen."""
        with self._lock:
            seq = self.seq  # read first. The screen adds notices numbered after this later
        history = [{k: v for k, v in h.items() if k != "raw"} for h in self.history]
        return {
            "history": history,
            "earlier": self.earlier,
            "restored": self.restored,
            "broken": self.broken,
            "totals": self.totals_view(),
            "settings": self.settings,
            "limits_table": limits.table(),  # the names, units, and ranges for building the limits input fields
            "running": self.running,
            "sub": self.sub,
            "pending_approvals": self.approvals.pending(),
            "context": self.last_context,
            "usage": self.usage_log,
            "turn": self.turn,
            "seq": seq,
            "models": available_models(),
            "makers": {m: maker(m) for m in available_models()},  # the model vendors (so the screen can group them)
            "auth": {"method": auth_method(), "key_hint": key_hint(), "project": shown_project(), "openai_key_hint": openai_key_hint(),  # do not return the key itself
                     "openai_method": openai_auth(), "chatgpt": chatgpt.status(),  # for ChatGPT, only whether logged in and the masked email
                     "anthropic_key_hint": key_hint("ANTHROPIC_API_KEY")},
            "price_pages": {m: price_page(m) for m in available_models()},
            "allow_all": self.approvals.all_allowed,
            "root_name": self.root.name,
            "folder": self.folder_name(),
            "folders": self.folders(),
            "project": self.project_view(),
            "projects": self.projects_view(),
            "mcp": self.mcp.view(),
            "memory": self.memory_view(),
            "todo": self.read_todo(),
            "evaluator": {"command": evaluator.command(self.workspace), "last": self.eval_last},
            "version": __version__,
        }


class Handler(BaseHTTPRequestHandler):
    server: "RudinexServer"

    def log_message(self, format, *args):  # do not log on every access
        pass

    # ── Shared checks ──

    answered = False  # whether the reply has started to be sent

    def send_response(self, *args) -> None:
        self.answered = True
        super().send_response(*args)

    def _answer(self, handle) -> None:
        """Handle the request. Even for an unexpected error, a reply is sent (if the connection were cut without a reply, the screen would mistake it for "cannot connect")."""
        self.answered = False
        try:
            handle()
        except ConnectionError:
            pass  # the screen was closed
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
        # compare as bytes (as strings, compare_digest raises an error when non-alphanumeric characters come)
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
            # EventSource cannot add custom headers, so only for SSE the token is received in the query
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
        if url.path == "/todo":
            if not self._token_ok(self.headers.get("X-Rudinex-Token")):
                return self._send(HTTPStatus.FORBIDDEN, forbidden_text())
            return self._json(session.read_todo())
        if url.path.startswith("/parts/"):
            if not self._token_ok(self.headers.get("X-Rudinex-Token")):
                return self._send(HTTPStatus.FORBIDDEN, forbidden_text())
            return self._parts_list(url.path[len("/parts/"):])
        self._send(HTTPStatus.NOT_FOUND)

    def _memory(self, path: str, body: dict) -> None:
        """A person saves the memory (/memory), or confirms and uses content that changed outside Rudinex (/memory/accept)."""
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
        """The list of parts and their content. Read from directly under the workspace (the same ones are used even if the work folder changes)."""
        root, outside = self.server.session.root, self.server.session.mcp
        if kind == "skills":
            skills = load_skills(root).values()
            items = [{k: s[k] for k in ("name", "description", "body", "icon", "files", "legacy")} for s in skills]
            return self._json({"items": items, "icons": icon_names()})
        if kind == "agents":
            subs = sub_tools(root) + outside.declarations()
            known, models = [d["name"] for d in subs], available_models()
            every = [d["name"] for d in DECLARATIONS if d["name"] not in PARENT_ONLY] + list(custom_tools(root)) + outside.names()  # including the ones that are off
            items = []
            for name, a in load_agents(root).items():
                mapped, unknown = map_tools(a["tools"], known)
                off = [t for t in unknown if map_tools([t], every)[0]]  # the tool exists, but it is off
                items.append({
                    "name": name, **{k: a[k] for k in ("description", "body", "icon", "tools", "model")},
                    "mapped": mapped if a["tools"] else known,  # the tools actually handed over (all of them, if there is no tools:)
                    "unknown_tools": [t for t in unknown if t not in off],  # tools Rudinex does not have (not used)
                    "off_tools": off,  # tools turned off in [Tools] (not used)
                    # the reading per name (Read -> read_file, Grep -> None). So the screen can save with the original name as is
                    "tool_map": {t: (map_tools([t], known)[0] or [None])[0] for t in a["tools"]},
                    "model_ok": not a["model"] or a["model"] in models,  # if it is a model that cannot be chosen, it runs with the same model as the parent
                })
            tools = [{"name": d["name"], "description": d["description"]} for d in subs]
            return self._json({"items": items, "icons": icon_names(), "tools": tools, "models": models})
        if kind == "tools":
            return self._json({"items": self._tool_items(root) + self._mcp_items(outside), "icons": icon_names()})
        return self._send(HTTPStatus.NOT_FOUND)

    @staticmethod
    def _tool_items(root: Path) -> list[dict]:
        """The built-in tools (with changed descriptions and on/off) and new tools. declaration is the manual that reaches the AI."""
        overrides, items = load_builtin(root), []
        for d in map(in_lang, DECLARATIONS):
            change = overrides.get(d["name"], {})
            items.append({
                "name": d["name"], "kind": "builtin",
                "description": change.get("description", ""), "default_description": d["description"],  # if empty, the original description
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
        """The tools of external servers (MCP) now handed to the AI. View only; changes are made from the MCP in the room."""
        return [{"name": d["name"], "kind": "mcp", "description": "", "default_description": "", "enabled": True, "parameters": {}, "command": "",
                 "icon": MCP_ICON, "declaration": d, **(servers.owner(d["name"]) or {})} for d in servers.declarations()]

    def _image(self, name: str) -> None:
        try:
            path = resolve_in_workspace(WEB / "img", name)  # use the mechanism that keeps things from going outside the work area for the image folder too
        except SandboxError:
            return self._send(HTTPStatus.NOT_FOUND)
        if not path.is_file():
            return self._send(HTTPStatus.NOT_FOUND)
        self._send(200, path.read_bytes(), CONTENT_TYPES.get(path.suffix, "application/octet-stream"))

    def _events(self) -> None:
        """SSE: while connected, keep streaming notices as "data: ..." lines."""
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
                    self.wfile.write(b": ping\n\n")  # a check that the connection is alive
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # the screen was closed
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
            if not os.path.isdir(session.workspace):  # deleted, or the external disk was removed (so a write does not recreate an empty folder)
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
            session.approvals.cancel_all()  # approvals still waiting are resolved by "deny"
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
                return self._send(status, t("AI が動いている間は、コンパクトできません", "You cannot compact the conversation while the AI is running").encode())
            if status == HTTPStatus.BAD_REQUEST:
                return self._send(status, t("コンパクトする会話がありません", "There is no conversation to compact").encode())
            return self._json({"ok": True})
        if path in ("/memory", "/memory/accept"):  # also accepted while the AI is running (it takes effect from the next instruction)
            return self._memory(path, body)
        if path == "/settings":
            return self._settings(body)
        if path == "/evaluator":  # the check command for the current work folder (the AI's tools cannot reach where it is kept)
            try:
                evaluator.save(session.workspace, body.get("command"))
            except ValueError as e:
                return self._send(HTTPStatus.BAD_REQUEST, str(e).encode())
            return self._json({"command": evaluator.command(session.workspace)})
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

    # ── External servers (MCP) ──

    def _mcp_config(self, body: dict) -> dict:
        if body.get("sample") is True:
            return {"name": "sample", "type": "stdio", "command": mcp.sample_command(), "env": {}}
        fields = [body.get(k, "") for k in ("text", "name", "keys")]
        if not all(isinstance(v, str) for v in fields):
            raise mcp_servers.SetupError(t("設定、名前、渡すキーは、文字で送ってください。", "Send the settings, name and keys as strings."))
        return mcp_servers.parse(*fields)

    def _mcp(self, action: str, body: dict) -> None:
        """Check, add, connect, disconnect, and remove external servers, and choose the tools to hand over. Changes are refused while the AI is running."""
        session = self.server.session
        actions = {"look": None, "add": self._mcp_add, "on": self._mcp_on, "last": lambda s, b: s.connect_last(),
                   "remove": lambda s, b: s.remove(str(b.get("name", ""))), "tools": self._mcp_tools}
        if action not in actions:
            return self._send(HTTPStatus.NOT_FOUND)
        try:
            if action == "look":  # look only. Change nothing
                return self._json(mcp_servers.look(self._mcp_config(body), writable=session.writable(), port=session.port))
            if not session.begin():
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、MCP のサーバーとツールを変えられません",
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
            raise mcp_servers.SetupError(t("渡すツールを、名前と SHA-256 で送ってください。", "Send the tools to hand over, by name and SHA-256."))
        servers.choose(str(body.get("name", "")), tools)

    def _parts_save(self, path: str, body: dict) -> None:
        """Create or rewrite parts (skills, agents), and delete them (skills/delete, agents/delete).

        Accepted even while the AI is running. It takes effect from the next instruction (because the system prompt is rebuilt for each instruction).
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
                    return bad(t("最初からあるツールは消せません（オフにはできます）", "Built-in tools cannot be deleted (you can turn them off)"))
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
                        return bad(t("ツールは、名前のリストで送ってください（名前にカンマや改行は使えません）",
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
        """Change the work folder. If name is empty, the workspace itself. With create, make it new."""
        session = self.server.session
        bad = lambda text: self._send(HTTPStatus.BAD_REQUEST, text.encode())  # noqa: E731
        if session.running:
            return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、作業フォルダを変えられません",
                                                     "You cannot change the work folder while the AI is running").encode())
        name = str(body.get("name") or "").strip()
        target = session.root
        if name:
            if not FOLDER_NAME.fullmatch(name) or name.casefold() in PART_FOLDERS:  # casefold: toolſ is also treated as tools
                return bad(t("フォルダの名前に使えるのは、文字と数字と「-」「_」と空白です（50文字まで）",
                             "A folder name may use letters, digits, \"-\", \"_\" and spaces (up to 50 characters)"))
            try:
                target = resolve_in_workspace(session.root, name)  # if it points outside through a link, reject it here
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
            target = session.root / folders.real(target).name  # match the spelling on disk (even if Weather is typed, it goes to the weather conversation)
        return self._switch(target)

    def _switch(self, target: Path) -> None:
        """Change the work folder and return the answer. Files of the previous folder can no longer be touched, so the conversation also switches to that folder's."""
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

    # ── Local projects (folders outside the workspace) ──

    def _checked(self, path) -> Path | None:
        """If it is a folder that may be chosen, its location. If not, return the reason and None."""
        try:
            return folders.check(path if isinstance(path, str) else "", root=self.server.session.root)
        except folders.FolderError as e:
            self._send(HTTPStatus.BAD_REQUEST, str(e).encode())
            return None

    def _look(self, body: dict) -> None:
        """Show the content before choosing (changes nothing)."""
        path = self._checked(body.get("path"))
        if path is None:
            return None
        known = any(p["path"] == str(path) for p in folders.projects())
        return self._json({"path": str(path), "name": path.name, "git": folders.has_git(path), "known": known, "agents_md": folders.rules(path)})

    def _project_folder(self, body: dict) -> None:
        """Make a local project the work folder. The first time, it needs the mark that a person confirmed (confirm) and whether to make it follow AGENTS.md."""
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
            if path == session.workspace:  # the folder does not change, so only tell the screen what was decided
                session.emit("folder", {"agent": "main"})
        return self._switch(path)

    def _decide(self, path: Path, rules: dict | None, decision) -> bool:
        """Remember whether to make it follow AGENTS.md. Refuse if the content a person saw (SHA-256) differs from the current content."""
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
        """Decide again whether to make the current local project's AGENTS.md followed."""
        session = self.server.session
        if not session.outside:
            return self._send(HTTPStatus.BAD_REQUEST, t("手元のプロジェクトを選んでいるときだけ、決められます",
                                                        "You can decide this only while a local project is chosen").encode())
        if not folders.still(session.workspace, root=session.root):
            return self._send(HTTPStatus.CONFLICT, t("作業フォルダが、見つからないか、選んだときと変わりました。選び直してください",
                                                     "The work folder is missing or has changed since you chose it. Choose it again").encode())
        if not self._decide(session.workspace, folders.rules(session.workspace), body):
            return None
        session.emit("folder", {"agent": "main"})  # redraw the door descriptions in other tabs too
        return self._json({"ok": True})

    def _forget(self, body: dict) -> None:
        """Remove it from the list. If it is the current folder, go back to the workspace. The conversation file is kept (if chosen again, you can continue where you left off)."""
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
        """Open the OS's folder-choosing window and wait until a folder is chosen. Only one window at a time."""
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
        """Open the work folder, or a file inside it, with the OS."""
        session = self.server.session
        path = body.get("path")
        try:
            if not path:
                target, reveal = session.workspace, session.outside  # for a local project, do not open it; only show where it is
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
        """Where the browser comes back to from the ChatGPT login. Show the result on a small page, and tell Rudinex's screen too."""
        result = chatgpt.finish_login({k: v[0] for k, v in parse_qs(query).items()})
        if result["ok"] and result["plan"]:  # once logged in, run on the ChatGPT plan as is (same as when an API key is saved)
            save_env(self.server.env_path, RUDINEX_OPENAI_AUTH="chatgpt")
            self.server.session.fit_model()
        if result["message"] != chatgpt.NOT_OURS:  # a return that does not match (such as a tab reload) must not overwrite the screen's notice
            self.server.session.emit("chatgpt_login", {"agent": "main", **result})
        self._send(200, CALLBACK_PAGE.format(lang=t("ja", "en"), message=html.escape(result["message"])).encode(), "text/html; charset=utf-8")

    def _settings(self, body: dict) -> None:
        """Change the settings. Check everything first, then change (do not leave a half-changed state)."""
        session, env_path = self.server.session, self.server.env_path
        bad = lambda text: self._send(HTTPStatus.BAD_REQUEST, text.encode())  # noqa: E731
        if "model" in body and body["model"] not in available_models():  # accept nothing but the models that were decided
            return bad(t("そのモデルは選べません", "That model is not available"))
        lang, key, auth, openai_key = body.get("lang"), body.get("api_key"), body.get("auth"), body.get("openai_key")
        openai_method, anthropic_key = body.get("openai_auth"), body.get("anthropic_key")
        project = body.get("project")
        if lang is not None and lang not in LANGS:
            return bad(t("その言語は選べません", "That language is not available"))
        reset_samples = body.get("reset_samples", [])
        if not isinstance(reset_samples, list) or not all(isinstance(n, str) for n in reset_samples):
            return bad(t("元に戻すサンプルは、名前のリストで送ってください", "Send the samples to reset as a list of names"))
        new_limits = None
        if "limits" in body:
            if session.running:  # if it changes while running, you cannot tell from where it took effect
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
                return bad(t("それはサンプルのプロジェクト ID です。Google Cloud のコンソールで、自分のプロジェクトの ID を確かめてください",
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

        if anthropic_key is not None:
            if session.running:
                return self._send(HTTPStatus.CONFLICT, t("AI が動いている間は、キーを変えられません",
                                                         "You cannot change the key while the AI is running").encode())
            anthropic_key = anthropic_key.strip() if isinstance(anthropic_key, str) else ""
            if not API_KEY_FORM.fullmatch(anthropic_key):
                return bad(t("API キーの形が正しくありません。コピーし直して、もう一度貼り付けてください",
                             "That does not look like an API key. Copy it again and paste it once more"))

        if "model" in body:
            session.settings["model"] = body["model"]
        if "confirm_write" in body:
            session.settings["confirm_write"] = bool(body["confirm_write"])
        if lang is not None:
            session.settings["lang"] = lang
            save_env(env_path, RUDINEX_LANG=lang)
        edited = []
        if lang is not None or reset_samples:  # the samples' descriptions follow the language (edited ones only those named)
            edited = switch_samples(session.root, session.settings["lang"] or "ja", reset=reset_samples)
            for kind in ("skills", "agents"):
                session.emit("parts_changed", {"agent": "main", "kind": kind})
        if openai_key is not None:  # once a key is entered, run with that key (same as the Gemini key)
            save_env(env_path, OPENAI_API_KEY=openai_key, RUDINEX_OPENAI_AUTH=openai_method or "api_key")
            session.fit_model()
        if openai_method is not None:
            save_env(env_path, RUDINEX_OPENAI_AUTH=openai_method)
            session.fit_model()
        if anthropic_key is not None:  # Claude has only the API key connection
            save_env(env_path, ANTHROPIC_API_KEY=anthropic_key)
        if new_limits:
            session.settings["limits"] = {**session.settings["limits"], **new_limits}
            save_env(env_path, **{limits.LIMITS[name].env: str(value) for name, value in new_limits.items()})
        if key is not None:  # once a key is entered, run with that key
            save_env(env_path, GEMINI_API_KEY=key, GOOGLE_GENAI_USE_VERTEXAI="false")
            reset_client()
        elif project is not None:  # once a project ID is entered, run with the Google Cloud method
            save_env(env_path, GOOGLE_CLOUD_PROJECT=project, GOOGLE_GENAI_USE_VERTEXAI="true")
            reset_client()
        elif auth is not None:
            save_env(env_path, GOOGLE_GENAI_USE_VERTEXAI="true" if auth == "vertex" else "false")
            reset_client()
        return self._json({"ok": True, "settings": session.settings, "edited": edited})
        self._send(HTTPStatus.NOT_FOUND)


WINDOWS = os.name == "nt"


class RudinexServer(ThreadingHTTPServer):
    request_queue_size = 128  # length of the queue waiting to connect. With the default of 5, it overflows when the screen loads many pictures at once, and pictures go missing
    daemon_threads = True  # do not wait for SSE threads when shutting down

    def __init__(self, port: int, workspace: Path, token: str, env_path: Path | None = None):
        # a setting to reuse the same port right after a restart. On Windows it would also stack onto the same port as a running Rudinex, so it is not used
        self.allow_reuse_address = not WINDOWS
        super().__init__(("127.0.0.1", port), Handler)
        self.token = token
        self.pick_lock = threading.Lock()  # so two folder-choosing windows are not opened
        self.env_path = env_path  # the .env that settings are written to (if None, change only while running)
        self.session = Session(workspace)
        real_port = self.server_address[1]
        self.session.port = real_port
        self.allowed_hosts = {f"127.0.0.1:{real_port}", f"localhost:{real_port}"}


    def server_close(self) -> None:
        """At shutdown. Also stop running commands and the programs of external servers (if the port could not be used, there is no session yet)."""
        if session := getattr(self, "session", None):
            session.stop.set()  # signal first, so the next command is not started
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
    print(both("作業フォルダ", "Workspace") + f": {workspace}")
    print(both("画面", "Screen") + f": {url}")
    print(both("終了するには Ctrl+C を押してください。", "Press Ctrl+C to stop."))
    if not args.no_browser:
        webbrowser.open(url)
    for name in ("SIGTERM", "SIGHUP"):  # so that the finally below is also passed through when stopped, or when the terminal is closed
        if hasattr(signal, name) and signal.getsignal(getattr(signal, name)) != signal.SIG_IGN:  # ones ignored by nohup are left as is
            signal.signal(getattr(signal, name), lambda *_: sys.exit(0))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n" + both("終了します。", "Stopping."))
    finally:
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):  # even if pressed again because we could not wait, finish stopping the external servers' programs
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_IGN)
        server.server_close()
