# 英語対応（その4：README と文書）の計画

**Spec:** [design-i18n-4.md](design-i18n-4.md)。main に直接コミットする。

## Task 1：応援の欄を4か所で見る（RED → GREEN）

- `tests/test_support.py`：`README.ja.md` を足す。日本語の行（`[応援する（Stripe）](url)`、会社の行）は `README.ja.md` の「## 応援」に、英語の行（`[Support Rudinex (Stripe)](url)`、`index.html` の English の会社の文にそろえた行）は `README.md` の「## Support」に、そのままあること。RED を見る。
- `git mv README.md README.ja.md`。1行目の下に `[English](README.md) | 日本語`。言語の段落の「この README は、まだ日本語です」を直す。

## Task 2：英語の README

- `README.md` を、`README.ja.md` の訳として書く。1行目の下に `English | [日本語](README.ja.md)`。
- `tests/test_lang.py` に `test_readme_in_english`：`README.md` に `lang.JAPANESE` が当たる行がない（許すのは `[伏せたキー]` だけ。サンプルのスキルの説明は README に引かない）。RED を見てから書く。

## Task 3：業務日誌の見出し（RED → GREEN）

- `memory.HEADER_EN = "# Work journal (Rudinex Memory)"`。ファイルを初めて作るときに `t(HEADER, HEADER_EN)`。空の日誌かを調べるときは両方を外す。
- テスト：English で初めて書くと英語の見出し、日本語では今のまま、英語の見出しだけの日誌は空とみなす。

## Task 4：`.env.example` と `dev/README.md`

- `.env.example`：説明のコメントを英語の行と日本語の行の組にする。値は変えない。
- `dev/README.md`：英語だけにする。

## Task 5：英語のスクリーンショット

- English の画面で6枚を撮り、`docs/images/en/` に置く。`README.md` から指す。

## Task 6：仕上げ

- 全部のテスト、部屋の確認（179 個）。コミット。push はユーザーに確かめてから。
