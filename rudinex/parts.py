"""部品：スキルのファイルを読み書きする（このあと、サブエージェントと道具も足します）。

スキルは Agent Skills（https://agentskills.io）の形です。フォルダ1つがスキル1つで、
中の SKILL.md の先頭（frontmatter）に name と description を、そのあとに本文（手順）を書きます。

  workspace/skills/weather-app/SKILL.md
  workspace/skills/weather-app/references/api.md   ← AI は use_skill の file で読める

前の形（workspace/skills/weather-app.md の1ファイル）も、これまでどおり読めます。
編集画面で保存すると、新しい形に移します。
"""

import json
import re
import shutil
from pathlib import Path

from rudinex.safety import SandboxError, resolve_in_workspace

# 名前は Agent Skills の決まり（英小文字と数字とハイフン。ハイフンは最初と最後に置けず、2つ続けられない）。
# 名前からフォルダの場所を作るので、ほかの文字は受け付けない
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_DESCRIPTION = 1024
FRONTMATTER = re.compile(r"---\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
MANAGED = ("name", "description", "metadata")  # Rudinex が書き直す項目。ほかの項目は元の行のまま残す
YAML_WORDS = {"y", "n", "yes", "no", "on", "off", "true", "false", "null"}  # 引用符なしで書くと、文字でなくなる言葉
LINKED = "このスキルは workspace の外（リンクの先）にあるので、ここでは書き換えも削除もできません。"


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
    """値を YAML に書く形にする。簡単な言葉はそのまま、ほかは "…" で囲む。"""
    plain = re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value) and value.lower() not in YAML_WORDS
    return value if plain else json.dumps(value, ensure_ascii=False)


def split_frontmatter(text: str) -> tuple[dict, list[list[str]], str]:
    """先頭の「---」で囲まれた frontmatter を読み、(項目, 知らない項目の元の行, 本文) を返す。

    YAML をすべて読むわけではありません（PyYAML を入れないため）。読むのは name、description と、
    metadata: の下の1段の「key: value」だけ。description は、引用符や、行をまたぐ書き方（> や |）も読みます。
    ほかの項目（license や allowed-tools など）は、保存するときに元の行のまま書き戻します。
    """
    text = text.replace("\r\n", "\n")  # Windows で作ったファイルも読めるように
    m = FRONTMATTER.match(text)
    if not m:
        return {}, [], text
    groups: list[list[str]] = []  # 字下げのない行から、次の字下げのない行の手前までが1つの項目
    for line in m.group(1).split("\n"):
        if line[:1] in (" ", "\t") and groups:
            groups[-1].append(line)
        else:
            groups.append([line])
    meta: dict = {}
    raw: list[list[str]] = []
    for first, *rest in groups:
        key, sep, value = first.partition(":")
        key, value = key.strip(), value.strip()
        if not sep or key not in MANAGED:
            raw.append([first, *rest])
        elif key == "metadata":
            meta["metadata"] = {k.strip(): _unquote(v.strip()) for k, s, v in (line.partition(":") for line in rest) if s}
        elif value[:1] in (">", "|"):  # 行をまたぐ書き方。> は空白で、| は改行でつなぐ
            meta[key] = (" " if value[0] == ">" else "\n").join(line.strip() for line in rest).strip()
        else:
            meta[key] = _unquote(" ".join([value, *(line.strip() for line in rest)]).strip())
    return meta, raw, text[m.end():]


def join_frontmatter(name: str, description: str, raw: list[list[str]], metadata: dict, body: str) -> str:
    """split_frontmatter の逆。説明はいつも "…" で囲む（外のツールの YAML でも読めるように）。"""
    lines = ["---", f"name: {name}", f"description: {json.dumps(description, ensure_ascii=False)}"]
    for group in raw:
        lines += group
    if metadata:
        lines.append("metadata:")
        lines += [f"  {k}: {_scalar(v)}" for k, v in metadata.items()]
    return "\n".join(lines) + "\n---\n" + body


# ── スキル ──────────────────────────────────────────────


def _files(folder: Path) -> list[str]:
    """スキルのフォルダの中の、SKILL.md のほかのファイル（隠しファイルは除く）。"""
    found = []
    for p in folder.rglob("*"):
        rel = p.relative_to(folder)
        if p.is_file() and rel.as_posix() != "SKILL.md" and not any(part.startswith(".") for part in rel.parts):
            found.append(rel.as_posix())
    return sorted(found)


def _read_skill(file: Path, folder: Path | None) -> dict:
    meta, raw, body = split_frontmatter(file.read_text(encoding="utf-8-sig"))  # -sig：先頭の BOM を読み飛ばす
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
        "metadata": metadata,
    }


def load_skills(root: Path) -> dict[str, dict]:
    """root/skills/ のスキルを読んで、名前の順に {名前: 中身} を返す。"""
    folder = root / "skills"
    skills: dict[str, dict] = {}
    if not folder.is_dir():
        return skills
    for path in sorted(folder.iterdir()):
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


def save_skill(root: Path, *, name: str, description: str, body: str, icon: str, create: bool) -> None:
    """スキルを root/skills/<name>/SKILL.md に書く。create なら新しく作り、そうでなければ書き換える。"""
    if not valid_name(name):
        raise PartError(400, "名前に使えるのは、英小文字（a〜z）と数字とハイフン（-）です。64 文字まで。"
                             "ハイフンは最初と最後に置けず、2つ続けられません。")
    description = re.sub(r"\s*\n\s*", " ", description).strip()  # 一覧の1行になるので、改行は空白に直す
    if not 1 <= len(description) <= MAX_DESCRIPTION:
        raise PartError(400, f"説明は 1〜{MAX_DESCRIPTION} 文字で書いてください。AI はこの説明を読んで、スキルを使うかを決めます。")
    old = load_skills(root).get(name)
    if create and old:
        raise PartError(409, f"{name} というスキルはもうあります。")
    if not create and not old:
        raise PartError(404, f"{name} というスキルはありません。ほかの画面で消されたのかもしれません。")
    metadata = {k: v for k, v in (old["metadata"] if old else {}).items() if k != "icon"}
    if icon:
        metadata["icon"] = icon
    target = _inside(root, f"skills/{name}/SKILL.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(join_frontmatter(name, description, old["raw"] if old else [], metadata, body), encoding="utf-8")
    if old and old["legacy"]:
        old["path"].unlink()  # 新しい形に移したので、古いファイルは消す


def delete_skill(root: Path, name: str) -> None:
    """スキルを消す。フォルダの形なら、中のファイルごと消す。"""
    skill = load_skills(root).get(name)
    if skill is None:
        raise PartError(404, f"{name} というスキルはありません。ほかの画面で消されたのかもしれません。")
    path = skill["dir"] or skill["path"]
    if path.is_symlink():
        raise PartError(400, LINKED)
    _inside(root, path.relative_to(root).as_posix())
    if skill["dir"]:
        shutil.rmtree(path)
    else:
        path.unlink()
