"""Checks for the lessons in lecture_JP/ and lecture/ (docs/design-lecture.md).

The lessons are plain HTML files. These tests keep the links between them working, keep the basic lessons free of code,
and make a code lesson fail when the code it quotes changes.
"""
import re
from html.parser import HTMLParser
from pathlib import Path

from test_words import OLD

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = [f for f in (ROOT / "lecture_JP", ROOT / "lecture") if f.exists()]
LESSON = re.compile(r"^(\d\d)-[a-z0-9-]+\.html$")
FORBIDDEN = re.compile(r"寄付|donate|同僚|colleague", re.IGNORECASE)


class Page(HTMLParser):
    """Collects the links, the prev/next links, and the code blocks of one page."""

    def __init__(self, path: Path):
        super().__init__()
        self.links: list[str] = []  # href and src that point to files
        self.rel: dict[str, str] = {}  # {"prev": href, "next": href, "index": href}
        self.assets: list[str] = []  # stylesheets, scripts and images
        self.pres: list[tuple[str | None, str]] = []  # (data-file, text)
        self._pre: list | None = None
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in ("href", "src"):
            if a.get(key):
                self.links.append(a[key])
        if tag == "a" and a.get("rel") in ("prev", "next", "index"):
            self.rel[a["rel"]] = a["href"]
        if (tag == "link" and a.get("rel") == "stylesheet") or tag in ("script", "img"):
            self.assets.append(a.get("href") or a.get("src") or "")
        if tag == "pre":
            self._pre = [a.get("data-file"), ""]

    def handle_data(self, data):
        if self._pre is not None:
            self._pre[1] += data

    def handle_endtag(self, tag):
        if tag == "pre" and self._pre is not None:
            self.pres.append((self._pre[0], self._pre[1]))
            self._pre = None


def lessons(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if LESSON.match(p.name))


def pages(folder: Path) -> list[Path]:
    """Every HTML page of one language: index.html, the basic lessons and the code lessons."""
    code = folder / "code"
    return [folder / "index.html", *lessons(folder), *(lessons(code) if code.exists() else [])]


def is_local(link: str) -> bool:
    return not re.match(r"^[a-z]+:|^#|^//", link)


def test_there_is_a_japanese_folder():
    assert (ROOT / "lecture_JP" / "index.html").exists()


def test_index_lists_every_lesson():
    for folder in FOLDERS:
        index = Page(folder / "index.html")
        listed = {link.split("#")[0] for link in index.links if is_local(link)}
        want = {p.name for p in lessons(folder)}
        if (folder / "code").exists():
            want |= {f"code/{p.name}" for p in lessons(folder / "code")}
        assert want <= listed, f"{folder.name}/index.html does not link to {sorted(want - listed)}"


def test_every_lesson_links_back_to_the_index():
    for folder in FOLDERS:
        for path in pages(folder)[1:]:
            back = Page(path).rel.get("index")
            assert back and (path.parent / back).resolve() == (folder / "index.html").resolve(), f"{path.relative_to(ROOT)}: no rel=index link"


def test_prev_and_next_follow_the_numbers():
    for folder in FOLDERS:
        for group in (lessons(folder), lessons(folder / "code") if (folder / "code").exists() else []):
            for i, path in enumerate(group):
                rel = Page(path).rel
                assert rel.get("prev") == (group[i - 1].name if i > 0 else None), f"{path.relative_to(ROOT)}: prev"
                assert rel.get("next") == (group[i + 1].name if i + 1 < len(group) else None), f"{path.relative_to(ROOT)}: next"


def test_links_point_to_files_that_exist():
    for folder in FOLDERS:
        for path in pages(folder):
            for link in Page(path).links:
                if is_local(link):
                    target = (path.parent / link.split("#")[0]).resolve()
                    assert target.exists(), f"{path.relative_to(ROOT)}: {link} does not exist"


def test_nothing_is_loaded_from_outside():
    """So a lesson looks the same when opened as a file, offline, and on GitHub Pages."""
    for folder in FOLDERS:
        for path in pages(folder):
            outside = [a for a in Page(path).assets if not is_local(a)]
            assert not outside, f"{path.relative_to(ROOT)}: {outside}"


def test_basic_lessons_quote_no_code():
    """Learners who cannot read Python must be able to finish the basic lessons (the code is in code/)."""
    for folder in FOLDERS:
        for path in lessons(folder):
            quoted = [f for f, _ in Page(path).pres if f]
            assert not quoted, f"{path.relative_to(ROOT)} quotes {quoted}; put it in code/"


def test_code_excerpts_are_still_in_the_code():
    """Each line of a <pre data-file="..."> must still be in that file. Lines of only "..." are skipped."""
    for folder in FOLDERS:
        code = folder / "code"
        for path in lessons(code) if code.exists() else []:
            for name, text in Page(path).pres:
                if not name:
                    continue
                source = (ROOT / name).read_text(encoding="utf-8")
                for line in text.strip("\n").splitlines():
                    line = line.strip()
                    if line and line != "...":
                        assert line in source, f"{path.relative_to(ROOT)}: not in {name}: {line}"


def test_no_forbidden_or_old_words():
    for folder in FOLDERS:
        for path in [*pages(folder), *folder.glob("*.css")]:
            for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                assert not FORBIDDEN.search(line), f"{path.relative_to(ROOT)}:{i}: {line.strip()[:80]}"
                assert not OLD.search(line), f"{path.relative_to(ROOT)}:{i}: old word: {line.strip()[:80]}"


def test_both_languages_have_the_same_files():
    if len(FOLDERS) < 2:
        return
    names = [sorted(str(p.relative_to(f)) for p in pages(f)) for f in FOLDERS]
    assert names[0] == names[1]
