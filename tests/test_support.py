"""The support (Stripe) link is written in 4 places. Find mismatches, test links, and words that must not be used (docs/design-support.md)."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "rudinex/web/index.html"
README = ROOT / "README.ja.md"
README_EN = ROOT / "README.md"
FUNDING = ROOT / ".github/FUNDING.yml"
LAW = "https://wonder-create.jp/legal/transactions/"
SELLER = f"応援は、株式会社 WONDER CREATE が Stripe で受け付けます（[特定商取引法に基づく表記]({LAW})）。"
SELLER_EN = f"Support is received by WONDER CREATE Inc. through Stripe ([Legal notice (Specified Commercial Transactions Act, in Japanese)]({LAW}))."
FILES = {"html": "rudinex/web/index.html", "readme": "README.ja.md", "readme_en": "README.md", "funding": ".github/FUNDING.yml"}
HEADS = {"readme": "\n## 応援\n", "readme_en": "\n## Support\n"}


def wanted(url: str) -> dict:
    """The lines that should be there as is in the 4 places when the link is url (if empty, until the release day). The lines copied on release day are these too (docs/design-support.md section 4)."""
    return {
        "html": [f'let SUPPORT_URL = "{url}";', f'const LAW_URL = "{LAW}";'],
        "readme": [f"[応援する（Stripe）]({url})", SELLER] if url else ["[応援する（準備中）](#)"],
        "readme_en": [f"[Support Rudinex (Stripe)]({url})", SELLER_EN] if url else ["[Support Rudinex (coming soon)](#)"],
        "funding": [f'custom: ["{url}"]'] if url else ["custom:"],
    }


def problems(html: str, readme: str, readme_en: str, funding: str) -> list[str]:
    """The list of mismatches across the 4 places. Empty if none. If any one has the link, it assumes it should be written in all 3."""
    sections = {k: "".join(text.split(HEADS[k], 1)[1:]).split("\n## ", 1)[0] for k, text in (("readme", readme), ("readme_en", readme_en))}
    texts = {"html": html, **sections, "funding": re.sub(r"^\s*(#.*)?\n", "", funding, flags=re.M)}
    where = {"html": r'SUPPORT_URL = "(.*?)"', "readme": r"\[応援する.*?\]\((.*?)\)", "readme_en": r"\[Support Rudinex.*?\]\((.*?)\)", "funding": r"(https?://[^\s\"'\]]+)"}
    links = {k: m[1] if (m := re.search(pattern, texts[k])) and m[1] != "#" else "" for k, pattern in where.items()}
    urls = set(links.values()) - {""}
    if len(urls) > 1:
        return ["リンクが1つに決まらない：" + "、".join(f"{FILES[k]} は「{v}」" for k, v in links.items())]
    url = urls.pop() if urls else ""
    found = []
    if url and not re.fullmatch(r"https://buy\.stripe\.com/(?!x+\b)[A-Za-z0-9]+(\?locale=ja)?", url):
        found.append(f"本番の Stripe の Payment Link でない（付けてよいのは ?locale=ja だけ）：{url}")
    for k, lines in wanted(url).items():
        found += [f"{FILES[k]} に、この1行をそのまま書く：{line}" for line in lines if line not in texts[k].splitlines()]
    for k, section in sections.items():
        if re.search(r"<!--|-->|```|~~~", section):
            found.append(f"{FILES[k]} の応援の節に、コメントかコードの囲いがある（会社の行が見えなくなる）")
        if not url and LAW in section:
            found.append(f"{FILES[k]} の会社の行は、リンクを書くまで出さない")
    if len(texts["funding"].splitlines()) != 1:
        found.append(".github/FUNDING.yml は、コメントのほかは custom の1行だけにする")
    return found


URL = "https://buy.stripe.com/abc123"
DAY = {  # after the release day
    "html": f'// 応援\nlet SUPPORT_URL = "{URL}";\nconst LAW_URL = "{LAW}";\n',
    "readme": f"# Rudinex\n\n## 応援\n\n無料です。\n\n[応援する（Stripe）]({URL})\n\n{SELLER}\n\n## ライセンス\n",
    "readme_en": f"# Rudinex\n\n## Support\n\nIt is free.\n\n[Support Rudinex (Stripe)]({URL})\n\n{SELLER_EN}\n\n## License\n",
    "funding": f'# Sponsor ボタン\ncustom: ["{URL}"]\n',
}
TODAY = {  # until the release day
    "html": DAY["html"].replace(URL, ""),
    "readme": "# Rudinex\n\n## 応援\n\n無料です。\n\n[応援する（準備中）](#)\n\n## ライセンス\n",
    "readme_en": "# Rudinex\n\n## Support\n\nIt is free.\n\n[Support Rudinex (coming soon)](#)\n\n## License\n",
    "funding": "# Sponsor ボタン\ncustom:\n",
}


def read_all() -> dict:
    return {"html": HTML.read_text("utf-8"), "readme": README.read_text("utf-8"), "readme_en": README_EN.read_text("utf-8"), "funding": FUNDING.read_text("utf-8")}


def day(**change) -> dict:
    """Of the 4 sentences after the release day, change only the {file: (before, after)} ones."""
    assert all(a in DAY[k] for k, (a, _) in change.items()), "変える文が見つからない"
    return {**DAY, **{k: DAY[k].replace(a, b) for k, (a, b) in change.items()}}


def everywhere(url: str) -> dict:
    return {k: v.replace(URL, url) for k, v in DAY.items()}


def test_real_files():
    assert problems(**read_all()) == []


def test_right_ways():
    assert problems(**TODAY) == []
    assert problems(**DAY) == []
    assert problems(**everywhere(URL + "?locale=ja")) == []


BAD_URL = "本番の Stripe の Payment Link でない"


@pytest.mark.parametrize("texts, named", [
    # forgot to write: the name of the place forgotten appears, and the place written correctly does not
    pytest.param({**DAY, "html": TODAY["html"]}, ["rudinex/web/index.html"], id="index.html だけ忘れた"),
    pytest.param({**DAY, "readme": TODAY["readme"]}, ["README.ja.md"], id="README だけ忘れた"),
    pytest.param({**DAY, "readme_en": TODAY["readme_en"]}, ["README.md"], id="英語の README だけ忘れた"),
    pytest.param({**DAY, "funding": TODAY["funding"]}, [".github/FUNDING.yml"], id="FUNDING.yml だけ忘れた"),
    pytest.param({**TODAY, "html": DAY["html"]}, ["README.ja.md", "README.md", ".github/FUNDING.yml"], id="index.html だけ書いた"),
    pytest.param({**TODAY, "readme": DAY["readme"]}, ["rudinex/web/index.html", "README.md", ".github/FUNDING.yml"], id="README だけ書いた"),
    pytest.param({**TODAY, "readme_en": DAY["readme_en"]}, ["rudinex/web/index.html", "README.ja.md", ".github/FUNDING.yml"], id="英語の README だけ書いた"),
    pytest.param({**TODAY, "funding": DAY["funding"]}, ["rudinex/web/index.html", "README.ja.md", "README.md"], id="FUNDING.yml だけ書いた"),
    # two kinds of links, or not a production Payment Link
    pytest.param(day(readme=(URL, URL + "x")), ["リンクが1つに決まらない"], id="README だけ違う"),
    pytest.param(day(readme_en=(URL, URL + "x")), ["リンクが1つに決まらない"], id="英語の README だけ違う"),
    pytest.param(day(funding=(URL, URL + "x")), ["リンクが1つに決まらない"], id="FUNDING.yml だけ違う"),
    pytest.param(everywhere("https://buy.stripe.com/test_abc123"), [BAD_URL], id="テスト用のリンク"),
    pytest.param(everywhere("https://donate.stripe.com/abc123"), [BAD_URL], id="donate.stripe.com"),
    pytest.param(everywhere("http://buy.stripe.com/abc123"), [BAD_URL], id="http"),
    pytest.param(everywhere("https://buy.stripe.com.example.com/abc123"), [BAD_URL], id="似た名前のサイト"),
    pytest.param(everywhere("https://buy.stripe.com/xxxx"), [BAD_URL], id="設計書の見本のまま"),
    pytest.param(everywhere("https://buy.stripe.com/本物のリンク"), [BAD_URL], id="日本語"),
    # README: the company line must be visible as one line
    pytest.param(day(readme=("（Stripe）]", "（準備中）]")), ["README.ja.md"], id="準備中のまま"),
    pytest.param(day(readme=(SELLER, f"<!-- 手順\n{SELLER}\n-->")), ["README.ja.md"], id="会社の行がコメントの中"),
    pytest.param(day(readme=(SELLER, f"<!-- 手順\n{SELLER}")), ["README.ja.md"], id="コメントの終わりだけ消した"),
    pytest.param(day(readme=(SELLER, f"<!-- 手順\n-->{SELLER}")), ["README.ja.md"], id="コメントの終わりが会社の行の頭"),
    pytest.param(day(readme=(SELLER, f"{SELLER}\n-->")), ["README.ja.md"], id="コメントの始まりだけ消した"),
    pytest.param(day(readme=(SELLER, f"```\n{SELLER}\n```")), ["README.ja.md"], id="会社の行がコードの中"),
    pytest.param(day(readme=(SELLER, f"    {SELLER}")), ["README.ja.md"], id="会社の行が字下げでコードになる"),
    pytest.param(day(readme=(SELLER, f"[特定商取引法に基づく表記]({LAW})")), ["README.ja.md"], id="会社名がない"),
    pytest.param(day(readme=(SELLER, "")), ["README.ja.md"], id="会社の行がない"),
    pytest.param(day(readme=("## 応援", "## 支援")), ["README.ja.md"], id="応援の節がない"),
    pytest.param({**TODAY, "readme": TODAY["readme"].replace("(#)", f"(#)\n\n{SELLER}")}, ["README.ja.md"], id="リンクがないのに会社の行"),
    pytest.param({**TODAY, "readme": TODAY["readme"].replace("（準備中）", "（Stripe）")}, ["README.ja.md"], id="リンクがないのにボタンが Stripe"),
    pytest.param(day(readme_en=(SELLER_EN, "")), ["README.md"], id="英語の会社の行がない"),
    pytest.param(day(readme_en=(SELLER_EN, f"<!-- x\n{SELLER_EN}\n-->")), ["README.md"], id="英語の会社の行がコメントの中"),
    pytest.param(day(readme_en=("## Support", "## Help")), ["README.md"], id="英語の応援の節がない"),
    # FUNDING.yml: only the one decided line that GitHub can read
    pytest.param(day(funding=("custom: [", "custom:[")), [".github/FUNDING.yml"], id="コロンのあとに空白がない"),
    pytest.param(day(funding=('"]', '"]\ncustom:')), [".github/FUNDING.yml"], id="custom が2つ"),
    pytest.param(day(funding=('"]', '"]\n  x: [')), [".github/FUNDING.yml"], id="壊れた YAML"),
    pytest.param(day(funding=("custom:", "# custom:")), [".github/FUNDING.yml"], id="custom がコメントの中"),
    # screen
    pytest.param(day(html=(LAW, LAW + "x")), ["rudinex/web/index.html"], id="画面の表記のリンクが違う"),
    pytest.param(day(html=("let SUPPORT_URL", "const SUPPORT_URL")), ["rudinex/web/index.html"], id="画面の確認が入れ替えられない"),
    pytest.param(day(html=("let SUPPORT_URL", "// let SUPPORT_URL")), ["rudinex/web/index.html"], id="画面の定数がコメントの中"),
])
def test_mistakes(texts, named):
    found = "\n".join(problems(**texts))
    assert found, "食い違いを見逃した"
    for name in named:
        assert name in found, f"{name} が出ない: {found}"
    if named[0] in FILES.values():  # name only the places to fix
        assert [f for f in FILES.values() if f in found] == [f for f in FILES.values() if f in named], found


def test_design_has_the_lines():
    """The lines copied on release day are there as is in the design document section 4."""
    doc = (ROOT / "docs/design-support.md").read_text("utf-8").splitlines()
    lines = wanted("https://buy.stripe.com/xxxx")
    del lines["readme_en"]  # the English README came after the release day (docs/design-i18n-4.md)
    for line in sum(lines.values(), []):
        assert line in doc, f"設計書にない行: {line}"


def test_words():
    """Do not use words for a purpose that cannot be received with Stripe in Japan, in public text or in code names."""
    files = [p for top in ("rudinex", ".github") for p in (ROOT / top).rglob("*") if p.is_file() and p.suffix not in (".png", ".pyc") and p.name != ".DS_Store"]
    assert HTML in files and FUNDING in files
    for path in [README, README_EN, *files]:
        hit = re.search(r"寄付|募金|donat", path.read_text("utf-8"), re.I)
        assert not hit, f"{path.relative_to(ROOT)} に「{hit[0]}」がある"
