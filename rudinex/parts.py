"""Parts: reads and writes the files for skills, sub-agents and tools.

A skill follows the Agent Skills format (https://agentskills.io). One folder is one skill.
SKILL.md inside it has name and description at the top (frontmatter), followed by the body (the steps).

  workspace/skills/weather-app/SKILL.md
  workspace/skills/weather-app/references/api.md   <- the AI can read it with the file argument of use_skill

The old form (a single file, workspace/skills/weather-app.md) can still be read as before.
Saving on the edit screen moves it to the new form.

A sub-agent has the same form as in Claude Code. One Markdown file is one sub-agent. At the top it has
name, description, tools (the tools it may use; all if empty), model (the same as the parent if empty) and icon, followed by the instructions.

  workspace/agents/checker.md

A tool is JSON. The built-in tools (such as list_files) can only have their description rewritten and be turned on or off,
and only what was changed is written to tools/builtin.json. A new tool is made from a command template.

  workspace/tools/builtin.json
  workspace/tools/count-lines.json   {"name", "description", "parameters": {"path": "…"}, "command": "wc -l {path}", "icon"}
"""

import json
import os
import re
import shlex
import shutil
from pathlib import Path

from rudinex.safety import SandboxError, resolve_in_workspace, secret_file
from rudinex.lang import t

# The name follows the Agent Skills rule (lowercase letters and digits with hyphens; a hyphen cannot come first or last, or twice in a row).
# The folder location is built from the name, so no other characters are accepted
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_DESCRIPTION = 1024
FRONTMATTER = re.compile(r"---\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
MAX_FILES = 200  # ponytail: count up to 200 files inside a skill folder, so a big folder is not fully scanned every time
RULE = ("英小文字（a〜z）と数字とハイフン（-）で 64 文字まで。ハイフンは最初と最後に置けず、2つ続けられません",
        "up to 64 lowercase letters (a-z), digits and hyphens (-); a hyphen cannot come first or last, or twice in a row")
YAML_WORDS = {"y", "n", "yes", "no", "on", "off", "true", "false", "null"}  # Words that stop being text when written without quotes
LINKED = ("workspace の外（リンクの先）にあるので、ここでは書き換えも削除もできません。",
          "It is outside the workspace (behind a link), so it cannot be changed or deleted here.")
NOT_READ = ("（workspace の外を指すリンクか、秘密のファイルの名前なので、読みません）",
            "(not read: it is a link to outside the workspace, or has the name of a secret file)")
AGENT_KEYS = ("name", "description", "tools", "model", "icon")  # Fields Rudinex reads and writes for a sub-agent
# Claude Code tool name -> Rudinex tool name (for sub-agents brought over from Claude Code)
CLAUDE_TOOLS = {"Read": "read_file", "Write": "write_file", "Edit": "edit_file", "MultiEdit": "edit_file",
                "Bash": "run_command", "Glob": "list_files", "LS": "list_files", "Grep": "search_files"}
TOOLS_PLAIN = re.compile(r"[A-Za-z][\w.()*-]*(?:, [A-Za-z][\w.()*-]*)*")  # A tools: value that can be written in YAML without quotes


class PartError(Exception):
    """Raised when a part cannot be saved or deleted. status is an HTTP status code, message is guidance text that can be shown on the screen as is."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def valid_name(name: str) -> bool:
    return len(name) <= 64 and NAME.fullmatch(name) is not None


# ── frontmatter ─────────────────────────────────────────


def _unquote(value: str) -> str:
    """Strip the YAML quotes. "…" is read the same way as a JSON string."""
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except ValueError:
            return value[1:-1]
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _scalar(value: str) -> str:
    """Make a name into the form written in YAML. A name starting with a letter is left as is; others (such as 123 or true, which would be read as a number or boolean instead of text) are wrapped in "…"."""
    plain = re.fullmatch(r"[a-z][a-z0-9.-]*", value) and value not in YAML_WORDS
    return value if plain else json.dumps(value, ensure_ascii=False)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _value(value: str, rest: list[str]) -> str:
    """The value of name: or description:. Also reads forms that span lines (> joins with spaces, | joins with newlines)."""
    lines = [line.strip() for line in rest]
    if value[:1] == ">":
        return " ".join(line for line in lines if line)
    if value[:1] == "|":
        return "\n".join(lines).strip()
    return _unquote(" ".join([value, *(line for line in lines if line)]).strip())


def _children(rest: list[str]) -> dict:
    """The shallowest level of `key: value` lines under metadata:."""
    keyed = [line for line in rest if line.strip()]
    if not keyed:
        return {}
    top = min(map(_indent, keyed))
    return {k.strip(): _unquote(v.strip()) for k, s, v in (line.partition(":") for line in keyed if _indent(line) == top) if s}


def _with_icon(group: list[str], icon: str) -> list[str]:
    """In the group of lines under metadata:, rewrite only the icon: line (the other lines are kept as written)."""
    first, *rest = group
    if first.partition(":")[2].strip():  # If it is written on one line, like metadata: {…}, leave it as is (do not write the icon)
        return group
    while rest and not rest[-1].strip():
        rest.pop()
    top = min((_indent(line) for line in rest if line.strip()), default=2)
    rest = [line for line in rest if not (_indent(line) == top and line.strip().partition(":")[0].strip() == "icon")]
    if icon:
        rest.append(" " * top + f"icon: {_scalar(icon)}")
    return [first, *rest] if any(line.strip() for line in rest) else []  # Drop a metadata: that has no content left


def split_frontmatter(text: str, keys: tuple[str, ...] = ("name", "description")) -> tuple[dict, list[list[str]], str]:
    """Read the frontmatter enclosed by a leading "---" and return (fields, original lines of unknown fields, body).

    It does not read all of YAML (PyYAML is not installed). It reads only the keys fields (normally name and description) and
    the `key: value` lines under metadata:. Values may be quoted or span lines (> or |).
    Other fields (such as license or allowed-tools) and metadata are written back as the original lines when saving.
    """
    text = text.replace("\r\n", "\n")  # So that files made on Windows can be read too
    m = FRONTMATTER.match(text)
    if not m:
        return {}, [], text
    # One field runs from an unindented line to just before the next unindented line.
    # Blank lines also continue the previous field (a description with | or > may have blank lines between paragraphs).
    # An unindented "- Read" also continues the previous field (a YAML list may be written without indentation)
    groups: list[list[str]] = []
    for line in m.group(1).split("\n"):
        if groups and (line[:1] in (" ", "\t") or not line.strip() or line == "-" or line.startswith("- ")):
            groups[-1].append(line)
        else:
            groups.append([line])
    meta: dict = {}
    raw: list[list[str]] = []
    for first, *rest in groups:
        key, sep, value = first.partition(":")
        key, value = key.strip(), value.strip()
        if sep and key in keys:
            meta[key] = _value(value, rest)
            continue
        raw.append([first, *rest])
        if sep and key == "metadata":
            meta["metadata"] = _children(rest)
    return meta, raw, text[m.end():]


def join_frontmatter(name: str, description: str, raw: list[list[str]], icon: str, body: str) -> str:
    """The reverse of split_frontmatter. The description is always wrapped in "…" (so YAML tools outside can read it too)."""
    lines = ["---", f"name: {_scalar(name)}", f"description: {json.dumps(description, ensure_ascii=False)}"]
    has_metadata = False
    for group in raw:
        if group[0].partition(":")[0].strip() == "metadata":
            has_metadata = True
            group = _with_icon(group, icon)
        lines += group
    if icon and not has_metadata:
        lines += ["metadata:", f"  icon: {_scalar(icon)}"]
    return "\n".join(lines) + "\n---\n" + body


# ── Skills ──────────────────────────────────────────────


def _files(folder: Path) -> list[str]:
    """The files in a skill folder other than SKILL.md (excluding hidden files and anything inside a hidden folder such as .git)."""
    found = []
    for here, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for n in sorted(names):
            rel = (Path(here).relative_to(folder) / n).as_posix()
            if not n.startswith(".") and rel != "SKILL.md":
                found.append(rel)
                if len(found) == MAX_FILES:
                    return sorted(found)
    return sorted(found)


def read_part(root: Path, file: Path) -> str | None:
    """The content of a part to hand to the AI (skill, sub-agent, AGENTS.md). None, without reading, if it is a link pointing outside root or to a secret file.

    git carries links as they are. If an imported skill's SKILL.md is a link to ~/.aws/credentials, it would reach the AI without approval.
    """
    try:
        target = resolve_in_workspace(root, file.relative_to(root).as_posix())
    except SandboxError:
        return None
    if secret_file(target.relative_to(root.resolve()).as_posix()):
        return None
    # -sig: skip a leading BOM. Characters that are not UTF-8 become "�" (so one bad file does not make the whole list unreadable)
    return target.read_text(encoding="utf-8-sig", errors="replace")


def _read_skill(root: Path, file: Path, folder: Path | None) -> dict:
    text = read_part(root, file)
    outside = text is None
    meta, raw, body = ({"description": t(*NOT_READ)}, [], t(*NOT_READ)) if outside else split_frontmatter(text)
    metadata = meta.get("metadata", {})
    icon = metadata.get("icon", "")
    return {
        # In the folder form, the name is the folder's name (by the Agent Skills rule, it is the same as name)
        "name": folder.name if folder else meta.get("name") or file.stem,
        "description": meta.get("description", ""),
        "body": body,
        "icon": icon if valid_name(icon) else "",  # The screen builds the icon's location from it, so anything not shaped like a name is not used
        "files": _files(folder) if folder and not outside else [],
        "outside": outside,  # Not read (a link pointing outside)
        "legacy": folder is None,
        "dir": folder,
        "path": file,
        "raw": raw,
    }


def load_skills(root: Path) -> dict[str, dict]:
    """Read the skills in root/skills/ and return {name: content} in name order."""
    folder = root / "skills"
    skills: dict[str, dict] = {}
    if not folder.is_dir():
        return skills
    for path in sorted(folder.iterdir()):
        if path.name.startswith("."):  # Files such as the "._name" ones macOS makes are not skills
            continue
        if path.is_dir() and (path / "SKILL.md").is_file():
            skills[path.name] = _read_skill(root, path / "SKILL.md", path)  # Even if an old-form skill with the same name exists, this one is used
        elif path.is_file() and path.suffix == ".md":
            skill = _read_skill(root, path, None)
            skills.setdefault(skill["name"], skill)
    return dict(sorted(skills.items()))


def _inside(root: Path, rel: str) -> Path:
    try:
        return resolve_in_workspace(root, rel)
    except SandboxError:
        raise PartError(400, t(*LINKED)) from None


def _check(noun: tuple[str, str], name: str, description: str, create: bool, old: dict | None) -> str:
    """Check the name and description and return the description made into one line. noun is a pair like the Japanese and English words for "skill"."""
    if not valid_name(name):
        if create:
            raise PartError(400, t(f"名前は、{RULE[0]}。", f"Name: {RULE[1]}."))
        raise PartError(400, t(f"「{name}」は名前の決まり（{RULE[0]}）に合わないので、ここでは保存できません。"
                               "ファイルやフォルダの名前と、中の name: を直してから、開き直してください。",
                               f"\"{name}\" does not follow the naming rule ({RULE[1]}), so it cannot be saved here. "
                               "Fix the file or folder name and the name: inside, then open it again."))
    description = re.sub(r"\s*\n\s*", " ", description).strip()  # It becomes one line in the list, so line breaks are turned into spaces
    if not 1 <= len(description) <= MAX_DESCRIPTION:
        raise PartError(400, t(f"説明は 1〜{MAX_DESCRIPTION} 文字で書いてください。AI はこの説明を読んで、{noun[0]}を使うかを決めます。",
                               f"Write a description of 1 to {MAX_DESCRIPTION} characters. The AI reads it to decide whether to use the {noun[1]}."))
    if create and old:
        raise PartError(409, t(f"{name} という{noun[0]}はもうあります。", f"A {noun[1]} named {name} already exists."))
    if not create and not old:
        raise PartError(404, t(f"{name} という{noun[0]}はありません。ほかの画面で消されたのかもしれません。",
                               f"There is no {noun[1]} named {name}. It may have been deleted in another window."))
    return description


def save_skill(root: Path, *, name: str, description: str, body: str, icon: str, create: bool) -> None:
    """Write a skill to root/skills/<name>/SKILL.md. If create, make it new; otherwise rewrite it."""
    old = load_skills(root).get(name) if valid_name(name) else None
    description = _check(("スキル", "skill"), name, description, create, old)
    if old and (old["outside"] or (old["dir"] or old["path"]).is_symlink()):
        raise PartError(400, t(*LINKED))  # Writing would make it a different skill from the one the link points to
    folder = root / "skills" / name
    if (old is None or old["legacy"]) and (folder.exists() or folder.is_symlink()):
        # Do not mix into a folder without SKILL.md or one that differs only in letter case (deleting would remove the other files inside too)
        raise PartError(409, t(f"skills の中に、{name} というフォルダがもうあります（大文字と小文字だけが違うものも同じとみなします）。"
                               "別の名前にするか、そのフォルダを片づけてください。",
                               f"skills already has a folder named {name} (names that differ only in upper and lower case count as the same). "
                               "Choose another name, or move that folder away."))
    target = _inside(root, f"skills/{name}/SKILL.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(join_frontmatter(name, description, old["raw"] if old else [], icon, body), encoding="utf-8")
    if old and old["legacy"]:
        old["path"].unlink()  # It was moved to the new form, so delete the old file


def delete_skill(root: Path, name: str) -> None:
    """Delete a skill. In the folder form, delete it together with the files inside."""
    skill = load_skills(root).get(name)
    if skill is None:
        raise PartError(404, t(f"{name} というスキルはありません。ほかの画面で消されたのかもしれません。",
                               f"There is no skill named {name}. It may have been deleted in another window."))
    while skill is not None:
        path = skill["dir"] or skill["path"]
        if path.is_symlink():
            raise PartError(400, t(*LINKED))
        _inside(root, path.relative_to(root).as_posix())
        if skill["dir"]:
            shutil.rmtree(path)
        else:
            path.unlink()
        skill = load_skills(root).get(name)  # If an old form with the same name was hidden, delete that too (so it does not come back with the old content)


# ── Sub-agents ───────────────────────────────────────────


def _names(text: str) -> list[str]:
    """Turn the tools: value into a list of names. Reads "Read, Grep", "[Read, Grep]" and "- Read" on separate lines."""
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    parts = text[2:].split(" - ") if text.startswith("- ") else text.split(",")
    return [_unquote(part.strip()) for part in parts if part.strip()]


def map_tools(names: list[str], known: list[str]) -> tuple[list[str], list[str]]:
    """Read a sub-agent's tools as Rudinex tool names. Returns (tools it can use, names Rudinex does not have).

    Claude Code names (such as Read) are mapped with CLAUDE_TOOLS. A form like "Bash(git:*)" is read by the name before the parenthesis.
    """
    found, unknown = [], []
    for name in names:
        base = name.split("(")[0].strip()
        tool = base if base in known else CLAUDE_TOOLS.get(base)
        if tool in known:
            if tool not in found:
                found.append(tool)
        else:
            unknown.append(name)
    return found, unknown


def load_agents(root: Path) -> dict[str, dict]:
    """Read root/agents/*.md and return {name: content} in name order. The name is the file name (without extension)."""
    folder = root / "agents"
    agents: dict[str, dict] = {}
    if not folder.is_dir():
        return agents
    for path in sorted(folder.glob("*.md")):
        if not path.is_file() or path.name.startswith("."):  # Files such as the "._name" ones macOS makes are not sub-agents
            continue
        text = read_part(root, path)
        meta, raw, body = ({"description": t(*NOT_READ)}, [], t(*NOT_READ)) if text is None else split_frontmatter(text, AGENT_KEYS)
        icon = meta.get("icon", "")
        agents[path.stem] = {
            "description": meta.get("description", ""),
            "body": body,
            "outside": text is None,
            "tools": _names(meta.get("tools", "")),
            "model": meta.get("model", ""),
            "icon": icon if valid_name(icon) else "",
            "path": path,
            "raw": raw,
        }
    return agents


def join_agent(name: str, description: str, tools: list[str], model: str, icon: str, raw: list[list[str]], body: str) -> str:
    """Build the content of a sub-agent file. tools, model and icon are not written if empty."""
    lines = ["---", f"name: {_scalar(name)}", f"description: {json.dumps(description, ensure_ascii=False)}"]
    if tools:
        value = ", ".join(tools)
        plain = TOOLS_PLAIN.fullmatch(value) and value.lower() not in YAML_WORDS
        lines.append(f"tools: {value if plain else json.dumps(value, ensure_ascii=False)}")
    if model:
        lines.append(f"model: {_scalar(model)}")
    if icon:
        lines.append(f"icon: {_scalar(icon)}")
    for group in raw:
        lines += group
    return "\n".join(lines) + "\n---\n" + body


def save_agent(root: Path, *, name: str, description: str, body: str, icon: str, tools: list[str], model: str, create: bool) -> None:
    """Write a sub-agent to root/agents/<name>.md. If create, make it new; otherwise rewrite it."""
    old = load_agents(root).get(name) if valid_name(name) else None
    description = _check(("サブエージェント", "sub-agent"), name, description, create, old)
    if old and old["path"].is_symlink():
        raise PartError(400, t(*LINKED))
    path = root / "agents" / f"{name}.md"
    if old is None and (path.exists() or path.is_symlink()):  # Do not overwrite a file that differs only in letter case
        raise PartError(409, t(f"agents の中に、{name}.md というファイルがもうあります（大文字と小文字だけが違うものも同じとみなします）。"
                               "別の名前にしてください。",
                               f"agents already has a file named {name}.md (names that differ only in upper and lower case count as the same). "
                               "Choose another name."))
    target = _inside(root, f"agents/{name}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(join_agent(name, description, tools, model, icon, old["raw"] if old else [], body), encoding="utf-8")


def delete_agent(root: Path, name: str) -> None:
    agent = load_agents(root).get(name)
    if agent is None:
        raise PartError(404, t(f"{name} というサブエージェントはありません。ほかの画面で消されたのかもしれません。",
                               f"There is no sub-agent named {name}. It may have been deleted in another window."))
    if agent["path"].is_symlink():
        raise PartError(400, t(*LINKED))
    _inside(root, f"agents/{agent['path'].name}").unlink()


# ── Samples ──────────────────────────────────────────

SAMPLES = Path(__file__).parent / "samples"  # The samples in workspace/, in ja/ (the same as in git) and en/


def _samples(lang: str) -> dict[tuple[str, str], tuple[str, str]]:
    """(kind, name) → (description, steps or instructions) of the samples in lang."""
    parts = {"skills": load_skills(SAMPLES / lang), "agents": load_agents(SAMPLES / lang)}
    return {(kind, name): (p["description"], p["body"]) for kind, found in parts.items() for name, p in found.items()}


def switch_samples(root: Path, lang: str, reset: list[str] = ()) -> list[str]:
    """Rewrite the samples' description and steps (instructions for the agent), and AGENTS.md, into lang.
    Return the names the user changed (left as is unless named in reset)."""
    skills, agents = load_skills(root), load_agents(root)
    ja, en = _samples("ja"), _samples("en")
    edited = []
    for (kind, name), want in (en if lang == "en" else ja).items():
        part = (skills if kind == "skills" else agents).get(name)
        if not part or part["outside"] or (part.get("dir") or part["path"]).is_symlink():
            continue  # deleted, or a link (cannot be saved here)
        now = (part["description"], part["body"])
        if now == want:
            continue  # already in this language
        if now not in (ja[kind, name], en[kind, name]) and name not in reset:
            edited.append(name)
            continue
        try:
            if kind == "skills":
                save_skill(root, name=name, description=want[0], body=want[1], icon=part["icon"], create=False)
            else:
                save_agent(root, name=name, description=want[0], body=want[1], icon=part["icon"],
                           tools=part["tools"], model=part["model"], create=False)
        except (PartError, OSError):
            pass  # a link, an old-form clash or a file that cannot be written: leave it, as the edit screen would refuse it too
    rules = root / "AGENTS.md"  # the rules in every system prompt: compared as a whole file (CRLF from a checkout is not an edit)
    if rules.is_file() and not rules.is_symlink():
        now = rules.read_bytes().replace(b"\r\n", b"\n")
        want = (SAMPLES / lang / "AGENTS.md").read_bytes()
        other = (SAMPLES / ("ja" if lang == "en" else "en") / "AGENTS.md").read_bytes()
        if now != want and now != other and "AGENTS.md" not in reset:
            edited.append("AGENTS.md")
        elif now != want:
            try:
                rules.write_bytes(want)
            except OSError:
                pass
    return edited


# ── Tools ───────────────────────────────────────────────

PARAM_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")  # A parameter name. {tools} is a fixed name, so it cannot be used
PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")  # Only {lowercase letters} is a parameter. Other { } (such as awk's {print $1}) are passed as is
MAX_PARAMS = 10
MAX_COMMAND = 500


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):  # RecursionError: deeply nested JSON
        return None
    return data if isinstance(data, dict) else None


def load_builtin(root: Path) -> dict[str, dict]:
    """tools/builtin.json: only what was changed in the built-in tools, {name: {"description"?, "enabled"?: False}}.

    Broken parts are skipped (the built-in tools then work as originally defined).
    """
    out = {}
    for name, value in (_read_json(root / "tools" / "builtin.json") or {}).items():
        entry = {}
        if isinstance(value, dict):
            if isinstance(value.get("description"), str) and value["description"].strip():
                entry["description"] = value["description"].strip()
            if value.get("enabled") is False:
                entry["enabled"] = False
        if entry:
            out[name] = entry
    return out


def save_builtin(root: Path, *, name: str, description: str, enabled: bool, builtin_names: list[str]) -> None:
    """Write the description and on/off state of a built-in tool. If the description is empty and it is on, restore the original (remove it from the file)."""
    if name not in builtin_names:
        raise PartError(404, t(f"{name} という、最初からあるツールはありません。", f"There is no built-in tool named {name}."))
    description = description.strip()
    if len(description) > MAX_DESCRIPTION:
        raise PartError(400, t(f"説明は {MAX_DESCRIPTION} 文字までにしてください。", f"Keep the description to {MAX_DESCRIPTION} characters."))
    data = load_builtin(root)
    entry = {**({"description": description} if description else {}), **({} if enabled else {"enabled": False})}
    if entry:
        data[name] = entry
    else:
        data.pop(name, None)
    target = _inside(root, "tools/builtin.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _check_params(parameters) -> None:
    if not isinstance(parameters, dict) or len(parameters) > MAX_PARAMS:
        raise PartError(400, t(f"引数は {MAX_PARAMS} 個までです。", f"Up to {MAX_PARAMS} arguments."))
    for key, value in parameters.items():
        if not PARAM_NAME.fullmatch(key) or key == "tools":
            raise PartError(400, t(f"引数の名前（{key}）は、英小文字で始め、英小文字と数字と _ で 32 文字までにしてください（tools は使えません）。",
                                   f"An argument name ({key}) must start with a lowercase letter and use up to 32 lowercase letters, digits and _ (tools cannot be used)."))
        if not isinstance(value, str) or len(value) > 200:
            raise PartError(400, t(f"引数 {key} の説明は、200 文字までの文字にしてください。",
                                   f"The description of argument {key} must be a string of up to 200 characters."))


def check_template(command, parameters: dict) -> list[str]:
    """Check a command template and return it split into words. PartError if it breaks the rules.

    - {param_name} can be used only as a whole word (the value becomes exactly one argument and does not go through a shell, so it cannot add other commands)
    - {tools} is the location of workspace/tools/. It can be used inside a word too (it is a fixed place the AI cannot change)
    - The first word (the program to run) cannot use a parameter, because the AI could then choose which program runs
    - The program is a name (wc), {tools}/..., or an absolute path. Files in the work folder are not allowed, because the AI can rewrite them
    """
    if not isinstance(command, str) or not command.strip():
        raise PartError(400, t("コマンドのテンプレートを書いてください（例：wc -l {path}）。", "Write a command template (for example: wc -l {path})."))
    if len(command) > MAX_COMMAND:
        raise PartError(400, t(f"コマンドのテンプレートは {MAX_COMMAND} 文字までです。", f"A command template can be up to {MAX_COMMAND} characters."))
    try:
        words = shlex.split(command)
    except ValueError:
        raise PartError(400, t("コマンドのテンプレートの引用符が閉じていません。", "A quote in the command template is not closed.")) from None
    program = words[0] if words else ""
    if ("/" in program or "\\" in program) and not (program.startswith(("{tools}", "/")) or os.path.isabs(program)):
        raise PartError(400, t("動かすプログラムは、名前（例：wc）か、{tools}/…（workspace/tools/ の中）か、絶対パスで書いてください。"
                               "作業フォルダの中のファイルは、AI が書き換えられるためです。",
                               "Write the program to run as a name (for example: wc), as {tools}/… (inside workspace/tools/), or as an absolute path. "
                               "Files in the work folder can be changed by the AI."))
    used = set()
    for i, word in enumerate(words):
        for name in PLACEHOLDER.findall(word):
            if name == "tools":
                continue
            if name not in parameters:
                raise PartError(400, t(f"テンプレートの {{{name}}} は、引数にありません。", f"{{{name}}} in the template is not an argument."))
            if word != f"{{{name}}}":
                raise PartError(400, t(f"{{{name}}} は、語の一部には書けません（{word}）。前後をスペースで区切って、1つの語にしてください。",
                                       f"{{{name}}} cannot be part of a word ({word}). Put spaces around it so it is a word by itself."))
            if i == 0:
                raise PartError(400, t("最初の語（動かすプログラム）に、引数は使えません。", "The first word (the program to run) cannot use an argument."))
            used.add(name)
    unused = [p for p in parameters if p not in used]
    if unused:
        raise PartError(400, t(f"引数 {', '.join(unused)} が、テンプレートで使われていません。",
                               f"The arguments {', '.join(unused)} are not used in the template."))
    return words


def load_custom_tools(root: Path) -> dict[str, dict]:
    """Read a new tool from tools/<name>.json. A file that breaks the rules is not made a tool (for example one edited by hand)."""
    folder = root / "tools"
    tools: dict[str, dict] = {}
    if not folder.is_dir():
        return tools
    for path in sorted(folder.glob("*.json")):
        name = path.stem
        if name == "builtin" or not path.is_file() or not valid_name(name) or not name[0].isalpha():
            continue
        data = _read_json(path)
        if data is None or not isinstance(data.get("description"), str):
            continue
        params, command, icon = data.get("parameters", {}), data.get("command"), data.get("icon", "")
        try:
            _check_params(params)
            check_template(command, params)
        except PartError:
            continue
        tools[name] = {"description": data["description"], "parameters": params, "command": command,
                       "icon": icon if isinstance(icon, str) and valid_name(icon) else "", "path": path}
    return tools


def save_custom_tool(root: Path, *, name: str, description: str, parameters: dict, command: str, icon: str,
                     create: bool, reserved: list[str]) -> None:
    """Write a new tool to root/tools/<name>.json. reserved is the names of the built-in tools."""
    if name in reserved or name == "builtin":
        raise PartError(409, t(f"{name} は、最初からあるツールの名前なので使えません。", f"{name} is the name of a built-in tool, so it cannot be used."))
    if valid_name(name) and not name[0].isalpha():
        raise PartError(400, t("ツールの名前は、英字で始めてください（AI に渡すツールの名前の決まり）。",
                               "Start the tool name with a letter (a rule for tool names given to the AI)."))
    old = load_custom_tools(root).get(name) if valid_name(name) else None
    description = _check(("ツール", "tool"), name, description, create, old)
    _check_params(parameters)
    check_template(command, parameters)
    path = root / "tools" / f"{name}.json"
    if old and old["path"].is_symlink():
        raise PartError(400, t(*LINKED))
    if old is None and (path.exists() or path.is_symlink()):
        raise PartError(409, t(f"tools の中に、{name}.json というファイルがもうあります（大文字と小文字だけが違うものも同じとみなします）。",
                               f"tools already has a file named {name}.json (names that differ only in upper and lower case count as the same)."))
    target = _inside(root, f"tools/{name}.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    data = {"name": name, "description": description, "parameters": parameters, "command": command, "icon": icon}
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def delete_custom_tool(root: Path, name: str) -> None:
    tool = load_custom_tools(root).get(name)
    if tool is None:
        raise PartError(404, t(f"{name} というツールはありません。最初からあるツールは消せません（オフにはできます）。",
                               f"There is no tool named {name}. Built-in tools cannot be deleted (you can turn them off)."))
    if tool["path"].is_symlink():
        raise PartError(400, t(*LINKED))
    _inside(root, f"tools/{tool['path'].name}").unlink()
