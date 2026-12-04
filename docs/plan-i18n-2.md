# 英語対応（その2：コメントと docstring）の計画

**Spec:** [design-i18n-2.md](design-i18n-2.md)。main に直接コミットする。

## Task 1：漏れのテスト（RED）

- `tests/test_lang.py` に `comment_leaks(source) -> list[int]`（Python のコメントと docstring で日本語を含む行）と、`js_tokens(src, comments=None)`（渡したリストにコメントを集める。既定の動きは今のまま）を足す。
- `test_comment_rule_itself`：見本の文で、日本語のコメントと docstring の行だけが返ること。
- `test_comments_in_english`：範囲のファイルすべてで、コメント（Python、JS、CSS、`.gitignore`）に日本語がないこと。
- この時点では失敗する（今は日本語のコメントがある）。

## Task 2：訳す（9組、サブエージェントで並べて）

| 組 | ファイル |
|---|---|
| 1 | `rudinex/` の safety, limits, store, lang, `__init__`, `__main__` |
| 2 | `rudinex/` の server, adc, conversation, folders |
| 3 | `rudinex/` の tools, parts, memory |
| 4 | `rudinex/` の mcp_servers, mcp, mcp_sample |
| 5 | `rudinex/` の agent, brain, brain_openai, chatgpt |
| 6 | `rudinex/web/index.html`, `.gitignore` |
| 7 | `tests/` の test_server, test_tools, test_safety, test_agent, test_brain |
| 8 | `tests/` の残り（test_lang を除く） |
| 9 | `dev/check_room.py`, `dev/serve.py` |

`tests/test_lang.py` は Task 1 と一緒にこちらで訳す。

## Task 3：確かめてコミット

- 組ごとに、字句の比べ（`dev/out/i18n2/same_code.py`）で差がないこと。
- `uv run --offline pytest -q` がすべて通る（`test_comments_in_english` も）。
- `uv run --offline --with playwright==1.61.0 python dev/check_room.py` が 179 個すべて OK。
- コミットは組ごとに分ける。push はユーザーに確かめてから。
