# 英語対応（その3：AI に送る文）の計画

**Spec:** [design-i18n-3.md](design-i18n-3.md)。main に直接コミットする。

## Task 1：日本語の文が変わらないことを先に固める

- `tests/test_prompts_lang.py` に `ja_texts() -> str` を置く。言語を選ばずに（`RUDINEX_LANG` なし、OS は Linux に固定）、AI に送る文をすべて作って1つの文にする：台本（全部の部分を入れた形）、道具の説明書、柵の注意書き（仕込みと見えない文字の両方）、スキルを囲む文、MCP の説明と結果を囲む文、縮める指示、要約の頭、ChatGPT の道具のまとまりの説明。
- `test_ja_texts_unchanged`：`ja_texts()` の SHA-256 が、変える前の値と同じ。今の main で通る（このテストは守りの柵）。

## Task 2：English の文（RED → GREEN）

- `test_en_texts_have_no_japanese`：`RUDINEX_LANG=en` で同じ文を作ると、日本語がない（差し込んだ値を除く）。RED を見てから作る。
- 対象の定数を `(日本語, English)` の組にし、使う場所で `t(*X)` で選ぶ（`ANSWER_LINE` と同じ形）。
- `DECLARATIONS` は説明を組で持ち、`builtin_declarations()` が今の言語の文にして返す。`declarations()` と `server._tool_items()` はそれを使う。名前だけを使うところは `DECLARATIONS` のまま。
- 英語の柵の注意書きの頭は `【Guard note】`。`mcp_servers` の柵のふりを崩す印は `(("【柵", "［柵"), ("【Guard", "［Guard"))` にして、言語にかかわらず両方をかける。`test_guard_marks_both_languages`。
- `tests/test_lang.py` の `ALLOWED` から「3:」の項目を消す（組になったので、漏れのテストがそのまま見張る）。
- 画面の正規表現（`JS_ALLOWED` の 3 つ：要約の頭、柵の注意書きの頭、サーバーの説明の印）を、英語の文にも合うようにする。部屋の確認で、English のときに要約と MCP の紙が今と同じに動くこと。

## Task 3：本物の AI で測る（1つの例につき各モデル1回）

- `dev/out/live/` の台本を English で流す：`guard_once.py`、`rules_impl.py`、`folders_marker2.py`、`mcp_guard.py`、`memory_live.py`、`conversation_once.py`、`i18n_live.py`。仕込みの例は英語に訳す。
- モデルは gpt-6-luna と gemini-3.8-flash。
- 合格しなければ英語の言い回しを変えて測り直す（3回まで。だめならその文は English でも日本語を送る）。
- 測った数を設計書に書く。

## Task 4：仕上げ

- 全部のテスト、部屋の確認（179 個）。
- コミット。push はユーザーに確かめてから。
