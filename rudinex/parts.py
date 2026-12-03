"""部品：スキル、サブエージェント、道具のファイルを読み書きする。

スキルは Agent Skills（https://agentskills.io）の形です。フォルダ1つがスキル1つで、
中の SKILL.md の先頭（frontmatter）に name と description を、そのあとに本文（手順）を書きます。

  workspace/skills/weather-app/SKILL.md
  workspace/skills/weather-app/references/api.md   ← AI は use_skill の file で読める

前の形（workspace/skills/weather-app.md の1ファイル）も、これまでどおり読めます。
編集画面で保存すると、新しい形に移します。

サブエージェントは Claude Code と同じ形です。Markdown 1つがサブエージェント1つで、先頭に
name、description、tools（使える道具。空ならすべて）、model（空なら親と同じ）、icon を、そのあとに指示を書きます。

  workspace/agents/checker.md

道具は JSON です。最初からある道具（list_files など）は、説明の書き換えとオン・オフだけができ、
変えたところだけを tools/builtin.json に書きます。新しい道具は、コマンドのひな形で作ります。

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

# 名前は Agent Skills の決まり（英小文字と数字とハイフン。ハイフンは最初と最後に置けず、2つ続けられない）。
# 名前からフォルダの場所を作るので、ほかの文字は受け付けない
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_DESCRIPTION = 1024
FRONTMATTER = re.compile(r"---\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
MAX_FILES = 200  # ponytail: スキルのフォルダの中のファイルは 200 個まで数える。大きなフォルダを毎回すべて見ないため
RULE = ("英小文字（a〜z）と数字とハイフン（-）で 64 文字まで。ハイフンは最初と最後に置けず、2つ続けられません",
        "up to 64 lowercase letters (a-z), digits and hyphens (-); a hyphen cannot come first or last, or twice in a row")
YAML_WORDS = {"y", "n", "yes", "no", "on", "off", "true", "false", "null"}  # 引用符なしで書くと、文字でなくなる言葉
LINKED = ("workspace の外（リンクの先）にあるので、ここでは書き換えも削除もできません。",
          "It is outside the workspace (behind a link), so it cannot be changed or deleted here.")
NOT_READ = ("（workspace の外を指すリンクか、秘密のファイルの名前なので、読みません）",
            "(not read: it is a link to outside the workspace, or has the name of a secret file)")
AGENT_KEYS = ("name", "description", "tools", "model", "icon")  # サブエージェントで Rudinex が読み書きする項目
# Claude Code の道具の名前 → Rudinex の道具の名前（Claude Code から持ち込んだサブエージェントのため）
CLAUDE_TOOLS = {"Read": "read_file", "Write": "write_file", "Edit": "edit_file", "MultiEdit": "edit_file",
                "Bash": "run_command", "Glob": "list_files", "LS": "list_files", "Grep": "search_files"}
TOOLS_PLAIN = re.compile(r"[A-Za-z][\w.()*-]*(?:, [A-Za-z][\w.()*-]*)*")  # 引用符なしで YAML に書ける tools: の値


class PartError(Exception):
    """部品を保存・削除できないとき。status は HTTP の番号、message は画面にそのまま出せる日本語の案内。"""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def valid_name(name: str) -> bool:
    return len(name) <= 64 and NAME.fullmatch(name) is not None


# ── frontmatter ─────────────────────────────────────────


def _unquote(value: str) -> str:
    """YAML の引用符を外す。"…" は JSON の文字列と同じ書き方として読む。"""
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except ValueError:
            return value[1:-1]
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _scalar(value: str) -> str:
    """名前を YAML に書く形にする。英字で始まる名前はそのまま、ほか（123 や true のように、文字でなく数や真偽に読まれるもの）は "…" で囲む。"""
    plain = re.fullmatch(r"[a-z][a-z0-9.-]*", value) and value not in YAML_WORDS
    return value if plain else json.dumps(value, ensure_ascii=False)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _value(value: str, rest: list[str]) -> str:
    """name: や description: の値。行をまたぐ書き方（> は空白で、| は改行でつなぐ）も読む。"""
    lines = [line.strip() for line in rest]
    if value[:1] == ">":
        return " ".join(line for line in lines if line)
    if value[:1] == "|":
        return "\n".join(lines).strip()
    return _unquote(" ".join([value, *(line for line in lines if line)]).strip())


def _children(rest: list[str]) -> dict:
    """metadata: の下の、いちばん浅い段の「key: value」。"""
    keyed = [line for line in rest if line.strip()]
    if not keyed:
        return {}
    top = min(map(_indent, keyed))
    return {k.strip(): _unquote(v.strip()) for k, s, v in (line.partition(":") for line in keyed if _indent(line) == top) if s}


def _with_icon(group: list[str], icon: str) -> list[str]:
    """metadata: の行のまとまりの、icon: の行だけを書き換える（ほかの行は書いてあったとおりに残す）。"""
    first, *rest = group
    if first.partition(":")[2].strip():  # metadata: {…} のように1行で書いてあれば、そのまま（アイコンは書かない）
        return group
    while rest and not rest[-1].strip():
        rest.pop()
    top = min((_indent(line) for line in rest if line.strip()), default=2)
    rest = [line for line in rest if not (_indent(line) == top and line.strip().partition(":")[0].strip() == "icon")]
    if icon:
        rest.append(" " * top + f"icon: {_scalar(icon)}")
    return [first, *rest] if any(line.strip() for line in rest) else []  # 中身がなくなった metadata: は消す


def split_frontmatter(text: str, keys: tuple[str, ...] = ("name", "description")) -> tuple[dict, list[list[str]], str]:
    """先頭の「---」で囲まれた frontmatter を読み、(項目, 知らない項目の元の行, 本文) を返す。

    YAML をすべて読むわけではありません（PyYAML を入れないため）。読むのは keys の項目（ふつうは name と description）と、
    metadata: の下の「key: value」だけ。値は、引用符や、行をまたぐ書き方（> や |）も読みます。
    ほかの項目（license や allowed-tools など）と metadata は、保存するときに元の行のまま書き戻します。
    """
    text = text.replace("\r\n", "\n")  # Windows で作ったファイルも読めるように
    m = FRONTMATTER.match(text)
    if not m:
        return {}, [], text
    # 字下げのない行から、次の字下げのない行の手前までが1つの項目。
    # 空行も前の項目の続きにする（| や > の説明は、段落の間に空行を入れられるため）。
    # 字下げしない「- Read」も前の項目の続き（YAML のリストは、字下げせずに書いてもよいため）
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
    """split_frontmatter の逆。説明はいつも "…" で囲む（外のツールの YAML でも読めるように）。"""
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


# ── スキル ──────────────────────────────────────────────


def _files(folder: Path) -> list[str]:
    """スキルのフォルダの中の、SKILL.md のほかのファイル（隠しファイルと、.git のような隠しフォルダの中は除く）。"""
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
    """AI に渡す部品（スキル、サブエージェント、AGENTS.md）の中身。root の外か秘密のファイルを指すリンクなら、読まずに None。

    git はリンクをそのまま運ぶ。取り込んだスキルの SKILL.md が ~/.aws/credentials へのリンクだと、承認なしで AI に渡ってしまう。
    """
    try:
        target = resolve_in_workspace(root, file.relative_to(root).as_posix())
    except SandboxError:
        return None
    if secret_file(target.relative_to(root.resolve()).as_posix()):
        return None
    # -sig：先頭の BOM を読み飛ばす。UTF-8 でない文字は「�」にする（1つのファイルで一覧ごと読めなくならないように）
    return target.read_text(encoding="utf-8-sig", errors="replace")


def _read_skill(root: Path, file: Path, folder: Path | None) -> dict:
    text = read_part(root, file)
    outside = text is None
    meta, raw, body = ({"description": t(*NOT_READ)}, [], t(*NOT_READ)) if outside else split_frontmatter(text)
    metadata = meta.get("metadata", {})
    icon = metadata.get("icon", "")
    return {
        # フォルダの形なら、名前はフォルダの名前（Agent Skills の決まりで、name と同じにする）
        "name": folder.name if folder else meta.get("name") or file.stem,
        "description": meta.get("description", ""),
        "body": body,
        "icon": icon if valid_name(icon) else "",  # 画面が絵の場所を作るので、名前の形でないものは使わない
        "files": _files(folder) if folder and not outside else [],
        "outside": outside,  # 読まなかった（外を指すリンク）
        "legacy": folder is None,
        "dir": folder,
        "path": file,
        "raw": raw,
    }


def load_skills(root: Path) -> dict[str, dict]:
    """root/skills/ のスキルを読んで、名前の順に {名前: 中身} を返す。"""
    folder = root / "skills"
    skills: dict[str, dict] = {}
    if not folder.is_dir():
        return skills
    for path in sorted(folder.iterdir()):
        if path.name.startswith("."):  # macOS が作る「._名前」のファイルなどは、スキルではない
            continue
        if path.is_dir() and (path / "SKILL.md").is_file():
            skills[path.name] = _read_skill(root, path / "SKILL.md", path)  # 同じ名前の古い形があっても、こちらを使う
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
    """名前と説明を確かめ、1行にした説明を返す。noun は（「スキル」, "skill"）のような組。"""
    if not valid_name(name):
        if create:
            raise PartError(400, t(f"名前は、{RULE[0]}。", f"Name: {RULE[1]}."))
        raise PartError(400, t(f"「{name}」は名前の決まり（{RULE[0]}）に合わないので、ここでは保存できません。"
                               "ファイルやフォルダの名前と、中の name: を直してから、開き直してください。",
                               f"\"{name}\" does not follow the naming rule ({RULE[1]}), so it cannot be saved here. "
                               "Fix the file or folder name and the name: inside, then open it again."))
    description = re.sub(r"\s*\n\s*", " ", description).strip()  # 一覧の1行になるので、改行は空白に直す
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
    """スキルを root/skills/<name>/SKILL.md に書く。create なら新しく作り、そうでなければ書き換える。"""
    old = load_skills(root).get(name) if valid_name(name) else None
    description = _check(("スキル", "skill"), name, description, create, old)
    if old and (old["outside"] or (old["dir"] or old["path"]).is_symlink()):
        raise PartError(400, t(*LINKED))  # 書くと、リンクの先と別のスキルになってしまう
    folder = root / "skills" / name
    if (old is None or old["legacy"]) and (folder.exists() or folder.is_symlink()):
        # SKILL.md のないフォルダや、大文字と小文字だけが違うフォルダに混ぜない（消すときに、中のほかのファイルまで消えるため）
        raise PartError(409, t(f"skills の中に、{name} というフォルダがもうあります（大文字と小文字だけが違うものも同じとみなします）。"
                               "別の名前にするか、そのフォルダを片づけてください。",
                               f"skills already has a folder named {name} (names that differ only in upper and lower case count as the same). "
                               "Choose another name, or move that folder away."))
    target = _inside(root, f"skills/{name}/SKILL.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(join_frontmatter(name, description, old["raw"] if old else [], icon, body), encoding="utf-8")
    if old and old["legacy"]:
        old["path"].unlink()  # 新しい形に移したので、古いファイルは消す


def delete_skill(root: Path, name: str) -> None:
    """スキルを消す。フォルダの形なら、中のファイルごと消す。"""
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
        skill = load_skills(root).get(name)  # 同じ名前の古い形が隠れていたら、それも消す（古い中身で戻ってこないように）


# ── サブエージェント ─────────────────────────────────────


def _names(text: str) -> list[str]:
    """tools: の値を名前のリストにする。「Read, Grep」も「[Read, Grep]」も、行を分けた「- Read」も読む。"""
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    parts = text[2:].split(" - ") if text.startswith("- ") else text.split(",")
    return [_unquote(part.strip()) for part in parts if part.strip()]


def map_tools(names: list[str], known: list[str]) -> tuple[list[str], list[str]]:
    """サブエージェントの tools を、Rudinex の道具の名前に読み替える。(使える道具, Rudinex にない名前) を返す。

    Claude Code の名前（Read など）は CLAUDE_TOOLS で読み替える。「Bash(git:*)」のような書き方は、括弧の前の名前で読む。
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
    """root/agents/*.md を読んで、名前の順に {名前: 中身} を返す。名前はファイルの名前（拡張子なし）。"""
    folder = root / "agents"
    agents: dict[str, dict] = {}
    if not folder.is_dir():
        return agents
    for path in sorted(folder.glob("*.md")):
        if not path.is_file() or path.name.startswith("."):  # macOS が作る「._名前」のファイルなどは、サブエージェントではない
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
    """サブエージェントのファイルの中身を作る。tools と model と icon は、空なら書かない。"""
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
    """サブエージェントを root/agents/<name>.md に書く。create なら新しく作り、そうでなければ書き換える。"""
    old = load_agents(root).get(name) if valid_name(name) else None
    description = _check(("サブエージェント", "sub-agent"), name, description, create, old)
    if old and old["path"].is_symlink():
        raise PartError(400, t(*LINKED))
    path = root / "agents" / f"{name}.md"
    if old is None and (path.exists() or path.is_symlink()):  # 大文字と小文字だけが違うファイルを上書きしない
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


# ── 道具 ────────────────────────────────────────────────

PARAM_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")  # 引数の名前。{tools} は決まった名前なので使えない
PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")  # {英小文字} だけが引数。ほかの { }（awk の {print $1} など）は、そのまま渡す
MAX_PARAMS = 10
MAX_COMMAND = 500


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):  # RecursionError：深く入れ子にした JSON
        return None
    return data if isinstance(data, dict) else None


def load_builtin(root: Path) -> dict[str, dict]:
    """tools/builtin.json：最初からある道具の、変えたところだけ {名前: {"description"?, "enabled"?: False}}。

    壊れているところは読み飛ばす（最初からある道具は、元のまま動く）。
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
    """最初からある道具の説明とオン・オフを書く。説明が空でオンなら、元に戻す（ファイルから消す）。"""
    if name not in builtin_names:
        raise PartError(404, t(f"{name} という、最初からある道具はありません。", f"There is no built-in tool named {name}."))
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
    """コマンドのひな形を確かめ、語に分けて返す。決まりに合わなければ PartError。

    - {引数名} は、語まるごとでだけ使える（値はそのまま1つの引数になり、シェルを通さないので、ほかのコマンドを足せない）
    - {tools} は workspace/tools/ の場所。語の一部でも使える（AI には変えられない決まった場所なので）
    - 最初の語（動かすプログラム）に引数は使えない。AI が動かすプログラムを選べてしまうため
    - プログラムは、名前（wc）か、{tools}/…か、絶対パス。作業フォルダの中のファイルは、AI が書き換えられるため
    """
    if not isinstance(command, str) or not command.strip():
        raise PartError(400, t("コマンドのひな形を書いてください（例：wc -l {path}）。", "Write a command template (for example: wc -l {path})."))
    if len(command) > MAX_COMMAND:
        raise PartError(400, t(f"コマンドのひな形は {MAX_COMMAND} 文字までです。", f"A command template can be up to {MAX_COMMAND} characters."))
    try:
        words = shlex.split(command)
    except ValueError:
        raise PartError(400, t("コマンドのひな形の引用符が閉じていません。", "A quote in the command template is not closed.")) from None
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
                raise PartError(400, t(f"ひな形の {{{name}}} は、引数にありません。", f"{{{name}}} in the template is not an argument."))
            if word != f"{{{name}}}":
                raise PartError(400, t(f"{{{name}}} は、語の一部には書けません（{word}）。前後をスペースで区切って、1つの語にしてください。",
                                       f"{{{name}}} cannot be part of a word ({word}). Put spaces around it so it is a word by itself."))
            if i == 0:
                raise PartError(400, t("最初の語（動かすプログラム）に、引数は使えません。", "The first word (the program to run) cannot use an argument."))
            used.add(name)
    unused = [p for p in parameters if p not in used]
    if unused:
        raise PartError(400, t(f"引数 {', '.join(unused)} が、ひな形で使われていません。",
                               f"The arguments {', '.join(unused)} are not used in the template."))
    return words


def load_custom_tools(root: Path) -> dict[str, dict]:
    """tools/<name>.json の新しい道具を読む。決まりに合わないファイルは、道具にしない（手で書き換えたものなど）。"""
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
    """新しい道具を root/tools/<name>.json に書く。reserved は、最初からある道具の名前。"""
    if name in reserved or name == "builtin":
        raise PartError(409, t(f"{name} は、最初からある道具の名前なので使えません。", f"{name} is the name of a built-in tool, so it cannot be used."))
    if valid_name(name) and not name[0].isalpha():
        raise PartError(400, t("道具の名前は、英字で始めてください（AI に渡す道具の名前の決まり）。",
                               "Start the tool name with a letter (a rule for tool names given to the AI)."))
    old = load_custom_tools(root).get(name) if valid_name(name) else None
    description = _check(("道具", "tool"), name, description, create, old)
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
        raise PartError(404, t(f"{name} という道具はありません。最初からある道具は消せません（オフにはできます）。",
                               f"There is no tool named {name}. Built-in tools cannot be deleted (you can turn them off)."))
    if tool["path"].is_symlink():
        raise PartError(400, t(*LINKED))
    _inside(root, f"tools/{tool['path'].name}").unlink()
