# 英語対応（その1：画面と案内） Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ［設定］の言語を English にすると、Rudinex が作る文（画面、エラー、案内、道具の結果）が英語になり、AI も英語で答える。初めての起動ではブラウザの言語に合わせる。

**Architecture:** Python は新しい `rudinex/lang.py` の `t(ja, en)` を、文を作るその場で呼ぶ（`os.environ["RUDINEX_LANG"]` を見る）。画面は `T(ja, en)` と、HTML に直接書いた文の `data-en*` 属性で切り替える。漏れは、日本語の文字列が `t()`/`T()` の外にないかを調べるテスト（許す一覧つき）で止める。

**Tech Stack:** Python 3.11+ 標準ライブラリ（`ast`、`html.parser`、`re`）、素の JS、pytest、Playwright（開発用の部屋の確認）。

**Spec:** docs/design-i18n.md

## Global Constraints

- 新しい依存を足さない。
- 日本語が既定。言語を指定しなければ、今の文のまま（1文字も変えない）。今あるテストは変えずに通る（文言を見ているテストを英語に直さない）。
- 英語の文は日本語の文と同じことを言う。手順の案内は、英語の画面のボタンの名前を使う（対応表は設計書の付録）。
- 仕込み対策として本物の AI で測った文は変えない（設計書 2章の一覧。台本の言語の1行と、`COMPACT_RULES` の言語の1行だけは例外）。
- 公開リポジトリ。英語にも学校名、個人情報、キーを書かない。「寄付」「donate」「同僚」「colleague」を使わない（応援は support、サブエージェントは sub-agent）。
- 作業用のファイルは `dev/out/` に置く。main に直接コミットする。push はユーザーに確かめてから。
- コミット文の最後は `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。

## Review Focus

- AI が動いている途中で言語を変える → 断らない（今も 409 にしていない）。次に作られる文から英語になり、落ちない（Task 2）。
- `.env` の `RUDINEX_LANG` が `fr`、`EN`、空 → `t()` は日本語、`/state` は「まだ選ばれていない」（`null`）を返し、画面がブラウザの言語で選び直して保存する（Task 2、Task 6）。
- 言語を変えたあと、1度だけ作っている部品（上限の入力欄の名前、モデルの選択肢の「ローカル LLM」の欄、部品の説明）が古い言語のまま残る → `/state` を読み直して描き直す（Task 6、Task 7）。
- ブラウザの言語が `ja`、`ja-JP`、`en-US`、`zh-CN`、空 → `ja` で始まるときだけ日本語、ほかは英語（Task 6）。
- 業務日誌の道具は、結果が「エラー: 」で始まるかで書いたかどうかを見分けている（`memory.py` の `_after` のあと）。英語の「Error: 」でも、書かずに断る（Task 4）。

---

### Task 1: `t()` と、漏れを見つけるテスト（Python）と、言葉の対応表

**Files:** Create `rudinex/lang.py`, `tests/test_lang.py`／Modify `tests/conftest.py`, `rudinex/server.py`（`LANGS` を lang.py から読む）, `docs/design-i18n.md`（付録）

**Interfaces — Produces:**
- `lang.LANGS = ("ja", "en")`
- `lang.current() -> str | None`：`RUDINEX_LANG` が `LANGS` のどれかならそれ、ほかは None（まだ選ばれていない）
- `lang.t(ja: str, en: str) -> str`：`current() == "en"` なら en、ほかは ja
- `lang.both(ja: str, en: str) -> str`：`current()` が None なら `f"{ja} / {en}"`、あれば `t(ja, en)`（ターミナル用）
- `lang.JAPANESE = re.compile(r"[぀-ヿ㐀-鿿！-～　-〿]")`（テストと部屋の確認が「日本語が残っていないか」を見るのに使う）
- 漏れを見つけるテストの決まり（後の Task が使う）：`rudinex/*.py` の文字列の定数と f-string のうち、`JAPANESE` に当たるものは、次のどれかでないと失敗。
  1. `t(...)` か `both(...)` の呼び出しの1つ目の引数
  2. 2つ組のタプル `("日本語", "English")` の1つ目（2つ目が日本語を含まない文字列か f-string）。モジュールの読み込みのときに作る表（`DANGER_PATTERNS` の理由など）はこの形にして、使う場所で `t(*pair)` を呼ぶ
  3. docstring
  4. 許す一覧 `ALLOWED: dict[tuple[str, str], str]`（`(ファイル名, モジュールの直下の名前)` → 理由）の中
  5. `TODO: set[str]`（まだ英語にしていないファイル名）の中。Task 2〜5 で1つずつ消し、Task 5 で空にする

**ALLOWED の最初の中身**（設計書 2章。理由は「3 で測り直す」か「4 で扱う」）：`brain.py` の `BASE_RULES`, `EDIT_RULE`, `SEARCH_RULE`, `MCP_RULE`, `FOLDER_RULE`, `PROJECT_RULE`, `PROJECT_AGENTS_MD`, `MEMORY_RULE`, `MEMORY_HEAD`, `OS_NAMES`／`agent.py` の `COMPACT_RULES`, `SUMMARY_HEAD`／`tools.py` の `RULES_HEAD`, `RULES_TAIL`, `DECLARATIONS`／`mcp_servers.py` の `TOOL_HEAD`, `TOOL_TAIL`, `RESULT_HEAD`, `RESULT_TAIL`／`memory.py` の `HEADER`／`safety.py` の `INJECTION_PATTERNS`／`mcp_sample.py` は全部（サンプルのサーバー。4 で扱う。名前は `"*"`）。
測った文が関数の中に書いてあるとき（`safety.inspect()` の【柵からの注意】の文など）は、文をモジュールの定数に出してから ALLOWED に入れる。照らす相手が日本語の正規表現（OS の日本語のフォルダ名など）も、定数の名前で ALLOWED に入れ、理由に書く。迷ったら残して、設計書 2章の一覧に書き足す。

- [ ] **Step 1: 失敗するテストを書く**（`tests/test_lang.py`）
  - `test_t_follows_env`：なし → ja、`en` → en、`ja` → ja、`EN`・`fr`・空 → ja。`current()` は `en`/`ja` 以外で None
  - `test_both_shows_both_until_chosen`：なし → `"起動しました / Started"`、`en` → `"Started"`
  - `test_no_japanese_outside_t`：上の決まりで `rudinex/*.py` を `ast` で調べる。失敗の文には `ファイル:行: 文の頭 40 文字` を並べる
  - `test_rule_itself`：決まりが効くかを、小さな文字列のソースで確かめる（`t("あ", "a")` と `("あ", "a")` と docstring は通る、`x = "あ"` と `f"{n} あ"` は落ちる）
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_lang.py` → 失敗（`No module named 'rudinex.lang'`）
- [ ] **Step 3: 作る。** `lang.py`、`conftest.py` の共通の準備で `monkeypatch.delenv("RUDINEX_LANG", raising=False)`（`setenv` してから `delenv` する、`RUDINEX_OPENAI_AUTH` と同じ形）。`server.LANGS` は `lang.LANGS` を使う。`TODO` には、今日本語の文字列があるファイルを全部入れる（`adc, agent, brain, brain_openai, chatgpt, folders, limits, mcp, mcp_servers, memory, parts, safety, server, tools`）。
- [ ] **Step 4: 対応表。** 設計書の末尾に「付録：画面の言葉の対応表」を足す。最初の行：部屋 room、柵 guard、業務日誌 work journal、資料の束 context、台本 system prompt、道具 tool、道具箱 toolbox、スキル skill、サブエージェント sub-agent、承認 approval、作業フォルダ work folder、手元のプロジェクト local project、上限 limits、つなぎ方 connection、応援 support、外の道具（MCP） external tools (MCP)、［全て許可］ [Allow all]。ほかの部品の名前は Task 6・7 で画面を英語にしながら足す。
- [ ] **Step 5:** `uv run --offline pytest -q` → 全部通る
- [ ] **Step 6: Commit** `feat: 言語の切り替えの t() と、漏れを見つけるテスト`

### Task 2: サーバーの文、初めての言語、ターミナル

**Files:** Modify `rudinex/server.py`, `rudinex/limits.py`, `.env.example`, `tests/test_lang.py`（TODO から `server`, `limits` を消す）／Test `tests/test_server.py`, `tests/test_limits.py`

**Interfaces:**
- Consumes: `lang.t`, `lang.both`, `lang.current`
- Produces: `/state` の `settings.lang` は `lang.current()`（選ばれていなければ `null`）。`limits.table()` の名前と単位は呼ばれたときの言語（`Limit` の名前と単位は `(ja, en)` の組）。`CALLBACK_PAGE` は `{lang}` と `{message}` を入れる形

- [ ] **Step 1: 失敗するテストを書く**（英語かどうかは `lang.JAPANESE.search(text) is None and text`）
  - `test_state_lang_is_null_until_chosen`：`RUDINEX_LANG` なし → `None`。`fr` → `None`。POST `{"lang": "en"}` → `"en"`
  - `test_server_errors_follow_lang`：`en` で、POST `{"lang": "fr"}` の 400、`{"project": "your-project-id"}` の 400、トークンの違いの 403（`FORBIDDEN_TEXT`）の本文が英語
  - `test_lang_change_applies_to_next_message`：`ja` で 400 が日本語 → POST `{"lang": "en"}` → 同じ 400 が英語（起動し直さない）
  - `test_lang_change_while_running`：`session.running = True` で POST `{"lang": "en"}` → 200
  - `test_limits_table_follows_lang`（test_limits）：`en` で `table()` の名前と単位に日本語がない。`ja` では今と同じ
  - `test_callback_page_follows_lang`：今の callback のテストと同じ流れで、`en` なら `<html lang="en">` と英語の文
  - `test_startup_text`：`RudinexServer.serve_forever` を `KeyboardInterrupt` を出すものに差し替え、`start_with` と同じ準備で `main(["--no-browser", "--port", "0"])` を動かし、`capsys` で見る。`RUDINEX_LANG` なし → 「起動しました」と英語の両方、`en` → 日本語がない、`ja` → 英語がない（今の文のまま）
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_server.py tests/test_limits.py -k "lang or limits_table or callback_page or startup_text"` → 失敗
- [ ] **Step 3: 作る。** `server.py` と `limits.py` の文を全部 `t()` に（`argparse` の help、`SystemExit` の文、`emit("error")` の文、`"言語を変えました"` などは画面の文なので Task 6）。起動の4行と「終了します」は `both()`。`.env.example` は `RUDINEX_LANG=`（空）にして、説明を「空なら、初めて画面を開いたときにブラウザの言語に合わせて書き込みます。ja か en」に替える。`LANGS` の「今は金額の通貨だけ」のコメントも直す。
- [ ] **Step 4:** `uv run --offline pytest -q` → 全部通る（`test_no_japanese_outside_t` も）
- [ ] **Step 5: Commit** `feat: サーバーの文と起動の文を英語にも`

### Task 3: AI を呼べなかったときの案内と、台本の言語の1行

**Files:** Modify `rudinex/brain.py`, `rudinex/brain_openai.py`, `rudinex/chatgpt.py`, `rudinex/adc.py`, `tests/test_lang.py`（TODO から4つを消す）／Test `tests/test_brain.py`, `tests/test_brain_openai.py`, `tests/test_chatgpt.py`, `tests/test_adc.py`

**Interfaces:**
- Consumes: `lang.t`
- Produces: `chatgpt` の文の定数（`NOT_LOGGED_IN` など）は `(ja, en)` の組か関数にする（`server.py` と `brain_openai.py` が使っているので、使う場所もそろえる）。`BASE_RULES` の「- 日本語で、短く分かりやすく答えてください。」の行は `{answer}` に替え、`build_system_prompt` が `t("日本語で、短く分かりやすく答えてください。", "英語で（in English）、短く分かりやすく答えてください。")` を入れる

- [ ] **Step 1: 失敗するテストを書く**
  - `test_explain_in_english`（test_brain、parametrize）：`en` で、今の `_explain` のテストの例（403、API キーがない、DLL、見本のプロジェクト ID、429、つながらない）が英語。403 は `Settings` と `Agent Platform API` と `aiplatform.googleapis.com`、DLL は `_cffi_backend` を含む
  - `test_system_prompt_answer_line_follows_lang`（test_brain）：`en` の台本は「英語で（in English）、短く分かりやすく答えてください。」を含み、「日本語で、短く」を含まない。その1行を戻すと `ja` の台本と同じ
  - `test_openai_errors_in_english`（test_brain_openai）：`en` で `CUT` とプランのエラーが英語
  - `test_chatgpt_messages_in_english`（test_chatgpt）：`en` でログインしていないときの文と、ログインの結果の文が英語
  - `test_adc_messages_in_english`（test_adc）：`en` で、サービスアカウントの案内と、更新の失敗の `_explain` が英語。秘密（`SECRET`）を出さないのは今と同じ
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_brain.py tests/test_brain_openai.py tests/test_chatgpt.py tests/test_adc.py -k english` → 失敗
- [ ] **Step 3: 作る。** `build_system_prompt` の中で、資料の束の名前（`label`）も `t()`。台本の中身は ALLOWED のまま
- [ ] **Step 4:** `uv run --offline pytest -q` → 全部通る
- [ ] **Step 5: Commit** `feat: AI を呼べなかったときの案内を英語にも。English なら英語で答える`

### Task 4: 道具の結果（tools、memory、parts、agent）

**Files:** Modify `rudinex/tools.py`, `rudinex/memory.py`, `rudinex/parts.py`, `rudinex/agent.py`, `tests/test_lang.py`（TODO から4つを消す）／Test `tests/test_tools.py`, `tests/test_memory.py`, `tests/test_parts.py`, `tests/test_agent.py`

**Interfaces:**
- Consumes: `lang.t`
- Produces: 道具の結果のエラーは `t("エラー: …", "Error: …")`。`agent.KIND_LABELS` は関数 `kind_label(kind: str) -> str` にする（`server.py` と画面への知らせで使う場所もそろえる）。`COMPACT_RULES` の「- 日本語で、2,000 字くらいまでにしてください。」の行は `{length}` に替え、`t("日本語で、2,000 字くらいまでにしてください。", "英語で（in English）、2,000 字くらいまでにしてください。")` を入れる。要約の決まりの名前「要約の決まり」も `t()`

- [ ] **Step 1: 失敗するテストを書く**
  - `test_tool_errors_in_english`（test_tools）：`en` で、ないファイルの `read_file`、作業フォルダの外の `write_file`、`NOT_UTF8_ERROR` の場面、`CHANGED_WHILE_ASKING` の場面の結果が `Error: ` で始まり、日本語がない（ファイル名などの値は除く）
  - `test_memory_english_refusal_does_not_write`（test_memory）：`en` で、断られる `edit`（空の text、201 文字、見つからない old）が `Error: ` で始まり、ファイルは変わらず、ask は呼ばれない。成功の文（`DONE`）も英語
  - `test_parts_errors_in_english`（test_parts）：`en` で、名前の形の違い（`RULE`）と `LINKED` の文が英語
  - `test_agent_texts_in_english`（test_agent）：`en` で、サブエージェントが報告なしで終わったときの文、`kind_label("summary")` が英語。`COMPACT_RULES` の言語の行が英語になり、ほかの行は `ja` と同じ
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_tools.py tests/test_memory.py tests/test_parts.py tests/test_agent.py -k english` → 失敗
- [ ] **Step 3: 作る。** モジュールの読み込みのときに作っている文（`tools.NOT_UTF8_ERROR`、`memory.DONE`/`FULL`/`TOO_LONG`/`CHANGED`、`parts.NOT_READ` など）は、関数か `(ja, en)` の組に。`memory.py` の `after.startswith("エラー: ")` は、言語に左右されない見分け方にする（例：`_after` が断るときは例外か None で知らせる）。`run_command` の「--- 止めるまでの出力 ---」なども `t()`
- [ ] **Step 4:** `uv run --offline pytest -q` → 全部通る
- [ ] **Step 5: Commit** `feat: 道具の結果を英語にも`

### Task 5: 柵の理由、手元のプロジェクト、外の道具（safety、folders、mcp、mcp_servers）

**Files:** Modify `rudinex/safety.py`, `rudinex/folders.py`, `rudinex/mcp.py`, `rudinex/mcp_servers.py`, `tests/test_lang.py`（`TODO` を消す）／Test `tests/test_safety.py`, `tests/test_folders.py`, `tests/test_mcp.py`, `tests/test_mcp_servers.py`

**Interfaces:**
- Consumes: `lang.t`
- Produces: 危ないコマンドの理由（`*_REASON`、`DANGER_PATTERNS` の理由）は `(ja, en)` の組で、`inspect()`/`refuse_args()` が返すときに `t()`。仕込みの種類の名前（柵の見張りの表に出るもの）も同じ。`inspect()` が文に足す【柵からの注意】の文は定数に出して ALLOWED。OS の窓のタイトルは `t("Rudinex：手元のプロジェクトを選ぶ", "Rudinex: Choose a local project")` を、`_PICK`/`_PICK_MAC` に入れる（ソースに埋め込むときは `json.dumps` などで引用符を崩さない）

- [ ] **Step 1: 失敗するテストを書く**
  - `test_danger_reasons_in_english`（test_safety）：`en` で、`rm -rf ~`、`cat .env`、作業フォルダの外への書き込みの理由が英語。`ja` は今と同じ
  - `test_guard_note_stays_japanese`（test_safety）：`en` でも、`inspect()` が足す【柵からの注意】の文は今と同じ（3 で測り直すまで）
  - `test_folder_errors_and_picker_title_in_english`（test_folders）：`en` で、大きすぎるフォルダとホームのフォルダの断りの文が英語。`pick()` に渡すコマンドの中のタイトルが英語
  - `test_setup_errors_in_english`（test_mcp_servers）：`en` で、名前の形（`NAME_RULE`）、`command` がない、URL の形の `SetupError` が英語
  - `test_mcp_client_errors_in_english`（test_mcp）：`en` で、つながらない・待ちきれないときの文が英語
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_safety.py tests/test_folders.py tests/test_mcp.py tests/test_mcp_servers.py -k english` → 失敗
- [ ] **Step 3: 作る。** `TODO` が空になったら、`TODO` の仕組みごとテストから消す
- [ ] **Step 4:** `uv run --offline pytest -q` → 全部通る（漏れを見つけるテストが、Python の全部を見ている）
- [ ] **Step 5: Commit** `feat: 柵の理由と外の道具の文を英語にも`

### Task 6: 画面の仕組みと、HTML に直接書いた文

**Files:** Modify `rudinex/web/index.html`, `dev/check_room.py`, `tests/test_lang.py`

**Interfaces:**
- Consumes: `/state` の `settings.lang`（`null` あり）、POST `/settings {lang}`
- Produces（画面の JS）：
  - `T(ja, en)`：`S.lang === "en"` なら en
  - HTML の文は日本語を本文に残し、英語を属性に持つ：本文は `data-en`（文だけ）か `data-en-html`（`<a>` や `<kbd>` を含むとき。書くのは自分の HTML だけ）、属性は `data-en-title`、`data-en-placeholder`、`data-en-aria-label`、`data-en-label`、`data-en-alt`
  - `applyLang()`：`<html lang>` を `ja`/`en` にし、上の属性を持つ要素を入れ替える。最初に呼ばれたときに日本語を `data-ja*` に写しておき、日本語に戻すときに使う
  - `firstLang() -> "ja" | "en"`：`(navigator.language || "").toLowerCase().startsWith("ja") ? "ja" : "en"`
  - `/state` の `settings.lang` が `null` なら、`firstLang()` を POST `/settings` で保存してから描く
  - 言語を変えたら（`saveSetting` の `lang`）：`S.lang` を変え、`applyLang()`、`await loadState()`（上限の入力欄の名前とモデルの選択肢も描き直す。チャットは描き直さない）
  - 人や AI の書いた文、ファイルの中身、サーバーが持ち続ける文（`servers[].error` など）、3 に回した文を出す入れ物には `data-free-text` を付ける（部屋の確認が「日本語がない」を調べるときに外す）
  - CSS の `content:` の日本語（`.part.locked::after` の「未実装」など）も切り替える（`:lang(en)` の規則か `attr()`）
- 漏れを見つけるテスト（HTML）：`index.html` の `<script>` より前（`<style>` も含む）で、日本語の本文は、自分か祖先に `data-en` か `data-en-html` がある要素の中だけ。日本語の `title`/`placeholder`/`aria-label`/`label`/`alt` には、同じ要素に `data-en-<属性>` がある。`html.parser` で調べる。コメントは除く

- [ ] **Step 1: 失敗するテストと確認を書く**
  - `test_html_static_text_has_english`（test_lang）：上の決まり
  - `dev/check_room.py`：`Room.__init__` は、`RUDINEX_` の環境変数を消したあとで `os.environ["RUDINEX_LANG"] = "ja"` を入れ、`new_context(locale="ja-JP", ...)` にする（今の確認は日本語のまま動く）
  - `lang_first_launch_en`：`RUDINEX_LANG` を消し、`r.context.browser.new_context(locale="en-US")` で開く → `.env` に `RUDINEX_LANG=en`、`<html lang="en">`、［設定］のボタンに日本語がない、`#lang` が `en`
  - `lang_first_launch_ja`：同じく `ja-JP` → `ja`。`lang_first_launch_other`：`zh-CN` → `en`
  - `lang_static_switch`：日本語の `document.body.innerText`（`data-free-text` を除く）を覚える → ［設定］で English → HTML に直接書いた文（`data-en*` を持つ要素）と CSS の `content:` に日本語がない、上限の入力欄の名前とモデルの選択肢も英語 → 日本語に戻す → 覚えた文と同じ
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_lang.py` と `uv run --offline --with playwright==1.61.0 python dev/check_room.py lang_first_launch_en lang_first_launch_ja lang_first_launch_other lang_static_switch` → 失敗・NG
- [ ] **Step 3: 作る。** ［設定］の「今は、金額の通貨だけが変わります。」の文は、言語が全部に効く案内に替える（例：「画面と案内の言語です。English では金額はドルで出ます。」）。対応表に、使った部品の名前を足す
- [ ] **Step 4:** 同じコマンドで通る・OK。全部の部屋の確認を流し、前からの確認が落ちない（揺れで落ちた確認は単独で3回流して見分ける）
- [ ] **Step 5: Commit** `feat: 画面の言語の仕組みと、初めての起動の言語`

### Task 7: 画面の JS の文

**Files:** Modify `rudinex/web/index.html`, `dev/check_room.py`, `tests/test_lang.py`

**Interfaces:**
- Consumes: Task 6 の `T()`、`applyLang()`、`data-free-text`
- Produces: 漏れを見つけるテスト（JS）：`<script>` の中で、`//` と `/* */` のコメントを除いた文字列（`"…"`、`'…'`、`` `…` ``）のうち日本語を含むものは、直前（空白を除く）が `T(` のもの（1つ目の引数）だけ。2つ目の引数（英語）は日本語を含まない。部品の説明のように読み込みのときに作る表は、`get desc() { return T(…) }` のように、読むときに `T()` を呼ぶ形にする。許す一覧 `JS_ALLOWED`：サーバーの文と照らす正規表現（「【柵からの注意】外のサーバー」、`SUMMARY_HEAD`、業務日誌の見出し）を、その行の中身で書く

- [ ] **Step 1: 失敗するテストと確認を書く**
  - `test_js_strings_use_T`（test_lang）：上の決まり
  - `lang_en_no_japanese`（check_room）：English にして、次の画面を順に出し、見えている文と `title`/`placeholder`/`aria-label` に日本語がない（`data-free-text` の中を除く）。部屋、チャット（`emit` で AI の返事、道具の行、エラー、使用量）、承認のカード（`approval_request` の write と command と memory）、［設定］の3つのタブ、右のパネル（部品を1つずつ `select`）、部品の編集画面、MCP のパネル、業務日誌のパネル、柵の見張りの表、資料の束の内訳
  - `lang_en_back_to_ja`：上と同じ画面を日本語で出した文を覚え、English にしてから日本語に戻す → 同じ（チャットにすでに出た文は除く）
- [ ] **Step 2:** `uv run --offline pytest -q tests/test_lang.py -k js` と `... check_room.py lang_en_no_japanese lang_en_back_to_ja` → 失敗・NG
- [ ] **Step 3: 作る。** `saveSetting` などの「言語を変えました。」も `T()`。サーバーの文を画面でそのまま出しているところは、そのまま（サーバーが言語に合わせて返す）
- [ ] **Step 4:** 同じコマンドで通る・OK。`uv run --offline pytest -q` と、全部の部屋の確認
- [ ] **Step 5: Commit** `feat: 画面の文を英語にも`

### Task 8: 本物の AI で確かめる、文書

**Files:** Modify `README.md`（［設定］の言語の説明だけ）, `docs/design-i18n.md`（付録の仕上げ）／作業用 `dev/out/live/i18n_live.py`（git の管理外）

- [ ] **Step 1: 本物で確かめる。** `RUDINEX_LANG=en` で、gemini-3.8-flash と gpt-6-luna に1回ずつ：(1) 日本語の指示に英語で答える、(2) `compact` で縮めた要約が英語で、見出しの5つがそろう。`ja` に戻して (1)(2) が日本語のまま。結果（モデル、回数、要約の字数）を報告に書く
- [ ] **Step 2: 文書。** README の言語の説明を「画面と案内と AI の返事の言語。English では金額はドル。仕込み対策の文と、サンプルのスキル、コメント、README はまだ日本語（英語対応の 2〜4 で扱う）」に。README のそのほかの英語化は 4 で行う
- [ ] **Step 3:** `uv run --offline pytest -q`（全部）と、全部の部屋の確認
- [ ] **Step 4: Commit** `docs: 英語対応（その1）の説明`

### Task 9: レビューと push

- [ ] **Step 1:** 最も強いモデルのレビューを1回受ける（写しで動かす、PYTHONPATH を写しに向ける、OS の窓を開かない、8765・8766・`~/.config/rudinex`・`.env`・`dev/out` に触らない、ネットにつながない）。見てほしい点：英語の文が日本語の文と同じことを言っているか、手順の案内が英語の画面のボタンの名前と合っているか、ALLOWED に入れすぎていないか、Review Focus の5つ。指摘は再現してから、テストを先に書いて直す
- [ ] **Step 2:** 全部のテストと、全部の部屋の確認
- [ ] **Step 3:** 差分に、学校名、個人情報、キー、書かない言葉（寄付、donate、同僚、colleague）がないかを見る。`git config user.email` を確かめる
- [ ] **Step 4:** push の直前にユーザーに確かめてから push。報告する（アリスにも）
