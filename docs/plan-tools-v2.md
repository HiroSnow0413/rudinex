# 道具を強くする Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 一部だけを書き換える edit_file と、中身を探す search_files を足し、read_file に行の範囲、list_files と read_file に上限を付ける。部屋では新しいアイコンが飛び、書いたファイルのメモで差分が見える。

**Architecture:** 道具の本体はすべて `rudinex/tools.py`。一覧と検索は、飛ばす決まり（`.` で始まるもの、node_modules、__pycache__、リンク）を共通の `_walk` にまとめる。上限の書き置きは道具の中で 10,000 文字の内側に入れる。`agent.py` は `tool_end` で結果をまるごと送る。`brain.py` は渡した道具に合わせて台本の行を足す。画面は `index.html` のメモと差分のアコーディオンを広げる。

**Tech Stack:** Python 標準ライブラリ（`os.walk`、`re`、`fnmatch`）、素の JS、pytest、Playwright（`uv run --with`）。

**Spec:** `docs/design-tools-v2.md`

## Global Constraints

- 依存ライブラリを増やさない。外のコマンド（ripgrep、grep）を呼ばない。
- 上限の値は `rudinex/tools.py` の頭に1か所：`MAX_RESULT_CHARS = 10_000`、`MAX_LIST_FILES = 200`、`MAX_SEARCH_MATCHES = 100`、`MAX_LINE_CHARS = 200`、`MAX_SEARCH_FILE_BYTES = 1_000_000`。
- 書き置き（どこまで読んだか、何件で止めたか）は `MAX_RESULT_CHARS` の内側に入れる。run_tool の一律の切り詰めに頼らない。
- 文字でないファイル：先頭の 8KB（8192 バイト）に NUL があるもの。
- 飛ばすもの（list_files と search_files）：名前が `.` で始まるフォルダとファイル、`node_modules`、`__pycache__`、リンク（ファイルもフォルダも）。`path` で直接指したフォルダ（例 `.github`）の中は出す。
- アイコン：list_files → `folder`（新しく描く）、search_files → `magnifier`、edit_file → `scissors`。
- edit_file の承認：kind `write_file`、detail `{"path", "diff", "new_file": False, "tool": "edit_file"}`。「書き込みを毎回確認」と全て許可は write_file と同じ。
- edit_file と search_files のオン・オフはほかの道具と別。どちらも最初はオン。
- 文字は `h()` と `append` で入れる。画面の文言は日本語。公開リポジトリなので、個人の情報や API キーを書かない。
- テスト：`uv run pytest`（今は 274 件）。画面の確認：`uv run --with playwright==1.61.0 python dev/check_room.py`（今は 50 個。出力はファイルに書いて OK/NG を数える）。

## Review Focus

1. edit_file の `old_text` が、CRLF のファイルで AI の LF のまま渡る：当たって、書き戻したファイルは CRLF のまま。→ Task 3 `test_edit_file_keeps_crlf`
2. search_files が、作業フォルダの外を指すリンク（ファイルとフォルダ）を通る：外の中身が結果に出ない。→ Task 2 `test_search_skips_links_outside`
3. read_file で、1行だけで 10,000 文字を超える（圧縮した JS）：行の途中で止まり、書き置きが残る。→ Task 1 `test_read_one_huge_line`
4. モデルが `start_line` を `"120"` や `120.0` で送る、`"abc"` や `0` を送る：整数なら受け付け、ちがえばエラーで止まらない。→ Task 1 `test_read_line_numbers_as_text`、`test_read_bad_line_numbers`
5. 同じ `old_text` が2か所ある：どちらも書き換えず、件数を返す。→ Task 3 `test_edit_file_ambiguous`

---

### Task 1: read_file の範囲と上限、list_files の上限、結果をまるごと送る

**Files:** Modify `rudinex/tools.py`、`rudinex/agent.py`、`tests/test_tools.py`、`tests/test_agent.py`

**Interfaces:**
- Produces:
  - 上限の定数（Global Constraints）。
  - `_walk(folder: Path) -> tuple[list[Path], bool]`：folder の下のファイル（名前の順、飛ばす決まりつき）と、何か飛ばしたか。
  - `_is_text(path: Path) -> bool`：先頭 8KB に NUL がなければ True。
  - `_line_number(value, name: str) -> int | None`：None はそのまま、`120`・`"120"`・`120.0` は 120。1 未満や整数でないものは `ValueError`（メッセージは「start_line は 1 以上の整数で書いてください」）。
  - `read_file(env, path, start_line=None, end_line=None) -> str`
  - `list_files(env, path=".") -> str`
  - read_file の説明書に `start_line`、`end_line`（`{"type": "integer", "description": …}`、必須ではない）。
  - agent.py：`tool_end` の `result` は切らずにまるごと。
- [ ] テスト（先に書いて失敗を見る）：
  - `test_read_range`：10 行のファイル、`start_line=3, end_line=5` → 3〜5 行目の中身と「全 10 行のうち 3〜5 行目」。
  - `test_read_whole_small_file_unchanged`：短いファイルは中身だけ（書き置きなし。今の `test_write_then_read` のまま）。
  - `test_read_stops_at_line_boundary`：100 文字 × 300 行 → 結果は `MAX_RESULT_CHARS` 以下、最後の中身の行が途中で切れていない、「続きは start_line=」がある。
  - `test_read_one_huge_line`：20,000 文字の1行 → `MAX_RESULT_CHARS` 以下で、「途中で止め」の書き置きがある。
  - `test_read_line_numbers_as_text`：`"2"` と `2.0` を受け付ける。
  - `test_read_bad_line_numbers`：`"abc"`、`0`、`2.5`、start が行数より大きい（「全 10 行です」）、start が end より大きい → どれも「エラー:」。
  - `test_read_binary_refused`：先頭に `\x89PNG\r\n\x1a\n\x00` → 「文字でない」。
  - `test_list_files_limit`：250 ファイル → 200 件と「ほかに 50 件」、結果は `MAX_RESULT_CHARS` 以下。
  - `test_list_files_skips_hidden_and_deps`：`.git/x`、`node_modules/y`、`__pycache__/z`、`.env` を出さず、「出していません」の書き置き。何も飛ばさなければ書き置きなし。
  - `test_list_files_path_into_hidden`：`path=".github"` なら `.github/a.yml` を出す。
  - `test_list_files_skips_links`（Windows では skip）：作業フォルダの外を指すフォルダのリンクの中身を出さない。
  - test_agent：`test_tool_end_sends_whole_result`：3,000 文字の結果がまるごと届く。
- [ ] 実装。
- [ ] Commit `feat: read_file に行の範囲を付け、read_file と list_files は上限で行の切れ目に止まって続きを書き置く`

### Task 2: search_files

**Files:** Modify `rudinex/tools.py`、`tests/test_tools.py`、`tests/test_agent.py`

**Interfaces:**
- Consumes: `_walk`、`_is_text`、上限の定数（Task 1）
- Produces: `search_files(env, pattern, path=".", glob="") -> str`。説明書は list_files の次（`pattern` 必須、`path` と `glob` は省略可）。`BUILTIN_ICONS["search_files"] = "magnifier"`、`BUILTIN_ICONS["list_files"] = "folder"`。
- [ ] テスト：
  - `test_search_regex`：`fetch\(` → `app.js:3: fetch(url)` の形。
  - `test_search_bad_regex_as_text`：`foo(` → 当たり、「そのままの文字」の書き置き。
  - `test_search_glob`：`*.js` は js だけ、`src/*.js` は相対パスで当たる。
  - `test_search_limit`：150 件当たる → 100 件と「100 件で止めました」、結果は `MAX_RESULT_CHARS` 以下。
  - `test_search_long_line_cut`：1,000 文字の行は 200 文字で切る。
  - `test_search_skips_hidden_binary_big`：`.git/`、`node_modules/`、NUL のあるファイル、1MB を超えるファイルは結果に出ない。
  - `test_search_skips_links_outside`（Windows では skip）：外を指すファイルのリンクとフォルダのリンクの中身が出ない。
  - `test_search_nothing_found`：「見つかりませんでした」。
  - `test_search_outside_path_blocked`：`path="../"` → 柵のエラーと `sandbox_blocked`。
  - `test_declarations_order` を `["list_files", "search_files", "read_file", "edit_file", "write_file", "run_command", "use_skill", "delegate"]` に直す（edit_file は Task 3 で足すので、この Task では edit_file を除いた形で通し、Task 3 で足す）。
  - test_agent の `tool_start` のアイコンの期待（`magnifier`）を `folder` に直す。
- [ ] 実装。終わらない正規表現は止められないことを `ponytail:` コメントに書く。
- [ ] Commit `feat: ファイルの中身を探す search_files（標準ライブラリだけ。リンクと隠しフォルダは読まない）`

### Task 3: edit_file、台本、Claude Code の読み替え

**Files:** Modify `rudinex/tools.py`、`rudinex/brain.py`、`rudinex/agent.py`、`rudinex/parts.py`、`workspace/agents/checker.md`、`tests/test_tools.py`、`tests/test_brain.py`、`tests/test_parts.py`、`tests/test_server.py`、`tests/test_agent.py`

**Interfaces:**
- Consumes: Task 1 と 2 の説明書の並び
- Produces:
  - `edit_file(env, path, old_text, new_text) -> str`。`BUILTIN_ICONS["edit_file"] = "scissors"`。
  - write_file と edit_file の `file_written` に `diff`（`make_diff` の文字）を足す。
  - `build_system_prompt(workspace, folder="", with_agents=False, with_skills=True, with_edit=False, with_search=False)`。agent.py は `with_edit="edit_file" in given`、`with_search="search_files" in given` を渡す。
  - `CLAUDE_TOOLS`：Edit と MultiEdit → `edit_file`、Grep → `search_files`。
- [ ] テスト：
  - `test_edit_file_once`：1か所を置き換え、結果に「1 か所」と行の増減。
  - `test_edit_file_not_found` と `test_edit_file_ambiguous`（「2 か所」）：ファイルは変わらない。
  - `test_edit_file_bad_args`：空の old_text、old と new が同じ、ファイルがない → 「エラー:」。
  - `test_edit_file_keeps_crlf`：CRLF のファイルに LF の old_text → 当たり、書いたあともバイトで `\r\n` のまま、`\n` だけの行がない。
  - `test_edit_file_mixed_newlines_refused`、`test_edit_file_non_utf8_refused`（cp932 のバイト）：ファイルは変わらない。
  - `test_edit_file_approval`：detail が `{"path", "diff", "new_file": False, "tool": "edit_file"}`、拒否なら書かない、確認オフなら聞かない。
  - `test_edit_file_cannot_touch_tools_folder`：`tools/x.json` と `Tools/x.json` → 柵のエラー。
  - `test_file_written_has_diff`：write_file と edit_file の `file_written` に `diff`。
  - test_brain：`test_prompt_edit_and_search_lines`：`with_edit` と `with_search` の行が、渡したときだけ入る。
  - test_parts：`test_map_tools` を直す（Edit → edit_file、Grep → search_files）。Grep を「Rudinex にない道具」として使っていたテスト（test_parts、test_server、test_agent）は `WebFetch` に替える。
  - test_agent：`test_checker_gets_no_edit_line`：道具が list_files と read_file と search_files だけのサブエージェントの台本に edit_file の行がない。
- [ ] 実装。BASE_RULES の「list_files や read_file で…確かめて」の行は残す。write_file の説明書に「一部だけ直すときは edit_file を使う」を足す。checker の道具に search_files を足す。
- [ ] Commit `feat: 一部だけを書き換える edit_file（1か所だけに当たる、改行の形を保つ、承認で差分を見せる）`

### Task 4: 部屋と画面

**Files:** Create `rudinex/web/img/icons/folder.png`。Modify `rudinex/web/index.html`、`dev/check_room.py`

- [ ] 確認（先に書いて失敗を見る）：
  - `tool_icons_v2`：`tool_start`（icon `magnifier`、`scissors`、`folder`）で、それぞれの絵が道具箱から飛ぶ。`/img/icons/folder.png` が読める。
  - `tool_note_shows_range`：read_file（`start_line` 120、`end_line` 160）のメモに「120〜160 行目」、search_files（`pattern` fetch、`glob` *.js）のメモに「fetch」と「*.js」、edit_file のメモに「の一部」。
  - `file_written_diff`：`file_written`（diff あり）のメモに「変更を見る」があり、開くと差分の行が出る。diff がない古い知らせでも［開く］は出る。
  - `edit_file_approval`：承認の依頼（kind write_file、detail.tool edit_file）で、カードに差分と「道具「edit_file」で」が出る。
  - `tools_editor_lists_new`：ツールの編集画面に edit_file と search_files が、消せない道具として出る。
  - `agents_editor_claude_code` の Grep を WebFetch に直して通る。`header_one_row` が通り続ける。
- [ ] folder の絵を nano-banana で描く（今の 16 枚と同じ画風、同じ大きさ。背景は透明）。描けたら、Read で目で確かめる。
- [ ] 実装。
- [ ] Commit `feat: 新しい道具のアイコンと、範囲の出るメモ、書いたファイルの差分を部屋で見せる`

### Task 5: 説明

**Files:** Modify `README.md`、`docs/design.md`

- [ ] README：道具の一覧に edit_file と search_files、read_file の範囲、上限の値。「試してみよう」に、大きいファイルの1行を直させる例と、範囲を決めて読ませる例（資料の束の厚さを比べる）。限界（終わらない正規表現は止まらない）。
- [ ] 本物の Gemini で1回（設計書 §8）：大きめのファイルの1行を直させ、edit_file が選ばれて、承認の差分が1か所だけになるのを確かめる。結果を ledger に書く。
- [ ] Commit `docs: 一部を直す・探す・範囲を決めて読む道具の説明`
