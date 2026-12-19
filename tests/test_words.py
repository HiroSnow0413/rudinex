"""Words replaced in the 2026-12 word review (docs/design-words.md) must not come back."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["README.ja.md", "rudinex/web/index.html", *sorted(str(p.relative_to(ROOT)) for p in (ROOT / "rudinex").glob("*.py"))]
OLD = re.compile(r"業務日誌|日誌|台本|道具(?!箱)|説明書|ひな形|見本|外の道具|作業場|安全装置|ステップ")
# The old memory headings are still read, so their text stays where they are matched
ALLOWED = ["# 業務日誌（Rudinex の Memory）"]


def test_old_words_are_gone():
    found = []
    for name in FILES:
        for i, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1):
            for a in ALLOWED:
                line = line.replace(a, "")
            if OLD.search(line):
                found.append(f"{name}:{i}: {line.strip()[:80]}")
    assert not found, "\n".join(found)
