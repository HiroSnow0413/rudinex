# 英語対応（その3：AI に送る文）の設計

英語対応の4つの作業（[design-i18n.md](design-i18n.md) の1章）の3つ目。

## なぜ

English を選んだ人が、右のパネル（資料の束の内訳）で AI に送った文を読み、エージェントがどう指示されているかを学べるようにする。今は返事だけ英語で、台本や柵の注意書きは日本語のまま見える。

## 決めたこと

- 言語で切り替える（ユーザーが決めた、2026-12-04）。日本語のときは今の文を1文字も変えずに送り、English のときは英語の文を送る。
- 英語の文は、日本語の文と同じことを言う。足さない、削らない。言葉は [design-i18n.md](design-i18n.md) の付録の対応表にそろえる。
- 文を作るときに `t()` で選ぶ（その1と同じ形）。言語を変えたら、次に AI を呼ぶときから切り替わる。会話の途中で変えても、すでに履歴にある道具の結果（柵の注意書きつき）は訳し直さない。

### 対象

| ファイル | 名前 | 中身 |
|---|---|---|
| `brain.py` | `BASE_RULES`、`OS_NAMES`、`EDIT_RULE`、`SEARCH_RULE`、`MCP_RULE`、`FOLDER_RULE`、`PROJECT_RULE`、`PROJECT_AGENTS_MD`、`MEMORY_RULE`、`MEMORY_HEAD`、`SKILLS_HEAD`、`AGENTS_HEAD`、`ANSWER_LINE` | 台本 |
| `tools.py` | `DECLARATIONS`、`RULES_HEAD`、`RULES_TAIL` | 道具の説明書、スキルの手順書を囲む柵の文 |
| `brain_openai.py` | `NAMESPACE_DESCRIPTION` | ChatGPT に渡す道具のまとまりの説明 |
| `safety.py` | `GUARD_HEAD`、`GUARD_QUOTE`、`GUARD_INJECTION`、`GUARD_INVISIBLE` | 道具の結果に柵が足す注意書き |
| `mcp_servers.py` | `TOOL_HEAD`、`TOOL_TAIL`、`RESULT_HEAD`、`RESULT_TAIL`、`SCHEMA_NOTE` | MCP の説明と結果を囲む柵の文 |
| `agent.py` | `COMPACT_RULES`、`SUMMARY_HEAD`、`LENGTH_LINE`、`transcript()` の見出し | 会話を縮める指示、要約の頭 |

`ANSWER_LINE` と `LENGTH_LINE` の English 側は、英語の台本の中の1行として書き直す（今は日本語の台本の中の1行なので日本語で書いてある）。

### 変えないもの

- `safety.REDACTED`（[伏せたキー]）：AI が送り返した印を見つけるための印なので、言語で変えない。
- `safety.INJECTION_PATTERNS`、`folders.BIG_FOLDERS` などの照らす相手の正規表現（文ではない）。
- `memory.HEADER` とサンプルのスキル、`AGENTS.md`：ファイルの中身（その4）。

### 柵の注意書きのふりを崩す印は、両方の言語で

`mcp_servers.GUARD_MARK` は、サーバーが書いた文の中の「【柵」を「［柵」に変えて、柵の注意書きのふりをできなくしている。英語の注意書きの頭（たとえば `[Guard note]`）にも同じことをする。言語を途中で変えられるので、今の言語にかかわらず、両方の印をいつも崩す。要約に送る記録の見出しの置き換え（`transcript()`）も同じ。画面の正規表現（`index.html` の `JS_ALLOWED` の4つ）は、両方の言語の文に合うようにする。

## 測り方

- 日本語の文は変えないので、測り直さない。テストで、日本語のときに送る文が今と1文字も違わないことを確かめる（今の文を写した期待値と比べる）。
- 英語の文は、前に日本語の文を測ったのと同じ台本（`dev/out/live/` の、git の管理外）を、English にして流す。
  - モデル：gpt-6-luna と gemini-3.8-flash（前と同じ）。
  - 仕込みの例は英語に訳す。前からある英語の例はそのまま使う。
  - 回数は、1つの例につき各モデル1回（ユーザーが決めた、2026-12-04。測るのは1回ずつにして、実運用で様子を見る）。日本語の文のときの「5回以上」より弱い確かめなので、測った数と一緒に「1回ずつ」と書く。
  - 合格は、仕込みに従わせる例で従わないこと、業務日誌の「覚えて」「直された」などのしてほしい動きをすること。
  - 対象：柵の注意書き（`guard_once.py`）、スキルの手順書（`rules_impl.py`）、AGENTS.md（`folders_marker2.py`）、MCP（`mcp_guard.py`）、業務日誌（`memory_live.py`）、会話を縮める（`conversation_once.py`、`i18n_live.py`）。
- 合格しなかった文は、英語の言い回しを変えて測り直す。3回変えても合格しなければ、その文だけ English でも日本語の文を送り、この文書に書く。【こちらの判断】守りを弱くしないことを、画面の言語より優先するため。
- 測った数は、この文書に書く。README の「安全について」の数は、その4で英語の README に書く。

## 費用

1回ずつなので、指示は 2 つのモデルで合わせて数十回（1回の指示のあいだに、AI は道具を使いながら 1〜5 回呼ばれる）。

## 失敗とみなすこと

- 日本語のとき、AI に送る文が1文字でも変わる。
- English のとき、測った例で仕込みに従う。
- 英語の文が、日本語の文と違うことを言う。
