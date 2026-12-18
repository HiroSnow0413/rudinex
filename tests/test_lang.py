"""Tests for language switching (t) and for Japanese text left outside t()."""

import ast
import io
import re
import tokenize
from pathlib import Path

from rudinex import lang

SRC = Path(lang.__file__).parent

# Text that may stay Japanese, by top-level name. "3" marks the Japanese side of text sent to the AI: its English is <name>_EN, checked by test_prompts_lang.py. "4" is file contents (part 4)
ALLOWED: dict[tuple[str, str], str] = {
    **{("brain.py", n): "3: system prompt (measured with a real AI)" for n in (
        "BASE_RULES", "EDIT_RULE", "SEARCH_RULE", "MCP_RULE", "FOLDER_RULE", "PROJECT_RULE",
        "PROJECT_AGENTS_MD", "MEMORY_RULE", "MEMORY_HEAD", "OS_NAMES", "SKILLS_HEAD", "AGENTS_HEAD")},
    ("agent.py", "COMPACT_RULES"): "3: instructions for compacting the conversation (the language line comes in via t())",
    ("agent.py", "SUMMARY_HEAD"): "3: summary heading (the screen's regex matches it too)",
    ("agent.py", "transcript"): "the transcript's heading brackets, a delimiter in both languages (replacing them in the body is a prompt-injection defense)",
    ("tools.py", "RULES_HEAD"): "3: guard text around a skill's instructions (measured)",
    ("tools.py", "RULES_TAIL"): "3: guard text around a skill's instructions (measured)",
    ("tools.py", "DECLARATIONS"): "3: tool declarations (English in DECLARATIONS_EN)",
    **{("mcp_servers.py", n): "3: guard text around MCP results and descriptions (measured)" for n in (
        "TOOL_HEAD", "TOOL_TAIL", "RESULT_HEAD", "RESULT_TAIL")},
    ("memory.py", "HEADER"): "4: heading of the work journal file (file contents; its English is HEADER_EN)",
    ("memory.py", "SENTENCE_ENDS"): "punctuation dropped when comparing overlap (not text)",
    ("safety.py", "INJECTION_PATTERNS"): "regexes that match Japanese (prompt-injection phrasings)",
    **{("safety.py", n): "3: notes the guard adds to tool results (measured)" for n in ("GUARD_HEAD", "GUARD_QUOTE", "GUARD_INJECTION", "GUARD_INVISIBLE")},
    ("safety.py", "REDACTED"): "the guard's mark; it must stay the same across languages, or a mark the AI sends back would be missed",
    ("safety.py", "INVISIBLE"): "regex for invisible characters (not text)",
    ("safety.py", "_outside_place"): "regex for the character it matches (full-width colon)",
    ("folders.py", "BIG_FOLDERS"): "what it matches (folder names on a Japanese OS)",
    ("mcp_servers.py", "GUARD_MARK"): "what it matches (the opening of the guard note)",
    ("mcp_servers.py", "GUARD_MARK_SAFE"): "mark that breaks text pretending to be a guard note",
    ("mcp_servers.py", "SCHEMA_NOTE"): "3: tool declarations (prefix for argument descriptions written by a server)",
    ("mcp_sample.py", "*"): "4: sample server",
    ("lang.py", "JAPANESE"): "regex that finds Japanese characters",
    ("limits.py", "LIMITS"): "English is label_en and unit_en on the same row (checked by test_limits.test_table_follows_lang)",
    ("evaluator.py", "PASSED"): "regex that matches run_command's first line in both languages",
    ("evaluator.py", "NOTICE"): "3: the evaluator's message to the AI (measured; English is NOTICE_EN)",
}


def _jp(node) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(lang.JAPANESE.search(node.value))
    if isinstance(node, ast.JoinedStr):
        return any(_jp(v) for v in node.values)
    return False


def _is_text(node) -> bool:
    return isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str))


def _name_of_call(call: ast.Call) -> str:
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def leaks(source: str) -> list[tuple[int, str]]:
    """Strings with Japanese that are not the first argument of t()/both(), not the first of a (Japanese, English) pair, and not a docstring."""
    tree = ast.parse(source)
    ok: set[int] = set()
    found: list[tuple[int, str]] = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body \
                and isinstance(n.body[0], ast.Expr) and _is_text(n.body[0].value):
            ok.update(id(x) for x in ast.walk(n.body[0].value))
        elif isinstance(n, ast.Call) and _name_of_call(n) in ("t", "both") and len(n.args) == 2:
            ok.update(id(x) for a in n.args for x in ast.walk(a))  # includes text inside expressions (like a default inside an f-string)
            if any(_jp(x) for x in ast.walk(n.args[1])):
                found.append((n.lineno, "英語の側に日本語: " + ast.unparse(n.args[1])[:40]))
        elif isinstance(n, ast.Tuple) and len(n.elts) == 2 and all(_is_text(e) for e in n.elts) and not _jp(n.elts[1]):
            ok.update(id(x) for e in n.elts for x in ast.walk(e))
    inner = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}  # an f-string is judged as a whole
    for n in ast.walk(tree):
        if _is_text(n) and id(n) not in inner and id(n) not in ok and _jp(n):
            found.append((n.lineno, ast.unparse(n)[:40]))
    return sorted(found)


def _top_names(tree: ast.Module) -> dict[int, str]:
    """Line -> the top-level name that contains that line."""
    names = {}
    for top in tree.body:
        if isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = top.name
        elif isinstance(top, ast.Assign) and isinstance(top.targets[0], ast.Name):
            name = top.targets[0].id
        elif isinstance(top, ast.AnnAssign) and isinstance(top.target, ast.Name):
            name = top.target.id
        else:
            continue
        for line in range(top.lineno, top.end_lineno + 1):
            names[line] = name
    return names


def test_t_follows_env(monkeypatch):
    assert lang.current() is None and lang.t("あ", "a") == "あ"
    monkeypatch.setenv("RUDINEX_LANG", "en")
    assert lang.current() == "en" and lang.t("あ", "a") == "a"
    monkeypatch.setenv("RUDINEX_LANG", "ja")
    assert lang.current() == "ja" and lang.t("あ", "a") == "あ"
    for odd in ("EN", "fr", ""):
        monkeypatch.setenv("RUDINEX_LANG", odd)
        assert lang.current() is None and lang.t("あ", "a") == "あ"


def test_both_shows_both_until_chosen(monkeypatch):
    assert lang.both("起動しました", "Started") == "起動しました / Started"
    monkeypatch.setenv("RUDINEX_LANG", "en")
    assert lang.both("起動しました", "Started") == "Started"
    monkeypatch.setenv("RUDINEX_LANG", "ja")
    assert lang.both("起動しました", "Started") == "起動しました"


def test_rule_itself():
    good = '"""説明"""\nx = t("あ", "a")\ny = ("い", "i")\nz = both(f"{n} う", f"{n} u")\ndef f():\n    """関数の説明"""\n'
    assert leaks(good) == []
    assert [line for line, _ in leaks('x = "あ"\ny = f"{n} い"\nz = t("う", "う")\n')] == [1, 2, 3]
    assert leaks('x = ("あ", "い")\n') != []  # a pair where both are Japanese is not an English pair
    assert leaks('x = t(f"{n or \'不明\'} あ", f"{n or \'unknown\'} a")\n') == []
    assert [line for line, _ in leaks('x = t("あ", f"{n or \'不明\'}")\n')] == [1]  # Japanese inside an expression on the English side


def test_no_japanese_outside_t():
    problems = []
    for path in sorted(SRC.glob("*.py")):
        if (path.name, "*") in ALLOWED:
            continue
        source = path.read_text(encoding="utf-8")
        names = _top_names(ast.parse(source))
        for line, text in leaks(source):
            if (path.name, names.get(line, "")) not in ALLOWED:
                problems.append(f"{path.name}:{line}: {text}")
    assert problems == []


INDEX = SRC / "web" / "index.html"
LANG_ATTRS = ("title", "placeholder", "aria-label", "label", "alt")


def html_leaks(html: str) -> list[str]:
    """Japanese without English before <script>. Text needs data-en or data-en-html on itself or an ancestor.
    An attribute needs data-en-<attribute> on the same element. <style> must have no Japanese outside comments."""
    import re
    from html.parser import HTMLParser

    found: list[str] = []
    voids = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    class Parser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack: list[tuple[str, bool]] = []  # (tag, has English)
            self.done = False

        def handle_starttag(self, tag, attrs):
            if self.done or tag == "script":
                self.done = True
                return
            a = dict(attrs)
            for name in LANG_ATTRS:
                if lang.JAPANESE.search(a.get(name) or "") and f"data-en-{name}" not in a:
                    found.append(f"<{tag} {name}={a[name]!r}> に data-en-{name} がない")
            if tag not in voids:
                covered = "data-en" in a or "data-en-html" in a or any(c for _, c in self.stack[-1:])
                self.stack.append((tag, covered))

        def handle_endtag(self, tag):
            if self.done or tag in voids:
                return
            while self.stack and self.stack.pop()[0] != tag:
                pass

        def handle_data(self, data):
            if self.done or not lang.JAPANESE.search(data):
                return
            tag = self.stack[-1][0] if self.stack else ""
            if tag == "style":
                for line in re.sub(r"/\*.*?\*/", "", data, flags=re.S).splitlines():
                    if lang.JAPANESE.search(line):
                        found.append(f"<style> に日本語: {line.strip()[:60]}")
            elif not (self.stack and self.stack[-1][1]):
                found.append(f"<{tag}> の文に data-en がない: {data.strip()[:40]}")

    Parser().feed(html)
    return found


def test_html_rule_itself():
    assert html_leaks('<p data-en="a">あ</p><p data-en-html="<b>a</b>"><b>あ</b></p><input placeholder="い" data-en-placeholder="i">'
                      '<style>/* 注 */ a { color: red; }</style><script>"う"</script><p>え</p>') == []
    assert len(html_leaks('<p>あ</p><input title="い"><style>a::after { content: "う"; }</style><p data-en="x"><b>え</b></p>')) == 3


def test_html_static_text_has_english():
    assert html_leaks(INDEX.read_text(encoding="utf-8")) == []


# Japanese strings allowed outside T() in the screen's JS (a part of that line). They match text the server writes
JS_ALLOWED: dict[str, str] = {
    "/^(# Rudinex のメモリ|": "Matches the memory heading the server writes (memory.HEADER, its English and the old headings); not shown to the person.",
    "/^(（ここまでの会話を、AI が要約したものです。[^）]*）|": "Matches the summary marker the server writes (agent.SUMMARY_HEAD, with its English); not shown.",
    "/^(【柵からの注意】外のサーバー|": "Matches the guard note on an MCP result (mcp_servers.RESULT_HEAD, with its English); not shown.",
    "/^(（サーバーの説明）|": "Strips the SCHEMA_NOTE mark (with its English) from a server's description; not shown.",
}


def js_tokens(src: str, comments: list[tuple[str, int]] | None = None) -> list[tuple[str, str, int]]:
    """Split JS into (kind, value, line). Kinds: str (strings and the text parts of template literals), re, id, punct.
    Comments are dropped (or collected into `comments` when given).
    For ${...} in a template literal, the tokens inside go into the same list (wrapped in { and } punct)."""
    out: list[tuple[str, str, int]] = []
    i, n, line = 0, len(src), 1
    braces: list[str] = []  # kind of each open brace ("{", or "${" of a template)

    def last():
        return out[-1] if out else ("punct", ";", 0)

    def template(i):
        nonlocal line
        start, text = line, ""
        while i < n:
            c = src[i]
            if c == "\\":
                text += src[i:i + 2]
                i += 2
            elif c == "`":
                out.append(("str", text, start))
                return i + 1
            elif src.startswith("${", i):
                out.append(("str", text, start))
                out.append(("punct", "{", line))
                braces.append("${")
                return i + 2
            else:
                line += c == "\n"
                text += c
                i += 1
        raise ValueError("閉じていないテンプレート文字列")

    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
        elif c.isspace():
            i += 1
        elif src.startswith("//", i):
            end = src.find("\n", i) if "\n" in src[i:] else n
            if comments is not None:
                comments.append((src[i:end], line))
            i = end
        elif src.startswith("/*", i):
            end = src.index("*/", i) + 2
            if comments is not None:
                comments.append((src[i:end], line))
            line += src.count("\n", i, end)
            i = end
        elif c in "\"'":
            j = i + 1
            while src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(("str", src[i + 1:j], line))
            i = j + 1
        elif c == "`":
            i = template(i + 1)
        elif c == "/":
            kind, value, _ = last()
            regex = kind in ("punct",) and value not in (")", "]", "}") or kind == "id" and value in ("return", "typeof", "case", "in", "of")
            if not regex:
                out.append(("punct", "/", line))
                i += 1
                continue
            j, klass = i + 1, False
            while klass or src[j] != "/":
                klass = (klass or src[j] == "[") and src[j] != "]"
                j += 2 if src[j] == "\\" else 1
            out.append(("re", src[i + 1:j], line))
            i = j + 1
        elif c.isalnum() or c in "_$":
            j = i
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            out.append(("id", src[i:j], line))
            i = j
        elif c == "{":
            braces.append("{")
            out.append(("punct", "{", line))
            i += 1
        elif c == "}":
            out.append(("punct", "}", line))
            i += 1
            if braces and braces.pop() == "${":
                i = template(i)
        else:
            out.append(("punct", c, line))
            i += 1
    return out


def js_leaks(src: str) -> list[str]:
    """Japanese strings not inside the first argument of T(), plus Japanese inside T()'s second (English) argument."""
    tokens = js_tokens(src)
    lines = src.split("\n")
    role = [""] * len(tokens)  # "ja": first argument of T(), "en": second
    for k, (kind, value, _) in enumerate(tokens):
        if kind == "id" and value == "T" and k + 1 < len(tokens) and tokens[k + 1][1] == "(" \
                and not (k and tokens[k - 1][1] in (".", "function")):
            depth, arg = 0, 0
            for m in range(k + 1, len(tokens)):
                v = tokens[m][1] if tokens[m][0] == "punct" else ""
                if v in "([{" and v:
                    depth += 1
                    if depth == 1:
                        continue
                elif v in ")]}" and v:
                    depth -= 1
                    if depth == 0:
                        break
                elif v == "," and depth == 1:
                    arg += 1
                    continue
                role[m] = role[m] or ("ja" if arg == 0 else "en")
    found = []
    for (kind, value, line), r in zip(tokens, role):
        if kind not in ("str", "re") or not lang.JAPANESE.search(value):
            continue
        if r == "en":
            found.append(f"{line}: 英語の側に日本語: {value[:40]}")
        elif r != "ja" and not any(allowed in lines[line - 1] for allowed in JS_ALLOWED):
            found.append(f"{line}: {value[:40]}")
    return found


def test_js_rule_itself():
    good = 'const a = T("あ", "a"); // コメント「い」\n/* う */ const b = T(`${n} え ${x ? "お" : "か"}`, `${n} e`);\nconst c = x / 2 / y;\n'
    assert js_leaks(good) == []
    bad = 'const a = "あ";\nconst b = T("い", "う");\nconst c = `${T("え", "e")} お`;\nconst d = /か/.test(x);\nh("p", {}, "き");\n'
    assert [x.split(":")[0] for x in js_leaks(bad)] == ["1", "2", "3", "4", "5"]


def test_js_strings_use_T():
    html = INDEX.read_text(encoding="utf-8")
    script = html[html.index("<script>") + len("<script>"):html.rindex("</script>")]
    offset = html[:html.index("<script>")].count("\n")
    assert [f"index.html:{int(x.split(':')[0]) + offset}:{x.split(':', 1)[1]}" for x in js_leaks(script)] == []


ROOT = SRC.parent


def comment_leaks(source: str) -> list[int]:
    """Lines of Python comments and docstrings that contain Japanese."""
    found = [tok.start[0] for tok in tokenize.generate_tokens(io.StringIO(source).readline)
             if tok.type == tokenize.COMMENT and lang.JAPANESE.search(tok.string)]
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body \
                and isinstance(n.body[0], ast.Expr) and _is_text(n.body[0].value) and _jp(n.body[0].value):
            found.append(n.body[0].lineno)
    return sorted(found)


def test_comment_rule_itself():
    src = '"""モジュール"""\nx = t("あ", "a")  # い\n# fine\ndef f():\n    """Doc."""\n    return "う"\nclass C:\n    """え"""\n'
    assert comment_leaks(src) == [1, 2, 8]
    found: list[tuple[str, int]] = []
    js_tokens('const a = "あ"; // い\n/* う */ const b = 1;\n', found)
    assert found == [("// い", 1), ("/* う */", 2)]


def test_comments_in_english():
    problems = []
    for path in sorted([*SRC.glob("*.py"), *(ROOT / "tests").glob("*.py"), *(ROOT / "dev").glob("*.py")]):
        problems += [f"{path.relative_to(ROOT)}:{line}" for line in comment_leaks(path.read_text(encoding="utf-8"))]
    html = INDEX.read_text(encoding="utf-8")
    offset = html[:html.index("<script>")].count("\n")
    found: list[tuple[str, int]] = []
    js_tokens(html[html.index("<script>") + len("<script>"):html.rindex("</script>")], found)
    problems += [f"index.html:{line + offset}" for text, line in found if lang.JAPANESE.search(text)]
    for m in re.finditer(r"/\*.*?\*/|<!--.*?-->", html[:html.index("<script>")], re.S):
        if lang.JAPANESE.search(m.group()):
            problems.append(f"index.html:{html.count(chr(10), 0, m.start()) + 1}")
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    problems += [f".gitignore:{k}" for k, text in enumerate(gitignore, 1) if text.startswith("#") and lang.JAPANESE.search(text)]
    assert problems == []


# Japanese that README.md may show: marks that stay Japanese even in English (docs/design-i18n-4.md)
README_ALLOWED = ("[伏せたキー]",)


def test_readme_in_english():
    lines = (ROOT / "README.md").read_text("utf-8").splitlines()
    left = [f"README.md:{k}: {text}" for k, text in enumerate(lines, 1)
            if lang.JAPANESE.search(re.sub("|".join(map(re.escape, README_ALLOWED)), "", text).replace("[日本語](README.ja.md)", ""))]
    assert left == [], "\n".join(left)
