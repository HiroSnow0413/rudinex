# 言葉の見直し 計画

設計：[design-words.md](design-words.md)。TDD（テストの期待を先に新しい言葉にして、落ちるのを見てから直す）。

## 置き換えの対応

| 今 | 直したあと | 範囲 |
|---|---|---|
| 道具の説明書 | ツールの定義（英語は tool definitions） | 全部 |
| 外の道具 | MCP のツール（英語は MCP tool） | 全部 |
| 道具（道具箱は除く） | ツール | 全部 |
| 業務日誌、日誌、帳面 | メモリ（英語は memory） | 全部。MEMORY.md の古い見出しも読む |
| 台本 | システムプロンプト | 全部 |
| 資料の束、紙の束 | コンテキスト（絵の動きを言うところは「束」を残す） | 画面、README |
| 段取り、マニュアル、ひな形 | エージェントループ、スキル、テンプレート | 画面、README |
| AGENTS.md を指す「手順書」 | ルールのファイル | 画面、README（AI に送る文は測った文なので残す） |
| 柵（初めて出るところ） | ガードレール（柵） | 画面、README |
| 小さなもの | design-words.md の表の最後の行 | 画面、README |

残すもの：AI に送る文の「柵」「外のサーバー」「資料」「手順書」、部屋の絵の名前（道具箱、本棚など）。

## タスク

1. **AI に送る文。** `brain.py`、`agent.py`、`tools.py`、`memory.py`、`mcp_servers.py`、`safety.py`、`workspace/AGENTS.md`。日本語と英語の両方。`memory.py` は古い見出し「# 業務日誌（Rudinex の Memory）」の MEMORY.md も読めるようにする（テストを先に書く）。
2. **測り直し。** `dev/out/live/` の台本で、メモリ（memory_live）、MCP の注意書き（mcp_guard）、ふだんのツールの使い方を本物の AI で測る。前と同じ合格の数なら `tests/test_prompts_lang.py` の JA_SHA256 を新しい値にする。結果は design-words.md に書く。
3. **画面。** `rudinex/web/index.html` と `dev/check_room.py` の期待。
4. **README と文書。** README.ja.md と README.md、`docs/design-i18n.md` の対応表。
