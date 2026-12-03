"""言語の切り替え（t）と、日本語の文が t() の外に残っていないかを調べるテスト。"""

import ast
from pathlib import Path

from rudinex import lang

SRC = Path(lang.__file__).parent

# 日本語のままでよい文（モジュールの直下の名前ごと）。理由は「3」（本物の AI で測り直す）か「4」（ファイルの中身として扱う）
ALLOWED: dict[tuple[str, str], str] = {
    **{("brain.py", n): "3: 台本（本物の AI で測った文）" for n in (
        "BASE_RULES", "EDIT_RULE", "SEARCH_RULE", "MCP_RULE", "FOLDER_RULE", "PROJECT_RULE",
        "PROJECT_AGENTS_MD", "MEMORY_RULE", "MEMORY_HEAD", "OS_NAMES", "SKILLS_HEAD", "AGENTS_HEAD", "ANSWER_LINE")},
    ("agent.py", "COMPACT_RULES"): "3: 会話を縮める指示（言語の1行は t() で入れる）",
    ("agent.py", "SUMMARY_HEAD"): "3: 要約の頭（画面の正規表現も照らしている）",
    ("agent.py", "LENGTH_LINE"): "3: 縮める指示の言語の1行（English でも日本語の指示の中の1行）",
    ("agent.py", "transcript"): "3: 要約に送る記録の見出しの形（【】の置き換えは仕込み対策）",
    ("tools.py", "RULES_HEAD"): "3: スキルの手順書を囲む柵の文（測った）",
    ("tools.py", "RULES_TAIL"): "3: スキルの手順書を囲む柵の文（測った）",
    ("tools.py", "DECLARATIONS"): "3: 道具の説明書",
    ("brain_openai.py", "NAMESPACE_DESCRIPTION"): "3: 道具の説明書（ChatGPT に渡す道具のまとまりの説明）",
    **{("mcp_servers.py", n): "3: MCP の結果と説明を囲む柵の文（測った）" for n in (
        "TOOL_HEAD", "TOOL_TAIL", "RESULT_HEAD", "RESULT_TAIL")},
    ("memory.py", "HEADER"): "4: 業務日誌のファイルの見出し（ファイルの中身）",
    ("memory.py", "SENTENCE_ENDS"): "重なりを比べるときに除く句読点（文ではない）",
    ("safety.py", "INJECTION_PATTERNS"): "照らす相手が日本語の正規表現（仕込みの言い回し）",
    **{("safety.py", n): "3: 道具の結果に柵が足す注意書き（測った）" for n in ("GUARD_HEAD", "GUARD_QUOTE", "GUARD_INJECTION", "GUARD_INVISIBLE")},
    ("safety.py", "REDACTED"): "柵の印。言語を変えても同じ印でないと、AI が送り返した印を見落とす",
    ("safety.py", "INVISIBLE"): "見えない文字の正規表現（文ではない）",
    ("safety.py", "_outside_place"): "照らす相手の文字（全角のコロン）の正規表現",
    ("folders.py", "BIG_FOLDERS"): "照らす相手（日本語の OS のフォルダの名前）",
    ("mcp_servers.py", "GUARD_MARK"): "照らす相手（柵の注意書きの頭）",
    ("mcp_servers.py", "GUARD_MARK_SAFE"): "柵の注意書きのふりを崩す印",
    ("mcp_servers.py", "SCHEMA_NOTE"): "3: 道具の説明書（サーバーが書いた引数の説明の頭）",
    ("mcp_sample.py", "*"): "4: サンプルのサーバー",
    ("lang.py", "JAPANESE"): "日本語の文字を見つける正規表現",
    ("limits.py", "LIMITS"): "英語は同じ行の label_en と unit_en（test_limits の test_table_follows_lang が見る）",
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
    """日本語を含む文字列のうち、t()/both() の1つ目の引数でも、(日本語, English) の組の1つ目でも、docstring でもないもの。"""
    tree = ast.parse(source)
    ok: set[int] = set()
    found: list[tuple[int, str]] = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body \
                and isinstance(n.body[0], ast.Expr) and _is_text(n.body[0].value):
            ok.update(id(x) for x in ast.walk(n.body[0].value))
        elif isinstance(n, ast.Call) and _name_of_call(n) in ("t", "both") and len(n.args) == 2:
            ok.update(id(x) for a in n.args for x in ast.walk(a))  # 式の中の文（f"{x or '不明'}" など）も含む
            if any(_jp(x) for x in ast.walk(n.args[1])):
                found.append((n.lineno, "英語の側に日本語: " + ast.unparse(n.args[1])[:40]))
        elif isinstance(n, ast.Tuple) and len(n.elts) == 2 and all(_is_text(e) for e in n.elts) and not _jp(n.elts[1]):
            ok.update(id(x) for e in n.elts for x in ast.walk(e))
    inner = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}  # f-string は全体で見る
    for n in ast.walk(tree):
        if _is_text(n) and id(n) not in inner and id(n) not in ok and _jp(n):
            found.append((n.lineno, ast.unparse(n)[:40]))
    return sorted(found)


def _top_names(tree: ast.Module) -> dict[int, str]:
    """行 → その行を含む、モジュールの直下の名前。"""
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
    assert leaks('x = ("あ", "い")\n') != []  # 2つとも日本語の組は、英語の組ではない
    assert leaks('x = t(f"{n or \'不明\'} あ", f"{n or \'unknown\'} a")\n') == []
    assert [line for line, _ in leaks('x = t("あ", f"{n or \'不明\'}")\n')] == [1]  # 英語の側の式に日本語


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
    """<script> より前の、英語のない日本語。本文は、自分か祖先に data-en か data-en-html があること。
    属性は、同じ要素に data-en-<属性> があること。<style> は、コメントを除いて日本語がないこと。"""
    import re
    from html.parser import HTMLParser

    found: list[str] = []
    voids = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    class Parser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack: list[tuple[str, bool]] = []  # (タグ, 英語があるか)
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


# 画面の JS で、T() の外に置いてよい日本語の文字列（その行の中身の一部）。サーバーの文と照らすもの
JS_ALLOWED: dict[str, str] = {
    "/^# 業務日誌（Rudinex の Memory）\\s*/": "Matches the journal heading the server writes (memory.py); not shown to the person.",
    "/^（ここまでの会話を、AI が要約したものです。[^）]*）\\n\\n/": "Matches the summary marker the server writes (conversation.py); not shown.",
    "/^【柵からの注意】外のサーバー/": "Matches the guard note sent to the AI (mcp_servers.GUARD_MARK); kept in Japanese because it was measured.",
    "/^（サーバーの説明）/": "Strips the SCHEMA_NOTE mark from a server's description; not shown.",
}


def js_tokens(src: str) -> list[tuple[str, str, int]]:
    """JS を (種類, 中身, 行) に分ける。種類は str（文字列とテンプレート文字列の文の部分）、re、id、punct。コメントは捨てる。
    テンプレート文字列の ${…} は、中の字句を同じ並びに出す（{ と } の punct で囲む）。"""
    out: list[tuple[str, str, int]] = []
    i, n, line = 0, len(src), 1
    braces: list[str] = []  # 開いている { の種類（"{" か、テンプレートの "${"）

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
            i = src.find("\n", i) if "\n" in src[i:] else n
        elif src.startswith("/*", i):
            end = src.index("*/", i) + 2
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
    """日本語の文字列のうち、T() の1つ目の引数の中でないもの。T() の2つ目の引数（英語）の中の日本語も。"""
    tokens = js_tokens(src)
    lines = src.split("\n")
    role = [""] * len(tokens)  # "ja"：T() の1つ目、"en"：2つ目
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
