# 部品の編集画面 ④ツール Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 道具を画面で編集できるようにする（案b）。今ある道具は、説明の書き換えとオン・オフ。新しい道具は、名前、説明、引数、コマンドのひな形、アイコンで作り、動かすときは承認が要る。部屋では、使った道具のアイコンが道具箱から飛ぶ。

**Architecture:** 道具の設定の読み書きを `rudinex/parts.py` に足す（`workspace/tools/builtin.json` と `workspace/tools/<name>.json`）。`rudinex/tools.py` に `declarations(root)`（今ある道具に設定を重ね、新しい道具を足した説明書）と、ひな形からコマンドを組み立てて動かす仕組みを足す。`agent.py` と `server.py` は、決まった `DECLARATIONS` の代わりに `declarations(root)` を使う。画面の編集画面は②③のものに「道具」の種類を足す。

**Tech Stack:** Python 標準ライブラリ（`shlex`、`shutil.which`、`subprocess`）、素の JS、pytest、Playwright（`uv run --with`）。

**Spec:** `docs/design-editors.md`（§4、§7、§9 の2〜5、§11）

## Global Constraints

- 今ある道具（list_files、read_file、write_file、run_command、use_skill、delegate）は消せない。`builtin.json` には変えたところだけを書く：`{"<名前>": {"description": "…", "enabled": false}}`。説明を空にしたら、元の説明を使う。オフの道具は、親にもサブエージェントにも説明書を渡さない。
- 新しい道具のファイル：`{"name", "description", "parameters": {"<引数名>": "<説明>"}, "command", "icon"}`。引数の値はすべて文字列で、すべて必須。
- 名前：`valid_name` で、英字で始まる（Gemini の決まり）。今ある道具と同じ名前は断る。引数名：`[a-z][a-z0-9_]{0,31}`、`tools` は使えない、10 個まで。
- ひな形：`shlex.split` で語に分ける。`{引数名}` は語まるごとでだけ使える（語の一部なら保存を断る）。`{tools}` は `workspace/tools/` の場所に置き換わり、語の一部でも使える。最初の語が `{引数名}` だけなら断る。ひな形にない `{名前}` や、ひな形で使っていない引数も断る。500 文字まで。
- 動かすとき：シェルを通さない。値が `-` で始まれば実行せずにエラー。実行ファイルは `shutil.which` で探し、Windows で `.bat` か `.cmd` なら断る。作業フォルダで実行し、60 秒で打ち切り、停止ボタンで止まる（run_command と同じ）。毎回承認する（kind は `run_command`、detail に `tool` を足す。全て許可のときは確かめない）。承認のカードには、置き換えたあとのコマンドを出す。
- AI は write_file で `workspace/tools/` に書けない（大文字と小文字だけが違う書き方も含む）。読むことはできる。
- 部屋：知らせ `tool_start` に `icon` を足す。今ある道具の絵は決まり（list_files: magnifier、read_file: scroll、write_file: pencil、run_command: terminal、use_skill: book-blue、delegate: robot-blue）、新しい道具は選んだ絵（既定は wrench）。
- 作業フォルダの一覧と `/folder` は `tools` も断る。
- 文字は `h()` と `append` で入れる。画面の文言は日本語。公開リポジトリなので、個人の情報や API キーを書かない。
- テスト：`uv run pytest`（今は 198 件）。画面の確認：`uv run --with playwright==1.61.0 python dev/check_room.py`（今は 43 個）。

## Review Focus

1. 値にスペース、`;`、`&&`、`$(…)` を入れても、ひな形にないコマンドは動かない（1つの引数のまま渡る）。→ Task 2 `test_custom_tool_value_is_one_argument`
2. `--output=../x` のような `-` で始まる値は断る。→ Task 2 `test_custom_tool_refuses_dash_value`
3. AI が write_file で `tools/builtin.json` や `Tools/x.json` に書こうとする（オフにした run_command を戻そうとする）。→ Task 2 `test_write_file_cannot_touch_tools_folder`
4. `builtin.json` が壊れている・知らない道具の名前がある：今ある道具は元のまま動く。→ Task 1 `test_broken_builtin_json_is_ignored`
5. run_command をオフにする：親にもサブエージェント（名前のあるものも）にも渡らない。→ Task 2 `test_disabled_tool_not_given_to_anyone`

---

### Task 1: parts.py の道具の設定

**Files:** Modify `rudinex/parts.py`、`tests/test_parts.py`

**Interfaces:**
- Produces:
  - `load_builtin(root) -> dict[str, dict]`：`{名前: {"description"?: str, "enabled"?: bool}}`（壊れていれば `{}`）
  - `save_builtin(root, *, name, description, enabled, builtin_names) -> None`
  - `load_custom_tools(root) -> dict[str, dict]`：`{名前: {"description", "parameters", "command", "icon", "path"}}`（読めないファイルは飛ばす）
  - `save_custom_tool(root, *, name, description, parameters, command, icon, create, reserved) -> None`、`delete_custom_tool(root, name) -> None`
  - `check_template(command, parameters) -> list[str]`：語に分けたひな形。決まりに合わなければ `PartError(400)`
- [ ] テスト（先に書いて失敗を見る）：`test_builtin_override_round_trip`（空の説明とオンは書かない）、`test_builtin_unknown_name_refused`、`test_broken_builtin_json_is_ignored`、`test_custom_tool_round_trip`、`test_custom_tool_name_rules`（数字で始まる、今ある道具と同じ、決まりに合わない → 400）、`test_template_rules`（語の一部の `{path}`、最初の語が `{path}`、知らない `{x}`、使っていない引数、閉じていない引用符 → 400。`python {tools}/count.py {path}` は通る）、`test_parameter_name_rules`、`test_custom_tool_delete`、`test_custom_tool_symlink_refused`、`test_bad_tool_file_skipped`。
- [ ] 実装。
- [ ] Commit `feat: 道具の設定（今ある道具の説明とオン・オフ、コマンドのひな形の新しい道具）を読み書きする`

### Task 2: 説明書と、新しい道具を動かす仕組み

**Files:** Modify `rudinex/tools.py`、`rudinex/agent.py`、`tests/test_tools.py`、`tests/test_agent.py`

**Interfaces:**
- Consumes: Task 1 のすべて
- Produces:
  - `declarations(root) -> list[dict]`：今ある道具（オフを除き、説明を重ねる）と、新しい道具の説明書。新しい道具の parameters は JSON Schema（すべて string、すべて required）。
  - `tool_icon(root, name) -> str`
  - `run_tool` は新しい道具も動かす。`run_custom_tool(env, tool, args)`。
  - `run_agent` は `declarations(rules)` を使う。`SUB_TOOLS` をやめ、`sub_tools(root)` にする。知らせ `tool_start` に `icon`。
- [ ] テスト：`test_declarations_apply_overrides`、`test_disabled_tool_not_given_to_anyone`、`test_custom_tool_runs_with_approval`（承認の detail にコマンドと tool）、`test_custom_tool_value_is_one_argument`、`test_custom_tool_refuses_dash_value`、`test_custom_tool_tools_placeholder`、`test_custom_tool_rejected_by_user`、`test_custom_tool_missing_or_extra_args`、`test_custom_tool_refuses_bat_on_windows`（`os.name` と `shutil.which` を偽る）、`test_write_file_cannot_touch_tools_folder`（`tools/builtin.json`、`Tools/x.json`、`./tools/../tools/a.json`）、`test_tool_start_has_icon`。
- [ ] 実装。run_command のプロセスを動かす部分を、新しい道具と共通にする。
- [ ] Commit `feat: 道具の設定を説明書に反映し、コマンドのひな形の道具を承認つきで動かす`

### Task 3: サーバーの /parts/tools

**Files:** Modify `rudinex/server.py`、`tests/test_server.py`

**Interfaces:**
- Produces: `GET /parts/tools` → `{"items": [{"name", "kind": "builtin"|"custom", "description", "default_description", "enabled", "parameters", "command", "icon", "declaration"}], "icons"}`。`POST /parts/tools`（builtin：`{name, kind, description, enabled}`、custom：`{name, kind, description, parameters, command, icon, create}`）。`POST /parts/tools/delete`（custom だけ）。`/parts/agents` の道具の一覧は `sub_tools(root)`。
- [ ] テスト：`test_parts_tools_list`、`test_parts_tools_builtin_edit`、`test_parts_tools_custom_crud`、`test_parts_tools_bad_request`、`test_parts_tools_cannot_delete_builtin`、`test_folders_hide_tools`。`test_parts_unknown_kind` は `/parts/nope` に直す。
- [ ] 実装。
- [ ] Commit `feat: 道具を一覧・作成・更新・削除する /parts/tools`

### Task 4: 編集画面と部屋

**Files:** Modify `rudinex/web/index.html`、`dev/check_room.py`

- [ ] 確認（先に書いて失敗を見る）：
  - `tools_editor_builtin`：上の帯の［ツール］で開く。run_command を選び、説明を書き換え、オフにして保存 → builtin.json に書かれる。名前と引数は書き換えられず、［消す］がない。
  - `tools_editor_custom`：新しく作る（名前、説明、引数「path: 数えるファイル」、ひな形 `wc -l {path}`、アイコン）→「AI に届く形」に説明書の JSON が出る → 保存 → 一覧に出て、ファイルができる → 消す。語の一部の `{path}` は案内が出て保存されない。
  - `tools_editor_from_room`：道具箱の説明パネルの［道具を編集する］で開く。
  - `tool_icon_flies`：`tool_start`（icon: terminal）で `/img/icons/terminal.png` が飛ぶ。
  - `custom_tool_approval`：承認の依頼（kind run_command、detail に tool）で、カードと吹き出しに道具の名前とコマンドが出る。
  - `header_one_row` が通り続ける。
- [ ] 実装。編集画面の欄の出し分けは、`data-kind` に種類を空白区切りで書けるようにする。
- [ ] Commit `feat: 道具の編集画面。使った道具のアイコンが道具箱から飛ぶ`

### Task 5: 説明

**Files:** Modify `README.md`、`docs/design.md`、`rudinex/safety.py`（限界の説明）

- [ ] README：道具の編集画面、新しい道具の作り方（例：`wc -l {path}`、`python {tools}/count.py {path}`）、決まり（シェルを通さない、`-` で始まる値を断る、Windows の `.bat` と `.cmd`）、限界（引数がパスでも外を指すかは確かめない、承認したコマンドからは `tools/` に書ける、全て許可の間は守れない）。
- [ ] Commit `docs: 道具の編集画面と、新しい道具の作り方・限界`
