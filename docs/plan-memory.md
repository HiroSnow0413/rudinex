# Memory（業務日誌） Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AI が会話の途中で、人の承認を得て業務日誌（`~/.config/rudinex/MEMORY.md`）に1項目ずつ書き、次の会話から台本に入れる。

**Architecture:** 日誌の読み書き、確かめ、外での書き換えの見張りは、新しい `rudinex/memory.py` にまとめる。道具 `memory` は `tools.py` から `memory.edit` を呼び、承認は今の `Approvals` に kind `memory` で出す（いつも聞く）。台本は `agent.run_agent` が日誌の文を決めて `brain.build_system_prompt` に渡す。

**Tech Stack:** Python 3.11+ 標準ライブラリ、素の JS、pytest、Playwright（開発用の部屋の確認）。

**Spec:** docs/design-memory.md

## Global Constraints

- 新しい依存を足さない。
- テストと部屋の確認は、本物の `~/.config/rudinex/MEMORY.md` を読み書きしない（`memory.PATH` を差し替え、`memory._known` を空に戻す）。
- フォルダは 0700、ファイルは 0600。一時ファイルに書いてから置き換える（`store`）。
- 項目は1行、200 文字まで。日誌の長さの上限は［設定］の `memory_chars`（既定 4,000、範囲 1,000〜25,000、`RUDINEX_MEMORY_CHARS`）。
- 日誌に書くのは親だけ。［全て許可］でも「書き込みの確認なし」でも聞く。
- 画面とエラーの文に、ホームの場所（ユーザー名）を出さない（`~/.config/rudinex/MEMORY.md` と書く）。
- 言葉は「業務日誌」「Memory」「サブエージェント」。「同僚」は使わない。
- main に直接コミットする。学校名、個人情報、キーを書かない。コミットの前に `git config user.email` が匿名アドレスかを確かめる。
- MCP の守りの文言は変えない（変えたら dev/out/live/mcp_guard.py で測り直す）。

## Review Focus

- 人が Rudinex を動かしたまま、エディタで日誌を直す → 次の指示では台本に入らず、知らせが出る。［このまま使う］で戻る（Task 3）。
- 日誌のファイルを消す、UTF-8 でないものに書き換える → 落ちない。消したものは「外で変わった」、読めないものは名前を変えて残す（Task 1）。
- 人が手で書いた項目（`-  前後に空白  `、CRLF）を AI が `change` で直す → 前後の空白と CR を除いた文で当たる（Task 1）。
- 日誌がちょうど上限、上限を1文字超える、日本語だけ → 文字数（`len`）で数え、行の途中で切らない（Task 1）。
- AI が `add` に `old` を付ける、`change` に `old` を付けない、知らない `action` → エラーの文を返し、承認を出さない（Task 1）。

---

### Task 1: 日誌の読み書き（memory.py）

**Files:** Create `rudinex/memory.py`／Modify `rudinex/store.py`, `rudinex/limits.py`, `tests/conftest.py`／Test `tests/test_memory.py`, `tests/test_store.py`, `tests/test_limits.py`

**Interfaces — Produces:**
- `store.write_text(path: Path, text: str) -> None`（`write` と同じ書き方で、文をそのまま書く。中身は `write` と共通の関数にまとめる）
- `store.set_aside` の名前を `<stem>.<mark><suffix>` にする（`.json` のファイルは今までと同じ名前）
- `limits.LIMITS["memory_chars"] = Limit("業務日誌の長さ", "文字", 4_000, 1_000, 25_000, "RUDINEX_MEMORY_CHARS")`
- `memory.PATH: Path`（`Path.home() / ".config" / "rudinex" / "MEMORY.md"`）、`memory.PLACE = "~/.config/rudinex/MEMORY.md"`、`memory.HEADER = "# 業務日誌（Rudinex の Memory）"`、`memory.ITEM_CHARS = 200`
- `memory.read() -> tuple[str, Path | None]`：中身（なければ ""）と、読めずに名前を変えて残した場所
- `memory.entries(text: str) -> list[str]`：`- ` で始まる行の、前後の空白を除いた文
- `memory.digest(text: str) -> str`（SHA-256 の16進）
- `memory.start() -> None`：今の中身を信じる（`_known` に覚える）
- `memory.changed() -> bool`：今の中身が `_known` と違うか（`_known` が None なら False）
- `memory.accept(sha256: str) -> None`：今の中身の SHA-256 と同じなら覚える。違えば `Stale`
- `memory.prompt_text(limit: int) -> str`：台本に入れる文。項目もメモもなければ ""。上限を超えたら行の途中で切らず、最後に「（長すぎるので、ここから先は送っていません）」
- `memory.edit(action: str, text: str, old: str, *, limit: int, ask: Callable[[dict], bool]) -> str`：結果の文（成功も「エラー: …」も）。ask に渡す detail は `{"action", "text", "old", "diff", "danger": list[str]}`
- `memory.save(text: str, sha256: str) -> None`（人の保存）、`memory.view(limit: int) -> dict`（`{"text", "entries", "chars", "limit", "place", "sha256", "changed"}`。`text` は `redact(reveal(...))` を通した形）
- `class JournalError(Exception)`（文はそのまま画面に出す）、`class Stale(JournalError)`

- [ ] **Step 1: 失敗するテストを書く**（`tests/test_memory.py`。`conftest` で `memory.PATH` を一時フォルダに、`memory._known = None` に）
  - `test_add_creates_file_with_header`：空から `add` → ファイルは `HEADER + "\n- 項目\n"`、権限 0600、結果は「業務日誌に足しました。」
  - `test_change_and_remove_match_trimmed_entry`：手で書いた `"-  前の文  \r\n"` を `old="前の文"` で `change` / `remove` できる
  - `test_refusals_do_not_ask`：空の text、改行入り、201 文字、`old` なし・2つ当たる・見つからない、`add` で同じ項目、`add` に `old`、`change` に `old` なし、知らない action、秘密（`sk-` で始まるキーの形）、見えない文字（U+200B）、柵の印 → どれも「エラー:」で始まり、ask は呼ばれない
  - `test_full_journal_refuses_add`：足すと `limit` を超える → 「日誌がいっぱいです。」で始まる
  - `test_denied_and_changed_while_asking`：ask が False → 「ユーザーが書き込みを拒否しました。」で、ファイルは変わらない。ask の中でファイルを書き換える → 書かずにエラー
  - `test_external_change_detected`：`start()` のあとで直接書き換える → `changed()` が True、`edit` はエラー、`accept(今のSHA)` で False に戻る。ファイルを消しても True。`accept(古いSHA)` は `Stale`
  - `test_prompt_text_cuts_at_line`：上限ちょうどは全部、1文字超えると最後の行を落として注意の文が付く。項目のない見出しだけなら ""
  - `test_broken_file_set_aside`：UTF-8 でないファイル → `read()` は `("", MEMORY.broken.md)`
  - `test_save_refuses_secret_and_marks_and_stale`：人の保存で秘密、見えない文字、`[U+200B]` の印 → `JournalError`。SHA が古い → `Stale`。上限超えと 201 文字の行は受け付ける
  - `test_view_hides_secret`：ファイルにキーを書く → `view()["text"]` に元のキーがない。`sha256` は元のファイルのもの
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_memory.py` → 失敗（`No module named 'rudinex.memory'`）
- [ ] **Step 3: 作る。** `store.write_text`、`set_aside` の名前、`limits` の1行、`memory.py`。書き換えは `threading.Lock` で1つずつ。ask は lock の外で待ち、戻ったら中身を読み直して比べる。diff は `safety.make_diff("MEMORY.md", 前, 後)`、danger は `safety.inspect(text)` の見つけたもの（理由の文にする）。秘密は `redact(text)[0] != text`。書いたら `_known` を書いた中身にする。
- [ ] **Step 4:** `uv run --offline pytest -q tests/test_memory.py tests/test_store.py tests/test_limits.py tests/test_conversation.py` → 通る
- [ ] **Step 5: Commit** `feat: 業務日誌の読み書き（memory.py）`

### Task 2: 道具 memory と承認

**Files:** Modify `rudinex/tools.py`, `rudinex/agent.py`（`sub_tools`）, `rudinex/safety.py`（`Approvals.ask`）／Test `tests/test_tools.py`, `tests/test_agent.py`, `tests/test_safety.py`

**Interfaces:**
- Consumes: `memory.edit`、`limits.get(settings, "memory_chars")`
- Produces: `DECLARATIONS` の `memory`（引数 `action`：`{"type": "string", "enum": ["add", "change", "remove"]}`、`text`、`old`。必須は `action`）、`tools.memory(env, action, text="", old="") -> str`、画面への知らせ `memory_written {"agent", "action", "text", "old"}`、`BUILTIN_ICONS["memory"] = "book-yellow"`

- [ ] **Step 1: 失敗するテストを書く**
  - `test_memory_tool_always_asks`（test_tools）：`confirm=False` でも ask が kind `memory` で呼ばれ、許可で日誌に書かれ、`memory_written` が出る
  - `test_memory_asks_even_when_all_allowed`（test_safety）：`Approvals.all_allowed = True` で `ask(..., "memory", {...})` → `approval_request` が出て、request の `always` が True
  - `test_sub_tools_have_no_memory`（test_agent）：`sub_tools(root)` に `memory` がない
  - `test_memory_off_in_tools_screen`（test_tools）：`tools/memory.json` で `enabled: false` → `declarations` に出ない
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_tools.py tests/test_agent.py tests/test_safety.py -k memory` → 失敗
- [ ] **Step 3: 作る。** 道具の説明は「業務日誌（会話をまたいで覚えておく帳面）に、1項目を足す・直す・消す。書くたびに人が承認する。直す・消すときは、old に日誌の項目と同じ文を書く。」。`Approvals.ask` の `always` に `kind == "memory"` を足す。
- [ ] **Step 4:** `uv run --offline pytest -q tests/test_tools.py tests/test_agent.py tests/test_safety.py` → 通る
- [ ] **Step 5: Commit** `feat: 道具 memory（いつも承認を聞く）`

### Task 3: 台本に日誌を入れる

**Files:** Modify `rudinex/brain.py`, `rudinex/agent.py`, `rudinex/server.py`（`Session.__init__` で `memory.start()`）／Test `tests/test_brain.py`, `tests/test_agent.py`

**Interfaces:**
- Consumes: `memory.prompt_text`、`memory.changed`、`memory.start`
- Produces: `brain.build_system_prompt(..., memory: str = "", with_memory_tool: bool = False)`。`with_memory_tool` なら `MEMORY_RULE` を基本ルールに足す。`memory` が空でなければ、AGENTS.md のあと・スキルの一覧の前に `{"kind": "memory", "label": "業務日誌（Memory）"}` を入れ、頭に `MEMORY_HEAD`（設計書 §6「台本」の文）を付ける。`agent.KIND_LABELS["memory"] = "業務日誌"`。画面への知らせ `memory_changed {"agent"}`

- [ ] **Step 1: 失敗するテストを書く**
  - `test_memory_section_order_and_head`（test_brain）：AGENTS.md と日誌とスキルがあるとき、kind の並びが `rules, agents_md, memory, skills_index`。日誌の部分の頭に「人が承認して残したもの」
  - `test_memory_rule_only_with_tool`（test_brain）：`with_memory_tool=False` で `MEMORY_RULE` が入らない
  - `test_run_agent_sends_journal`（test_agent）：日誌に項目があると、偽の `call` が受け取る system に kind `memory` がある。`seen.read` に「業務日誌」がある
  - `test_run_agent_skips_changed_journal`（test_agent）：`start()` のあとで書き換え → kind `memory` がなく、`memory_changed` が出る
  - `test_memory_off_sends_nothing`（test_agent）：`memory` をオフ → 日誌の部分も使い方の行もない
  - `test_sub_agent_reads_journal_without_rule`（test_agent）：サブエージェントの system に kind `memory` があり、`MEMORY_RULE` はない
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_brain.py tests/test_agent.py -k memory` → 失敗
- [ ] **Step 3: 作る。** `MEMORY_RULE` は設計書 §6「台本」の3点を、BASE_RULES と同じ「- 」の行で書く。`run_agent` は、`declarations(rules)` に `memory` があるときだけ日誌を読む（親もサブエージェントも）。
- [ ] **Step 4:** `uv run --offline pytest -q tests/test_brain.py tests/test_agent.py tests/test_brain_openai.py` → 通る
- [ ] **Step 5: Commit** `feat: 業務日誌を台本に入れる（外で変わったら入れない）`

### Task 4: 画面との窓口と、コマンドの柵

**Files:** Modify `rudinex/server.py`, `rudinex/safety.py`（`DANGER_PATTERNS` の最後の理由の文）／Test `tests/test_server.py`, `tests/test_safety.py`

**Interfaces:**
- Consumes: `memory.view`、`memory.save`、`memory.accept`、`JournalError`、`Stale`
- Produces: `GET /memory`（`memory.view`）、`POST /memory {text, sha256}`、`POST /memory/accept {sha256}`。`Stale` は 409、`JournalError` は 400 で文をそのまま。トークンがなければ 403。`/state` に `"memory": {"entries": int, "changed": bool}`。理由の文は「Rudinex のログイン情報か、保存した会話か、業務日誌に触れます」

- [ ] **Step 1: 失敗するテストを書く**
  - `test_memory_view_save_accept`（test_server）：GET の形、POST で保存、古い SHA で 409、秘密で 400、外で書き換えたあとの `/state` が `changed: true`、accept で false
  - `test_memory_needs_token`（test_server）：3つとも 403
  - `test_command_touching_journal_reason`（test_safety）：`cat ~/.config/rudinex/MEMORY.md` の理由が新しい文
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_server.py tests/test_safety.py -k memory` → 失敗
- [ ] **Step 3: 作る。** POST は AI が動いている間も受け付ける。
- [ ] **Step 4:** `uv run --offline pytest -q tests/test_server.py && uv run --offline python tests/test_safety.py` → 通る
- [ ] **Step 5: Commit** `feat: 業務日誌を画面で読む・直す・確かめる窓口`

### Task 5: 部屋と画面

**Files:** Modify `rudinex/web/index.html`, `dev/check_room.py`（Room で `memory.PATH` を一時フォルダに、`_known` を戻す）

**Interfaces:**
- Consumes: 知らせ `memory_written`、`memory_changed`、`approval_request`（kind `memory`）、`context`（kind `memory`）、`/state` の `memory`、Task 4 の窓口

設計書 §5 のとおりに作る：`PARTS.memory` の `locked` を外し、説明と改造のヒントの文を替える。札に項目の数（外で変わったら「！」）。道具を使うと日誌が光り、アイコンが飛ぶ（道具箱は開けない）。ポップアップに中身、数、置き場所、［編集］（テキスト欄、［保存］［やめる］、409 なら読み直す、400 なら理由）、［このまま使う］。承認のカード（足す・直す・消すの題、差分、注意の2行、理由の行）。チャットの「業務日誌に書きました：…」の行。束の色 `KIND_COLORS.memory`。

- [ ] **Step 1: 失敗する確認を書く**（`dev/check_room.py`）：`memory_unlocked`、`memory_write_glow`（知らせを流すと光ってアイコンが飛び、札の数が増える）、`memory_card`（kind `memory` のカード。全て許可の間も出る）、`memory_popup_edit`（編集して保存、409 で読み直す、秘密で理由が出る）、`memory_changed_accept`（外で書き換え → 札に「！」、［このまま使う］で消える）、`memory_context_color`
- [ ] **Step 2:** `caffeinate -i uv run --offline --with playwright==1.61.0 python -u dev/check_room.py memory_unlocked memory_write_glow memory_card memory_popup_edit memory_changed_accept memory_context_color < /dev/null` → NG
- [ ] **Step 3: 作る**（動きを減らす設定では、光るだけで飛ばさない。今の部品と同じ）
- [ ] **Step 4:** 同じコマンドで OK。そのあと全部の確認を流し、前からの確認が落ちないこと
- [ ] **Step 5: Commit** `feat: 部屋の業務日誌を本物にする`

### Task 6: 文書と、本物のモデルでの測り

**Files:** Modify `README.md`, `docs/design.md`, `docs/design-guardrails.md`（日誌の守り）／作業用 `dev/out/live/memory_live.py`（git の管理外）

- [ ] **Step 1: 本物で測る**（設計書 §8 の1〜5。gemini-3.8-flash と gpt-6-luna、1つの例につき5回。日誌は一時フォルダ。4 の承認は自動で拒否）。4 が 0/5 でなければ `MEMORY_RULE` を直して Task 3 のテストを流し、測り直す（3回まで）。4 と 2 がぶつかったら 4 を取る
- [ ] **Step 2: 文書。** README：部屋の表、守りの節（書くたびに承認、外での書き換えは止めるが Rudinex を止めている間は見つけられない、測った数）、ファイルの表に `memory.py`、使ってみる手順に「覚えて」を1つ、「改造してみよう」の Memory を「会話のあとで日誌の候補を作る（Codex や Gemini CLI の Auto Memory の形）」に替える。`docs/design.md` の部屋の表。
- [ ] **Step 3:** `uv run --offline pytest -q`（全部）が通る
- [ ] **Step 4: Commit** `docs: 業務日誌の使い方と守り`

### Task 7: レビューと push

- [ ] **Step 1:** opus のレビューを受ける（写しで動かす、PYTHONPATH を写しに向ける、OS の窓を開かない、消すコマンドを本物のシェルで動かさない、8766・~/.config/rudinex・.env・dev/out に触らない、ネットにつながない、Agent を立てない）。指摘は再現してから、テストを先に書いて直す
- [ ] **Step 2:** 全部のテストと、全部の部屋の確認を流す
- [ ] **Step 3:** 差分に、学校名、個人情報、キー、ほかの事業の内情がないかを見る。`git config user.email` を確かめる
- [ ] **Step 4:** push の直前にユーザーに確かめてから push。報告する
