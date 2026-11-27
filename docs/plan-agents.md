# 部品の編集画面 ③サブエージェント Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** サブエージェントを画面で一覧、作成、編集、削除できるようにする。形式は Claude Code のサブエージェントと同じ（`workspace/agents/<name>.md`）。親は delegate の `agent` で相手を選び、相手は自分の指示と、選んだ道具とモデルで動く。

**Architecture:** ②の `rudinex/parts.py` にサブエージェントの読み書きを足す（frontmatter の読み取りは、読む項目を引数で選べるようにする）。`agent.py` の `run_agent` に `profile`（指示、道具、モデル）を足し、`_delegate` が渡す。サーバーは `/parts/agents` を受ける。画面の編集画面は②のものを種類ごとに切り替えて使う。

**Tech Stack:** Python 標準ライブラリ、素の JS、pytest、Playwright（`uv run --with`）。

**Spec:** `docs/design-editors.md`（§4 共通の作り、§6 サブエージェント、§9 の6、§11 確かめ方）

## Global Constraints

- 依存ライブラリを増やさない。名前は②と同じ決まり（`valid_name`）。説明は 1〜1024 文字で、改行は空白に直す。
- frontmatter の項目：`name`、`description`、`tools`（カンマ区切り。空ならすべて）、`model`（空なら親と同じ）、`icon`。ほかの項目（Claude Code の `color` など）は元の行のまま残す。
- Claude Code の道具の名前の読み替え：Read → read_file、Write と Edit と MultiEdit → write_file、Bash → run_command、Glob と LS → list_files。`Bash(git:*)` のような書き方は、括弧の前の名前で読む。対応のない名前は使わず、編集画面に「Rudinex にありません」と出す。保存しても消さない。
- `model` が選べるモデル（`brain.available_models()`）でなければ、親と同じモデルで動かし、編集画面にそう出す。
- サブエージェントの台本は、基本ルール、AGENTS.md、スキルの一覧、本人の指示の順。delegate は渡さない。上限は 5 回のまま。
- サブエージェントが、渡していない道具を呼んだら、実行せずにエラーを返す。
- 作業フォルダの一覧に `agents` を出さない（`skills` と同じ）。
- 文字は `h()` と `append` で入れる。画面の文言は日本語。公開リポジトリなので、個人の情報や API キーを書かない。
- テスト：`uv run pytest`（今は 158 件）。画面の確認：`uv run --with playwright==1.61.0 python dev/check_room.py`（今は 37 個）。

## Review Focus

1. Claude Code から持ち込んだファイル（`tools: Read, Grep, Bash(git:*)`、`model: sonnet`、`color: blue`）：読み替えた道具だけが渡り、モデルは親と同じになり、編集画面で保存しても `Grep`、`sonnet`、`color` が消えない。→ Task 1 `test_claude_code_agent_round_trip`、Task 2 `test_delegate_maps_claude_code_tools`
2. 道具が1つも読み替えられないサブエージェント（`tools: Grep`）：道具なしで動き、Gemini に空の道具の一覧を送らない。→ Task 2 `test_no_tools_sends_no_declarations`
3. AI が知らない名前のサブエージェントを指定する：同僚は動かず、あるものの名前を返す。→ Task 2 `test_delegate_unknown_agent`
4. `agents/` に大文字と小文字だけが違うファイルがある・リンクがある：作成で上書きせず、リンクの先を書き換えない。→ Task 1 `test_agent_create_refuses_case_collision`、`test_agent_symlink_refused`
5. スキルの編集画面からサブエージェントの編集画面に移る（その逆も）：前の種類の書きかけや欄が残らない。→ Task 4 の確認 `agents_editor_switch_kind`

---

### Task 1: parts.py のサブエージェント

**Files:** Modify `rudinex/parts.py`、`tests/test_parts.py`

**Interfaces:**
- Produces:
  - `split_frontmatter(text, keys=("name", "description"))`：読む項目を選べる。
  - `load_agents(root) -> dict[str, dict]`：`{name: {"description", "body", "tools": list[str], "model", "icon", "path", "raw"}}`。名前はファイル名（拡張子なし）。
  - `save_agent(root, *, name, description, body, icon, tools: list[str], model, create) -> None`、`delete_agent(root, name) -> None`
  - `map_tools(names: list[str], known: list[str]) -> tuple[list[str], list[str]]`：(Rudinex の道具の名前, 対応のない名前)
- [ ] テスト（先に書いて失敗を見る）：`test_agent_round_trip`、`test_claude_code_agent_round_trip`、`test_agent_tools_yaml_list`（`tools:` の下に `- Read` の書き方）、`test_map_tools`、`test_agent_create_refuses_case_collision`、`test_agent_bad_name_and_description`、`test_agent_delete`、`test_agent_symlink_refused`（Windows では skip）、`test_agent_tools_value_quoted`（`Bash(git:*)` を YAML で読める形で書く）。
- [ ] 実装。名前と説明の確かめは、スキルと共通の関数にする。
- [ ] Commit `feat: サブエージェントを Claude Code と同じ形（agents/<name>.md）で読み書きする`

### Task 2: delegate の agent と、サブエージェントの台本・道具・モデル

**Files:** Modify `rudinex/agent.py`、`rudinex/tools.py`（delegate の説明書）、`rudinex/brain.py`、`tests/test_agent.py`、`tests/test_brain.py`

**Interfaces:**
- Consumes: `load_agents`、`map_tools`（Task 1）
- Produces:
  - `run_agent(..., profile: dict | None = None)`：`{"name", "body", "tools": list[str] | None, "model": str | None}`。tools が None ならすべて。
  - `build_system_prompt(workspace, folder="", with_agents=False)`：親だけ「サブエージェントの一覧」（kind `agents_index`）を足す。サブエージェントの指示は kind `agent_prompt`。
  - 知らせ `sub_start`：`{"agent": "sub", "task", "name", "icon"}`（名前のない同僚なら name と icon は ""）。
- [ ] テスト：`test_parent_prompt_lists_agents`、`test_sub_prompt_has_no_agent_list`、`test_delegate_to_named_agent`（指示が台本の最後に入り、道具は選んだものだけ、モデルは選んだもの）、`test_delegate_maps_claude_code_tools`、`test_delegate_unknown_model_uses_parent`、`test_delegate_unknown_agent`、`test_sub_cannot_call_tool_not_given`、`test_no_tools_sends_no_declarations`（brain の設定に道具を入れない）。既存の `test_delegate_runs_child_with_fresh_history` の sub_start を新しい形に直す。
- [ ] 実装。
- [ ] Commit `feat: delegate の agent で、名前のあるサブエージェントに任せる（自分の指示・道具・モデルで動く）`

### Task 3: サーバーの /parts/agents

**Files:** Modify `rudinex/server.py`、`tests/test_server.py`

**Interfaces:**
- Produces: `GET /parts/agents` → `{"items": [{"name", "description", "body", "icon", "tools", "model", "mapped", "unknown_tools", "model_ok"}], "icons", "tools": [{"name", "description"}], "models"}`。`POST /parts/agents`（`tools` は文字のリスト、`model` は文字）。`POST /parts/agents/delete`。`parts_changed` の kind は `agents`。作業フォルダの一覧と `/folder` は `agents` を断る。
- [ ] テスト：`test_parts_agents_crud`、`test_parts_agents_bad_tools`（文字でない、カンマや改行を含む）、`test_folders_hide_agents`。`test_parts_unknown_kind` は `/parts/tools` に直す（④で作る）。
- [ ] 実装。
- [ ] Commit `feat: サブエージェントを一覧・作成・更新・削除する /parts/agents`

### Task 4: 編集画面と部屋

**Files:** Modify `rudinex/web/index.html`、`dev/check_room.py`

- [ ] 確認（先に書いて失敗を見る）：
  - `agents_editor`：上の帯の［サブエージェント］で開く。作る（道具の印を外し、モデルを選ぶ）→ 一覧に出て、ファイルに `tools:` と `model:` がある → 消す。「AI に届く形」に親の一覧の1行と、本人に届く指示が出る。
  - `agents_editor_claude_code`：`tools: Read, Grep` と `model: sonnet` のファイルを選ぶと、read_file だけに印が付き、「Grep は Rudinex にありません」と「sonnet は選べないので、親と同じモデルで動きます」が出る。保存しても Grep と sonnet が残る。
  - `agents_editor_switch_kind`：スキルの編集画面からサブエージェントに切り替えると、スキルの欄が隠れる。
  - `agents_editor_from_room`：同僚の説明パネルの［サブエージェントを編集する］で開く。
  - `sub_bubble_shows_name`：`sub_start`（name と icon あり）で、同僚の吹き出しに名前とアイコンが出る。
  - `header_one_row` が通り続ける（通らなくなったら「書き込みを毎回確認」を［設定］へ移す）。
- [ ] 実装。編集画面の欄は `data-kind` で種類ごとに出し分ける。
- [ ] Commit `feat: サブエージェントの編集画面。同僚の吹き出しに名前とアイコンを出す`

### Task 5: サンプルと説明

**Files:** Create `workspace/agents/checker.md`。Modify `.gitignore`、`README.md`、`docs/design.md`

- [ ] サンプル `checker`：作ったアプリのファイルを読んで、まちがいや分かりにくいところを指摘する。道具は list_files と read_file だけ（書き換えない）。アイコンは robot-green。
- [ ] README：サブエージェントの形、編集画面、delegate の agent、Claude Code からの持ち込み。
- [ ] Commit `docs: サンプルのサブエージェント checker と、使い方の説明`
