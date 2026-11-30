"""つないだ MCP のサーバー：設定、人が選んだ道具、AI に渡す説明書、道具の呼び出し。

  1. parse … 人が貼ったもの（README の JSON、コマンド、URL）を読む
  2. look  … つなぐ前に、何が動くか、どこへ送るか、気をつけることを人に見せる
  3. 保存  … ~/.config/rudinex/mcp.json（キーが入るので、自分だけが読める）
  4. Servers … つなぐ・切る、道具を選ぶ、AI に渡す、呼ぶ

【守りの決まり】
  ・サーバーは、人が押したときだけ動かす（Rudinex を起動しただけでは、つながない）
  ・AI に渡すのは、人が説明文を見て選んだ道具だけ。あとで説明文が変わったら（SHA-256 が変わったら）、渡すのをやめる
  ・道具の説明文も結果も、知らない人が書いた文。引用の形にし、前後を注意書きで挟んで渡す
  ・使うたびに、渡す引数の全部を見せて聞く（全て許可の間も）

【限界】
この PC で動かすサーバーは、あなたの権限で動きます。柵も、作業フォルダの決まりも効きません。
"""

import hashlib
import ipaddress
import json
import os
import re
import shlex
import shutil
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from rudinex import folders, mcp
from rudinex.parts import valid_name
from rudinex.safety import OUTSIDE_REASON, SECRET_PATTERNS, danger, redact

STORE = Path.home() / ".config" / "rudinex" / "mcp.json"
MAX_TEXT = 4000  # 貼れる長さ
MAX_NAME = 20
NAME_RULE = f"名前は、英小文字で始め、英小文字と数字とハイフン（-）で {MAX_NAME} 文字までにしてください。"
HIDDEN = "••••"


class SetupError(Exception):
    """設定が読めない、つなげない。文は、画面に出す理由。"""


# ── 貼られたものを読む ──────────────────────────────────


def _slug(text: str) -> str:
    """名前の決まりに合う形にする。"""
    name = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if name and not name[0].isalpha():
        name = "s" + name
    return name[:MAX_NAME].strip("-") or "server"


def _plain(*texts: str) -> None:
    """見えない文字や改行があれば断る（人が見たものと、動くものがちがわないように）。"""
    for text in texts:
        if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text):
            raise SetupError("見えない文字か改行が入っているので、使えません。")


def _home(word: str) -> str:
    return str(Path.home()) + word[1:] if word.startswith(("~/", "~\\")) else word


def _text_dict(value, what: str) -> dict[str, str]:
    if not isinstance(value, dict) or not all(isinstance(v, (str, int, float)) for v in value.values()):
        raise SetupError(f"{what} は、{{\"名前\": \"値\"}} の形で書いてください。")
    return {str(k): str(v) for k, v in value.items()}


def _from_json(text: str) -> tuple[str, dict]:
    """README などの設定（JSON）から、サーバーを1つ読む。(名前, 設定) を返す。"""
    if text.startswith('"'):
        text = "{" + text + "}"  # "mcpServers": {…} だけを貼ったとき
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as e:
        where = f"（{e.lineno} 行目の近く）" if isinstance(e, json.JSONDecodeError) else ""
        raise SetupError(f"JSON として読めません{where}。{{ から }} まで、全部を貼ってください。") from e
    if not isinstance(data, dict):
        raise SetupError("JSON として読めません。{ から } まで、全部を貼ってください。")
    name = ""
    if "command" not in data and "url" not in data:
        inner = next((data[k] for k in ("mcpServers", "servers") if isinstance(data.get(k), dict)), data)
        found = {k: v for k, v in inner.items() if isinstance(v, dict)}
        if not found:
            raise SetupError("JSON の中に、サーバーの設定がありません。")
        if len(found) > 1:
            raise SetupError(f"サーバーが {len(found)} 個あります（{'、'.join(list(found)[:5])}）。1つずつ貼ってください。")
        name, data = next(iter(found.items()))
    if data.get("type") == "sse":
        raise SetupError("古い形（SSE）のサーバーには対応していません。")
    if "url" in data:
        if not isinstance(data["url"], str):
            raise SetupError("url は、文字で書いてください。")
        return name, {"type": "http", "url": data["url"].strip(), "headers": _text_dict(data.get("headers", {}), "headers")}
    command, args = data.get("command"), data.get("args", [])
    if not isinstance(command, str) or not command.strip():
        raise SetupError("JSON に、command（動かすプログラム）か url がありません。")
    if not isinstance(args, list) or not all(isinstance(a, (str, int, float)) for a in args):
        raise SetupError("args は、[\"文字\", \"文字\"] の形で書いてください。")
    words = [command] if args or os.path.exists(command) else _words(command)
    return name, {"type": "stdio", "command": [*words, *map(str, args)], "env": _text_dict(data.get("env", {}), "env")}


def _words(text: str) -> list[str]:
    try:
        return shlex.split(re.sub(r"\\\r?\n", " ", text))
    except ValueError as e:
        raise SetupError("コマンドの引用符が閉じていません。") from e


def _keys(text: str, http: bool) -> dict[str, str]:
    """渡すキー（名前=値 を1行ずつ）。ネットのサーバーのヘッダーは「名前: 値」でもよい。"""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"([^=:]*)[=:](.*)" if http else r"([^=]*)=(.*)", line)
        if not m:
            raise SetupError("渡すキーは、名前=値 の形で、1行に1つずつ書いてください。")
        out[m[1].strip()] = m[2].strip()
    return out


def _guess(config: dict) -> str:
    """名前を書いていないときの、名前の候補。"""
    if config["type"] == "http":
        host = urlsplit(config["url"]).hostname or ""
        labels = [x for x in host.split(".")[:-1] if x not in ("www", "mcp", "api", "docs")]
        return _slug(labels[0]) if labels and not labels[0].isdigit() else "local"
    words = [w for w in config["command"][1:] if not w.startswith("-") and w not in ("run", "dlx", "exec", "x", "tool")]
    word = re.sub(r"(?<=.)@[\w.^~-]+$|==.*$", "", words[0]) if words else Path(config["command"][0]).stem
    return _slug(re.sub(r"^@(modelcontextprotocol)/", "", word).rsplit("\\", 1)[-1])


def parse(text: str, name: str = "", keys: str = "") -> dict:
    """人が貼ったものを、設定にする。name が空なら、貼ったものから名前を作る。"""
    text, name = text.strip(), name.strip()
    if not text:
        raise SetupError("つなぐサーバーの設定（JSON）か、コマンドか、URL を貼ってください。")
    if len(text) > MAX_TEXT or len(keys) > MAX_TEXT:
        raise SetupError(f"長すぎます（{MAX_TEXT} 文字まで）。")
    found = ""
    if text.startswith(("{", '"mcpServers"', '"servers"', "[")):
        found, config = _from_json(text)
    elif re.match(r"[a-z][a-z0-9+.-]*://", text, re.IGNORECASE):
        config = {"type": "http", "url": text, "headers": {}}
    else:
        config = {"type": "stdio", "command": _words(text), "env": {}}
    http = config["type"] == "http"
    given = config["headers" if http else "env"]
    given.update(_keys(keys, http))
    form = mcp.TOKEN if http else re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
    for key in given:
        if not form.fullmatch(key):
            raise SetupError(f"渡すキーの名前「{key[:40]}」は使えません（英数字と _ で書いてください）。")
    if http:
        _plain(config["url"], *given.values())
    else:
        if not config["command"] or not config["command"][0]:
            raise SetupError("コマンドが空です。")
        config["command"] = [_home(w) for w in config["command"]]
        _plain(*config["command"], *given.values())
    name = name or (_slug(found) if found else _guess(config))
    if not valid_name(name) or not name[0].isalpha() or len(name) > MAX_NAME:
        raise SetupError(NAME_RULE)
    return {"name": name, **config}


# ── 確かめる ────────────────────────────────────────────

SHELLS = {"sh", "bash", "zsh", "dash", "fish", "ksh", "cmd", "powershell", "pwsh"}
LAUNCHERS = {"npx", "bunx", "uvx", "pnpx"}  # ほかの人のプログラムを取ってきて動かすもの
LAUNCHER_PAIRS = {("pnpm", "dlx"), ("npm", "exec"), ("npm", "x"), ("yarn", "dlx"), ("docker", "run"), ("podman", "run"), ("uv", "tool"), ("pipx", "run")}
PINNED = re.compile(r"[^@/]@v?\d|==\d|@sha256:|:v?\d")  # 版を書いた名前（pkg@1.2.3、pkg==1.2、image:1.2、image@sha256:…）
REPLACING_ENV = re.compile(r"PATH|.*PATH$|NODE_OPTIONS|LD_.*|DYLD_.*|PYTHON(STARTUP|HOME)|BASH_ENV|ENV", re.IGNORECASE)
PLACEHOLDER = re.compile(r"your[-_ ]|^<.*>$|\$\{.*\}|^x{3,}", re.IGNORECASE)
SECRET_NAME = re.compile(r"key|token|secret|password|passwd|auth|credential", re.IGNORECASE)
INSTALL = {"npx": "Node.js（https://nodejs.org/）", "npm": "Node.js（https://nodejs.org/）", "uvx": "uv（https://docs.astral.sh/uv/）",
           "uv": "uv（https://docs.astral.sh/uv/）", "docker": "Docker", "bunx": "Bun"}


def _touches(text: str, writable: list[Path]) -> bool:
    """text が、AI の書き換えられる場所を指しているか（語の途中に書いてあっても、リンクをたどった先でも）。"""
    fold = folders._fold(text)
    for place in writable:
        if re.search(re.escape(folders._fold(str(place))) + r"(?![\w.-])", fold):
            return True
        for part in (text, text.split("=", 1)[-1], text.removeprefix("file://")):
            try:
                if Path(part).is_absolute() and folders.inside(folders.real(Path(part)), place):
                    return True
            except (OSError, RuntimeError, ValueError):
                continue
    return False


def run_env(config: dict, writable: list[Path]) -> dict[str, str]:
    """サーバーに渡す環境変数（決まった名前のものは mcp.py が足す）。PATH からは、AI が書き換えられる場所を除く。"""
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if p and not _touches(p, writable))
    return {"PATH": path, **config["env"]}


def program_of(config: dict, writable: list[Path]) -> str:
    """動かすプログラムの本当の場所。"""
    word = config["command"][0]
    if ("/" in word or "\\" in word) and not os.path.isabs(word):
        raise SetupError("プログラムは、名前（例：npx）か、/ や C:\\ から始まる場所（絶対パス）で書いてください。")
    found = shutil.which(word, path=run_env(config, writable)["PATH"])
    if not found or not os.path.isabs(found):
        hint = INSTALL.get(Path(word).stem)
        raise SetupError(f"{word} というプログラムが見つかりません。" + (f"先に {hint} を入れてください。" if hint else ""))
    return found


def _loopback(host: str) -> bool:
    if host.lower().rstrip(".") == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check_url(url: str, port: int | None) -> str:
    """つないでよい URL なら、ホストを返す。"""
    try:
        u = urlsplit(url)
        host, number = u.hostname or "", u.port
    except ValueError as e:
        raise SetupError("URL の形が正しくありません。") from e
    if not host or re.search(r"\s", url):
        raise SetupError("URL の形が正しくありません。")
    if u.username is not None or u.password is not None:
        raise SetupError("URL の中に、ユーザー名やパスワードは書けません。キーは「渡すキー」に書いてください。")
    if u.scheme != "https" and not (u.scheme == "http" and _loopback(host)):
        raise SetupError("https:// で始まる URL だけ使えます（この PC の中のものだけは http:// でもかまいません）。")
    if port and (number or {"https": 443, "http": 80}[u.scheme]) == port and _loopback(host):
        raise SetupError("Rudinex 自身には、つなげません。")
    return host


def config_sha(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def _unpinned(words: list[str]) -> bool:
    program = Path(words[0]).stem.lower()
    rest = [w for w in words[1:] if not w.startswith("-")]
    if program not in LAUNCHERS and (program, rest[0] if rest else "") not in LAUNCHER_PAIRS:
        return False
    return any(w.endswith((":latest", "@latest")) for w in words) or not any(PINNED.search(w) for w in words[1:])


def warnings(config: dict, writable: list[Path], program: str = "") -> list[str]:
    """つなぐ前に、人に見せる「気をつけること」。止めはしない（人が押したときだけ動くので）。"""
    out = []
    given = config["headers"] if config["type"] == "http" else config["env"]
    if config["type"] == "http":
        if _loopback(urlsplit(config["url"]).hostname or ""):
            out.append("この PC で動いている、ほかのプログラムにつなぎます。")
        words = [config["url"]]
    else:
        words = config["command"]
        if Path(words[0]).stem.lower() in SHELLS:
            out.append("シェルで動かします。書いてある文が、全部コマンドとして動きます。")
        if any(_touches(x, writable) for x in (*words, *given.values(), program)):
            out.append("AI が書き換えられる場所のものを使います。つなぐ前に、中身を読んでください。")
        if _unpinned(words):
            out.append("版（pkg@1.2.3 など）が書いてありません。つなぐたびに最新のものを取ってきて動かすので、作者が中身を変えても気づけません。")
        if any(REPLACING_ENV.fullmatch(k) for k in given):
            out.append("動かすものを差し替えられる環境変数（" + "、".join(k for k in given if REPLACING_ENV.fullmatch(k)) + "）を渡します。")
        out += [f"{r}。" for r in danger(shlex.join(words)) if r != OUTSIDE_REASON]
    if any(PLACEHOLDER.search(x) for x in (*words, *given.values())):
        out.append("キーの値が、見本のままのようです。")
    return list(dict.fromkeys(out))


def look(config: dict, *, writable: list[Path], port: int | None) -> dict:
    """つなぐ前に、人に見せるもの。つなげないものは SetupError。キーの値は入れない。"""
    given = config["headers"] if config["type"] == "http" else config["env"]
    out = {"name": config["name"], "type": config["type"], "keys": list(given), "sha256": config_sha(config)}
    if config["type"] == "http":
        return {**out, "host": _check_url(config["url"], port), "url": config["url"], "warnings": warnings(config, writable)}
    program = program_of(config, writable)
    return {**out, "words": config["command"], "program": program, "warnings": warnings(config, writable, program)}


# ── 秘密 ────────────────────────────────────────────────


def _flag(word: str) -> bool:
    return word.startswith("-") and bool(SECRET_NAME.search(word.split("=", 1)[0]))


def secrets(config: dict) -> set[str]:
    """キーやトークンとして扱う値（道具の結果に出てきたら伏せる）。ふつうの値（production など）は、文まで伏せてしまうので入れない。"""
    found = []
    given = config["headers"] if config["type"] == "http" else config["env"]
    for key, value in given.items():
        if SECRET_NAME.search(key):
            found += [value, value.split(" ", 1)[-1]]  # Bearer などの後ろも
    words = [config["url"]] if config["type"] == "http" else config["command"]
    if config["type"] == "http":
        found += [v for k, v in parse_qsl(urlsplit(config["url"]).query) if SECRET_NAME.search(k)]
    for i, word in enumerate(words):
        if _flag(word):
            found.append(word.split("=", 1)[1] if "=" in word else words[i + 1] if i + 1 < len(words) else "")
    found += [m.group() for text in (*words, *given.values()) for p in SECRET_PATTERNS for m in p.finditer(text)]
    return {v.strip() for v in found if len(v.strip()) >= 8}


def place(config: dict) -> str:
    """一覧に出す、つなぐ先。キーは伏せる。"""
    if config["type"] == "http":
        u = urlsplit(config["url"])
        return f"{u.scheme}://{u.netloc}{u.path}" + ("?…" if u.query else "")
    words, hide = [], False
    for word in config["command"]:
        if hide and not word.startswith("-"):
            words.append(HIDDEN)
        elif _flag(word) and "=" in word:
            words.append(word.split("=", 1)[0] + "=" + HIDDEN)
        else:
            words.append(redact(word)[0])
        hide = _flag(word) and "=" not in word
    return " ".join(w if w == HIDDEN or w.endswith("=" + HIDDEN) else shlex.quote(w) for w in words)


# ── 保存する ────────────────────────────────────────────


def _valid(name, s) -> bool:
    def texts(value, of=dict):
        return isinstance(value, of) and all(isinstance(v, str) for v in (value.values() if of is dict else value))

    if not valid_name(str(name)) or not name[0].isalpha() or len(name) > MAX_NAME or not isinstance(s, dict) or not texts(s.get("tools", {})):
        return False
    if s.get("type") == "http":
        return isinstance(s.get("url"), str) and texts(s.get("headers"))
    return s.get("type") == "stdio" and texts(s.get("command"), list) and bool(s["command"]) and texts(s.get("env"))


def load() -> tuple[dict, str | None]:
    """保存したサーバーと、読めなかったときに名前を変えて残したファイル。"""
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("servers"), dict):
        broken = STORE.with_name("mcp.broken.json")
        try:
            os.replace(STORE, broken)
        except OSError:  # 名前を変えられなくても、起動は止めない
            broken = STORE
        return {}, str(broken)
    return {k: {**v, "last": v.get("last") is True, "tools": v.get("tools", {})} for k, v in data["servers"].items() if _valid(k, v)}, None


def save(servers: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.parent.chmod(0o700)
    tmp = STORE.with_name(STORE.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"servers": servers}, f, ensure_ascii=True, indent=1)
    os.replace(tmp, STORE)
    STORE.chmod(0o600)
