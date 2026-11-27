"""部品：スキルとサブエージェントのファイルを読み書きする（このあと、道具も足します）。

スキルは Agent Skills（https://agentskills.io）の形です。フォルダ1つがスキル1つで、
中の SKILL.md の先頭（frontmatter）に name と description を、そのあとに本文（手順）を書きます。

  workspace/skills/weather-app/SKILL.md
  workspace/skills/weather-app/references/api.md   ← AI は use_skill の file で読める

前の形（workspace/skills/weather-app.md の1ファイル）も、これまでどおり読めます。
編集画面で保存すると、新しい形に移します。

サブエージェントは Claude Code と同じ形です。Markdown 1つがサブエージェント1つで、先頭に
name、description、tools（使える道具。空ならすべて）、model（空なら親と同じ）、icon を、そのあとに指示を書きます。

  workspace/agents/checker.md
"""

import json
import os
import re
import shutil
from pathlib import Path

from rudinex.safety import SandboxError, resolve_in_workspace

# 名前は Agent Skills の決まり（英小文字と数字とハイフン。ハイフンは最初と最後に置けず、2つ続けられない）。
# 名前からフォルダの場所を作るので、ほかの文字は受け付けない
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_DESCRIPTION = 1024
FRONTMATTER = re.compile(r"---\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
MAX_FILES = 200  # ponytail: スキルのフォルダの中のファイルは 200 個まで数える。大きなフォルダを毎回すべて見ないため
RULE = "英小文字（a〜z）と数字とハイフン（-）で 64 文字まで。ハイフンは最初と最後に置けず、2つ続けられません"
YAML_WORDS = {"y", "n", "yes", "no", "on", "off", "true", "false", "null"}  # 引用符なしで書くと、文字でなくなる言葉
LINKED = "workspace の外（リンクの先）にあるので、ここでは書き換えも削除もできません。"
AGENT_KEYS = ("name", "description", "tools", "model", "icon")  # サブエージェントで Rudinex が読み書きする項目
# Claude Code の道具の名前 → Rudinex の道具の名前（Claude Code から持ち込んだサブエージェントのため）
CLAUDE_TOOLS = {"Read": "read_file", "Write": "write_file", "Edit": "write_file", "MultiEdit": "write_file",
                "Bash": "run_command", "Glob": "list_files", "LS": "list_files"}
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


def _read_skill(file: Path, folder: Path | None) -> dict:
    # -sig：先頭の BOM を読み飛ばす。UTF-8 でない文字は「�」にする（1つのファイルで一覧ごと読めなくならないように）
    meta, raw, body = split_frontmatter(file.read_text(encoding="utf-8-sig", errors="replace"))
    metadata = meta.get("metadata", {})
    icon = metadata.get("icon", "")
    return {
        # フォルダの形なら、名前はフォルダの名前（Agent Skills の決まりで、name と同じにする）
        "name": folder.name if folder else meta.get("name") or file.stem,
        "description": meta.get("description", ""),
        "body": body,
        "icon": icon if valid_name(icon) else "",  # 画面が絵の場所を作るので、名前の形でないものは使わない
        "files": _files(folder) if folder else [],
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
            skills[path.name] = _read_skill(path / "SKILL.md", path)  # 同じ名前の古い形があっても、こちらを使う
        elif path.is_file() and path.suffix == ".md":
            skill = _read_skill(path, None)
            skills.setdefault(skill["name"], skill)
    return dict(sorted(skills.items()))


def _inside(root: Path, rel: str) -> Path:
    try:
        return resolve_in_workspace(root, rel)
    except SandboxError:
        raise PartError(400, LINKED) from None


def _check(noun: str, name: str, description: str, create: bool, old: dict | None) -> str:
    """名前と説明を確かめ、1行にした説明を返す。noun は「スキル」や「サブエージェント」。"""
    if not valid_name(name):
        raise PartError(400, f"名前は、{RULE}。" if create else
                        f"「{name}」は名前の決まり（{RULE}）に合わないので、ここでは保存できません。"
                        "ファイルやフォルダの名前と、中の name: を直してから、開き直してください。")
    description = re.sub(r"\s*\n\s*", " ", description).strip()  # 一覧の1行になるので、改行は空白に直す
    if not 1 <= len(description) <= MAX_DESCRIPTION:
        raise PartError(400, f"説明は 1〜{MAX_DESCRIPTION} 文字で書いてください。AI はこの説明を読んで、{noun}を使うかを決めます。")
    if create and old:
        raise PartError(409, f"{name} という{noun}はもうあります。")
    if not create and not old:
        raise PartError(404, f"{name} という{noun}はありません。ほかの画面で消されたのかもしれません。")
    return description


def save_skill(root: Path, *, name: str, description: str, body: str, icon: str, create: bool) -> None:
    """スキルを root/skills/<name>/SKILL.md に書く。create なら新しく作り、そうでなければ書き換える。"""
    old = load_skills(root).get(name) if valid_name(name) else None
    description = _check("スキル", name, description, create, old)
    if old and (old["dir"] or old["path"]).is_symlink():
        raise PartError(400, LINKED)  # 書くと、リンクの先と別のスキルになってしまう
    folder = root / "skills" / name
    if (old is None or old["legacy"]) and (folder.exists() or folder.is_symlink()):
        # SKILL.md のないフォルダや、大文字と小文字だけが違うフォルダに混ぜない（消すときに、中のほかのファイルまで消えるため）
        raise PartError(409, f"skills の中に、{name} というフォルダがもうあります（大文字と小文字だけが違うものも同じとみなします）。"
                             "別の名前にするか、そのフォルダを片づけてください。")
    target = _inside(root, f"skills/{name}/SKILL.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(join_frontmatter(name, description, old["raw"] if old else [], icon, body), encoding="utf-8")
    if old and old["legacy"]:
        old["path"].unlink()  # 新しい形に移したので、古いファイルは消す


def delete_skill(root: Path, name: str) -> None:
    """スキルを消す。フォルダの形なら、中のファイルごと消す。"""
    skill = load_skills(root).get(name)
    if skill is None:
        raise PartError(404, f"{name} というスキルはありません。ほかの画面で消されたのかもしれません。")
    while skill is not None:
        path = skill["dir"] or skill["path"]
        if path.is_symlink():
            raise PartError(400, LINKED)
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
        meta, raw, body = split_frontmatter(path.read_text(encoding="utf-8-sig", errors="replace"), AGENT_KEYS)
        icon = meta.get("icon", "")
        agents[path.stem] = {
            "description": meta.get("description", ""),
            "body": body,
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
    description = _check("サブエージェント", name, description, create, old)
    if old and old["path"].is_symlink():
        raise PartError(400, LINKED)
    path = root / "agents" / f"{name}.md"
    if old is None and (path.exists() or path.is_symlink()):  # 大文字と小文字だけが違うファイルを上書きしない
        raise PartError(409, f"agents の中に、{name}.md というファイルがもうあります（大文字と小文字だけが違うものも同じとみなします）。"
                             "別の名前にしてください。")
    target = _inside(root, f"agents/{name}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(join_agent(name, description, tools, model, icon, old["raw"] if old else [], body), encoding="utf-8")


def delete_agent(root: Path, name: str) -> None:
    agent = load_agents(root).get(name)
    if agent is None:
        raise PartError(404, f"{name} というサブエージェントはありません。ほかの画面で消されたのかもしれません。")
    if agent["path"].is_symlink():
        raise PartError(400, LINKED)
    _inside(root, f"agents/{agent['path'].name}").unlink()
