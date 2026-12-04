# 英語対応（その2：コメントと docstring）の設計

英語対応の4つの作業（[design-i18n.md](design-i18n.md) の1章）の2つ目。2026-12-04 にユーザーが承認した。

## なぜ

英語圏の人が、コードを読んでエージェントの作りを学べるようにする。今はコメントと docstring が日本語だけ。

## 決めたこと

- 範囲：`rudinex/`、`tests/`、`dev/` の `.py` と `rudinex/web/index.html` のコメントと docstring、`.gitignore` のコメント。英語だけにする（日本語は残さない。ユーザーが決めた）。
- その4に回すもの：`.env.example` と `dev/README.md`（初めての人が読む案内）、サンプルのスキル、`AGENTS.md`、`docs/`。
- 変えないもの：コードと文字列。`t()` の日本語、測った文、テストの期待値もそのまま。
- 例外：`tests/test_lang.py` の `ALLOWED` の理由の文。コメントの代わりに書いた文なので英語にする（`JS_ALLOWED` はすでに英語）。
- 日本語の文字列をコメントで引用しない。英語で言い換える（たとえば「柵の注意書きの頭」は "the guard note's opening mark"）。
- 言葉は [design-i18n.md](design-i18n.md) の付録の対応表にそろえる。
- 書き方：短く、日本語のコメントと同じことを言う。足さない、削らない。docstring があるところだけ docstring にし、コメントを docstring に変えない。

## 確かめ方

- Python：コメントと docstring を除いた字句の並びが、前と同じであることをファイルごとに機械で比べる。
- `index.html`：JS は `tests/test_lang.py` の `js_tokens()`（コメントを捨てる）の並びを、CSS はコメントを除いた文を前と比べる。
- 漏れのテスト：`tests/test_lang.py` に、コメントと docstring に日本語があれば失敗するテストを足す。
- 全部のテストと、部屋の確認（179 個）。

## 失敗とみなすこと

- コードや文字列が1文字でも変わる。
- 英語のコメントが、元の日本語と違うことを言う。
