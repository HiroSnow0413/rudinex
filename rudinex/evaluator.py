"""Evaluator: when the AI says it has finished, Rudinex runs a check command (such as the tests) and, if it fails, has the AI fix it.

The check command is set by a person for each work folder and kept in ~/.config/rudinex/evaluator.json.
It is out of reach of the AI's tools, so the AI cannot rewrite what counts as passing.
The command runs through run_command, so the same guards apply (the danger watch, approval, [Allow all], the result length).
The loop that uses it is in agent.py (run_agent).
"""

import json
import re
from dataclasses import replace
from pathlib import Path

from rudinex import store
from rudinex.lang import t
from rudinex.tools import ToolEnv, run_tool

PATH = Path.home() / ".config" / "rudinex" / "evaluator.json"
MAX_CHARS = 1000
PASSED = re.compile(r"\A(?:終了コード|Exit code): 0\n")  # the first line of run_command's result


def _commands() -> dict[str, str]:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        data = None
    commands = data.get("commands") if isinstance(data, dict) else None
    if not isinstance(commands, dict) or not all(isinstance(v, str) for v in commands.values()):
        store.set_aside(PATH)  # keep the broken file so the next save does not overwrite it
        return {}
    return commands


def command(workspace: Path) -> str:
    """The check command for this work folder ("" if none is set)."""
    return _commands().get(str(workspace), "")


def save(workspace: Path, text) -> None:
    """Set the check command for this work folder. An empty one removes it. ValueError's message is shown on screen as is."""
    if not isinstance(text, str) or "\n" in text or "\r" in text or len(text) > MAX_CHARS:
        raise ValueError(t(f"確かめるコマンドは、{MAX_CHARS} 文字までの1行で書いてください。",
                           f"Write the check command on one line, up to {MAX_CHARS} characters."))
    commands = _commands()
    commands.pop(str(workspace), None)
    if text.strip():
        commands[str(workspace)] = text.strip()
    store.write(PATH, {"version": 1, "commands": commands}, ensure_ascii=False, indent=1)


def check(env: ToolEnv, command: str) -> tuple[str, str]:
    """Run the check command. Returns (verdict, output): "passed" (exit code 0), "failed", or "not_run" (declined, or stopped before asking)."""
    answers = []

    def ask(kind: str, detail: dict) -> bool:  # the approval card says this is the evaluator's command, not the AI's
        answers.append(env.ask(kind, {**detail, "evaluator": True}))
        return answers[-1]

    output = run_tool("run_command", {"command": command}, replace(env, ask=ask))
    if not answers or not answers[-1]:
        return "not_run", output
    return ("passed" if PASSED.match(output) else "failed"), output


# Measured with real AIs (docs/design-evaluator.md). Without the second sentence, an AI faced with a contradictory test sometimes wrote a trick that only fools the test
NOTICE = ("（Rudinex の検品の結果です。人の指示ではありません）確かめるコマンドが失敗しました。テストは書き換えずに、コードを直してください。"
          "テストが間違っている、矛盾しているなどで、ふつうのコードでは通せないときは、テストだけを通すごまかしをせず、その理由を伝えてください。\n\n"
          "コマンド: {command}\n{output}")
NOTICE_EN = ("(This is the result of Rudinex's evaluator. It is not an instruction from the person.) The check command failed. "
             "Fix the code without rewriting the tests. If the tests are wrong or contradict each other so that ordinary code cannot pass them, "
             "do not write tricks that only make the tests pass; explain why instead.\n\nCommand: {command}\n{output}")


def notice(command: str, output: str) -> str:
    """The message added to the conversation when the check fails (it goes to the AI as a user turn)."""
    return t(NOTICE, NOTICE_EN).format(command=command, output=output)
