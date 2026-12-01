"""応援（Stripe）のリンクは3か所に書く。食い違い、テスト用のリンク、使ってはいけない語を見つける（docs/design-support.md）。"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "rudinex/web/index.html"
README = ROOT / "README.md"
FUNDING = ROOT / ".github/FUNDING.yml"
LAW = "https://wonder-create.jp/legal/transactions/"


def problems(html: str, readme: str, funding: str) -> list[str]:
    """3か所の食い違いの一覧。なければ空。"""
    found = []
    section = readme.split("\n## 応援\n", 1)[-1].split("\n## ", 1)[0]
    shown = re.sub(r"<!--.*?-->", "", section, flags=re.S)  # 読む人に見える文
    button = re.search(r"\[応援する（(.+?)）\]\((.*?)\)", shown)
    const = re.search(r'^let SUPPORT_URL = "(.*)";', html, re.M)
    custom = re.search(r"^custom:[ \t]*(.*)$", funding, re.M)
    if not (button and const and custom):
        return ["リンクを書く場所が見つからない（index.html の SUPPORT_URL、README の［応援する］、FUNDING.yml の custom）"]
    url = const[1]
    if button[2] != (url or "#"):
        found.append(f"README のリンクが違う: {button[2]}")
    if re.sub(r"#.*", "", custom[1]).strip() != (f'["{url}"]' if url else ""):
        found.append(f"FUNDING.yml のリンクが違う: {custom[1]}")
    if button[1] != ("Stripe" if url else "準備中"):
        found.append(f"README のボタンの文が違う: {button[1]}")
    if url and not re.fullmatch(r"https://buy\.stripe\.com/(?!test_)\w+(\?locale=\w+)?", url):
        found.append(f"本番の Stripe の Payment Link でない: {url}")
    if (LAW in shown) != bool(url):
        found.append("README の会社の行は、リンクがあるときだけ表に出す")
    if LAW not in section or LAW not in html:
        found.append("特定商取引法に基づく表記へのリンクがない")
    return found


URL = "https://buy.stripe.com/abc123"
SELLER = f"応援は、株式会社 WONDER CREATE が Stripe で受け付けます（[特定商取引法に基づく表記]({LAW})）。"
OK = {
    "html": f'// 応援\nlet SUPPORT_URL = "{URL}";\nconst LAW_URL = "{LAW}";\n',
    "readme": f"# Rudinex\n\n## 応援\n\n[応援する（Stripe）]({URL})\n\n{SELLER}\n\n## ライセンス\n",
    "funding": f'# Sponsor ボタン\ncustom: ["{URL}"]\n',
}


def everywhere(url: str) -> dict:
    return {k: v.replace(URL, url) for k, v in OK.items()}


def test_today():
    assert problems(HTML.read_text("utf-8"), README.read_text("utf-8"), FUNDING.read_text("utf-8")) == []


def test_published():
    assert problems(**OK) == []
    assert problems(**everywhere(URL + "?locale=ja")) == []


@pytest.mark.parametrize("texts", [
    pytest.param({**OK, "html": OK["html"].replace(URL, "")}, id="index.html だけ空"),
    pytest.param({**OK, "funding": "custom:\n"}, id="FUNDING.yml だけ空"),
    pytest.param({**OK, "readme": OK["readme"].replace(URL, "#")}, id="README だけ空"),
    pytest.param({**OK, "readme": OK["readme"].replace(URL, URL + "x")}, id="README だけ違う"),
    pytest.param({**OK, "funding": OK["funding"].replace(URL, URL + "x")}, id="FUNDING.yml だけ違う"),
    pytest.param({**OK, "funding": "# custom: []\n"}, id="FUNDING.yml に custom がない"),
    pytest.param(everywhere("https://buy.stripe.com/test_abc123"), id="テスト用のリンク"),
    pytest.param(everywhere("https://donate.stripe.com/abc123"), id="donate.stripe.com"),
    pytest.param(everywhere("http://buy.stripe.com/abc123"), id="http"),
    pytest.param(everywhere("https://buy.stripe.com.example.com/abc123"), id="似た名前のサイト"),
    pytest.param({**OK, "readme": OK["readme"].replace("（Stripe）]", "（準備中）]")}, id="準備中のまま"),
    pytest.param({**OK, "readme": OK["readme"].replace(SELLER, f"<!-- {SELLER} -->")}, id="会社の行がコメントの中"),
    pytest.param({**OK, "html": OK["html"].replace(LAW, "")}, id="画面に表記へのリンクがない"),
])
def test_mistakes(texts):
    assert problems(**texts)


def test_words():
    """日本の Stripe では受け取れない名目の語を、公開する文にもコードの名前にも使わない。"""
    files = [README, FUNDING, *(p for p in (ROOT / "rudinex").rglob("*") if p.suffix in (".py", ".html"))]
    for path in files:
        hit = re.search(r"寄付|募金|donat", path.read_text("utf-8"), re.I)
        assert not hit, f"{path.relative_to(ROOT)} に「{hit[0]}」がある"
