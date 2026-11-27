# 部品の編集画面 ②スキル Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** スキルを画面で一覧、作成、編集、削除できるようにする。形式は Agent Skills（`workspace/skills/<name>/SKILL.md`）。編集画面に「AI に届く形」を出し、部屋ではスキルのアイコンが本棚から机へ飛ぶ。

**Architecture:** スキルのファイルの読み書きを新しい `rudinex/parts.py` にまとめる（③サブエージェント、④道具もここに足す）。サーバーは `GET /parts/skills`、`POST /parts/skills`、`POST /parts/skills/delete` を受け、保存したら `parts_changed` を知らせる。画面は `<dialog>` の編集画面を1つ足す。use_skill は、スキルのフォルダの中のファイルも読めるようにする。

**Tech Stack:** Python 標準ライブラリ（PyYAML は入れない）、素の JS（index.html 1ファイル）、pytest、Playwright（`uv run --with`）。アイコンは agy（nano-banana）で生成し、Pillow で切り抜く（作業用）。

**Spec:** `docs/design-editors.md`（§4 共通の作り、§5 スキル、§9 の1、§11 確かめ方）

## Global Constraints

- 依存ライブラリを増やさない（`pyproject.toml` は変えない）。
- 名前は Agent Skills の決まり：英小文字と数字とハイフン、1〜64 文字。ハイフンは最初と最後に置けず、2つ続けられない。
- 説明は 1〜1024 文字（Agent Skills の決まり）。改行は空白に直して1行にする。
- frontmatter に書く説明はいつも `"…"`（JSON の文字列の書き方。YAML の二重引用符として読める）で書く。外のツールの YAML で読めなくならないように。
- アイコンは frontmatter の `metadata:` の下の `icon:`。書いていなければ、スキルの既定のアイコン（`book-blue`）。
- 編集画面からは `workspace/skills/` の外に書けない、消せない（`resolve_in_workspace` を使う。リンクの先が外なら断る）。
- 文字は `h()` と `append` で入れる（`innerHTML` を使わない）。画面の文言は日本語。
- 公開リポジトリなので、学校名・学生のプロジェクトID・個人情報・API キーを書かない。
- テスト：`uv run pytest`（今は 99 件）。画面の確認：`uv run --with playwright==1.61.0 python dev/check_room.py`（今は 30 個）。

## Review Focus

1. ほかのツールで作った SKILL.md（`license:`、`allowed-tools:`、行をまたぐ `description: >` を含む）を編集画面で保存する：知らない項目が消えずに残る。→ Task 2 `test_save_keeps_unknown_keys`、`test_block_scalar_description`
2. Windows のメモ帳で作った SKILL.md（CRLF の改行、先頭に BOM）：読める。→ Task 2 `test_crlf_and_bom`
3. 古い形のスキル（`skills/x.md`）と同じ名前のフォルダのスキルがある：フォルダのほうを使い、一覧に2つ出ない。→ Task 2 `test_folder_wins_over_legacy`
4. `skills/` の中に、workspace の外を指すリンクがある：読めるが、編集画面からは書き換えも削除もできない。→ Task 2 `test_symlink_outside_refused`
5. 編集画面で書きかけのまま、別のスキルを選ぶ・閉じる：確かめずに捨てない。→ Task 5 の確認 `skills_editor_dirty`

---

### Task 1: アイコンの候補のドット絵

**Files:**
- Create: `rudinex/web/img/icons/*.png`（16 個）
- Create（リポジトリの外）: 切り抜きのスクリプト（scratchpad の `sprites/`）

**Interfaces:**
- Produces: 道具 `wrench`、`hammer`、`magnifier`、`pencil`、`scissors`、`terminal`、`gear`。スキル `book-blue`、`book-red`、`book-green`、`book-yellow`、`scroll`。同僚 `robot-blue`、`robot-red`、`robot-green`、`robot-yellow`。背景が透明で、余白を切り詰めた PNG。

- [ ] **Step 1:** 作業の前に nano-banana-image スキルを読み直す。4×4 に並べた1枚を、部屋の絵（`rudinex/web/img/room/`）と同じ画風・マゼンタ（#FF00FF）一色の背景で描かせる（個人の Gmail のアカウントの agy）。
- [ ] **Step 2:** マゼンタを透明にし、16 マスに切り分け、余白を切り詰めて保存する（`uv run --with pillow`）。
- [ ] **Step 3: 確かめる。** 一覧の画像を開き、16 個そろって、マゼンタのふちが残っていないことを目で見る。
- [ ] **Step 4: Commit** `feat: 部品のアイコンの候補のドット絵（道具7、スキル5、同僚4）`

### Task 2: parts.py（スキルのファイルの読み書き）

**Files:**
- Create: `rudinex/parts.py`、`tests/test_parts.py`
- Modify: `rudinex/tools.py`（`_split_frontmatter` と `load_skills` を parts.py へ移す）、`rudinex/brain.py`（import 先）、`tests/test_tools.py:80-87`（返り値の形が変わる）

**Interfaces:**
- Produces:
  - `valid_name(name: str) -> bool`
  - `split_frontmatter(text: str) -> tuple[dict, list[list[str]], str]`：(読めた項目, 知らない項目の元の行, 本文)。項目の値は文字列、`metadata` だけは `dict[str, str]`。
  - `load_skills(root: Path) -> dict[str, dict]`：`{name: {"description", "body", "icon", "files", "legacy", "dir", "path", "raw", "metadata"}}`。`dir` は古い形なら None。`icon` は名前の形でなければ ""。
  - `save_skill(root: Path, *, name: str, description: str, body: str, icon: str, create: bool) -> None`
  - `delete_skill(root: Path, name: str) -> None`
  - `class PartError(Exception)`：`status`（400/404/409）と、画面に出せる日本語の `message`。

- [ ] **Step 1: 失敗するテストを書く**（`tests/test_parts.py`）
  - `test_folder_skill`：`skills/w/SKILL.md`（`metadata:` の下に `icon: scroll`）と `skills/w/ref/a.md` → `icon == "scroll"`、`files == ["ref/a.md"]`、`legacy is False`。
  - `test_legacy_skill_still_loads`：`skills/old.md` → `legacy is True`、`dir is None`。
  - `test_folder_wins_over_legacy`：`skills/w.md`（name: w）と `skills/w/SKILL.md` → 1つだけで、`legacy is False`。
  - `test_crlf_and_bom`：CRLF と BOM の SKILL.md の description が読める。
  - `test_quoted_values`：`description: "a: b"` と `'it''s'` が `a: b`、`it's`。
  - `test_block_scalar_description`：`description: >` と次の字下げした2行 → 1行につないだ説明。
  - `test_bad_icon_ignored`：`icon: ../room/bg` → `icon == ""`。
  - `test_create_and_round_trip`：`save_skill(create=True)` → `skills/n/SKILL.md` ができ、`load_skills` で同じ値。改行入りの説明は1行になる。ファイルに `description: "` がある。
  - `test_create_existing_is_409` / `test_update_missing_is_404`。
  - `test_bad_names`（parametrize：`"Weather"`、`"a_b"`、`"-a"`、`"a-"`、`"a--b"`、`""`、`"x"*65`、`"../x"`、`"a/b"`）→ 400。
  - `test_bad_description`：空と 1025 文字 → 400。
  - `test_save_keeps_unknown_keys`：`license: MIT`、`allowed-tools:` と字下げした行、`metadata:` の下の `author: x` があるスキルを保存 → 3つとも残り、`icon` が足される。
  - `test_save_migrates_legacy`：`skills/old.md` を `create=False` で保存 → `skills/old/SKILL.md` ができ、`skills/old.md` は消える。
  - `test_delete_folder_and_legacy`：フォルダ（中のファイルごと）と古い形の両方が消える。ないものは 404。
  - `test_symlink_outside_refused`（Windows では skip）：`skills/ext` が外のフォルダを指すリンク → 読めるが、保存と削除は 400 で、外のファイルは残る。
- [ ] **Step 2:** `uv run pytest tests/test_parts.py` → `ModuleNotFoundError: rudinex.parts` で失敗。
- [ ] **Step 3: 実装する。** frontmatter は `^---\n(.*?)\n---[ \t]*(?:\n|$)`（改行は先に `\n` にそろえる）。字下げのない行から次の字下げのない行の手前までを1項目とし、`name`、`description`、`metadata` 以外は元の行のまま `raw` に残す。書くときは name、description、`raw` の行、`metadata`（`icon` を足す）の順。書く場所は `resolve_in_workspace(root, f"skills/{name}/SKILL.md")`、消すフォルダは `shutil.rmtree`（リンクなら断る）。
- [ ] **Step 4:** `uv run pytest` → すべて通る（`test_skills_frontmatter` は新しい形に合わせて直す）。
- [ ] **Step 5: Commit** `feat: スキルを Agent Skills の形（skills/<name>/SKILL.md）で読み書きする parts.py`

### Task 3: use_skill でフォルダの中のファイルを読む

**Files:**
- Modify: `rudinex/tools.py`（`use_skill`、`DECLARATIONS`、`run_tool` の `sandbox_blocked`）
- Test: `tests/test_tools.py`

**Interfaces:**
- Consumes: `load_skills`（Task 2）
- Produces: `use_skill(env, name: str, file: str = "") -> str`。知らせ `skill_loaded` に `icon` と `file` を足す：`{"agent", "name", "file", "chars", "icon"}`。

- [ ] **Step 1: 失敗するテストを書く**
  - `test_use_skill_lists_folder_files`：本文の最後に `ref/a.md` が並ぶ。
  - `test_use_skill_reads_file_in_folder`：`file="ref/a.md"` で中身が返る。知らせに `file` と `icon`。
  - `test_use_skill_file_outside_blocked`：`file="../other/SKILL.md"` と `"/etc/hosts"` → `エラー` で、`sandbox_blocked` が出る。
  - `test_use_skill_file_on_legacy`：古い形のスキルに `file` → `エラー`。
- [ ] **Step 2:** `uv run pytest tests/test_tools.py` → 4つ失敗（`unexpected keyword argument 'file'` など）。
- [ ] **Step 3: 実装する。** 読む場所は `resolve_in_workspace(skill["dir"], file)`（作業フォルダの柵に例外を作らない）。外なら `SandboxError("スキル <name> のフォルダの外は読めません: …")`。`run_tool` の `sandbox_blocked` の `path` は `args.get("path") or args.get("file")`。
- [ ] **Step 4:** `uv run pytest` → すべて通る。
- [ ] **Step 5: Commit** `feat: use_skill の file で、スキルのフォルダの中の資料を読めるようにする`

### Task 4: サーバーの /parts/skills

**Files:**
- Modify: `rudinex/server.py`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `load_skills`、`save_skill`、`delete_skill`、`PartError`（Task 2）
- Produces:
  - `GET /parts/skills` → `{"items": [{"name", "description", "body", "icon", "files", "legacy"}], "icons": [...], "default_icon": "book-blue"}`
  - `POST /parts/skills` `{"name", "description", "body", "icon", "create"}` → `{"ok": true}`
  - `POST /parts/skills/delete` `{"name"}` → `{"ok": true}`
  - 保存と削除のあとに知らせ `parts_changed` `{"agent": "main", "kind": "skills"}`
  - どれもトークンが要る。ほかの kind は 404。

- [ ] **Step 1: 失敗するテストを書く**
  - `test_parts_need_token`：GET と POST がトークンなしで 403。
  - `test_parts_skills_crud`：作る → 一覧に出る → 書き換える → 消す。`icons` に `book-blue` がある。
  - `test_parts_bad_icon`：候補にないアイコンは 400。
  - `test_parts_changed_event`：保存で `parts_changed` が届く。
  - `test_parts_unknown_kind`：`/parts/agents` は 404（③で作る）。
- [ ] **Step 2:** `uv run pytest tests/test_server.py` → 5つ失敗（404 など）。
- [ ] **Step 3: 実装する。** アイコンの候補は `WEB / "img" / "icons"` の `*.png` の名前。スキルは `session.root` から読む（作業フォルダを変えても同じ）。
- [ ] **Step 4:** `uv run pytest` → すべて通る。
- [ ] **Step 5: Commit** `feat: スキルを一覧・作成・更新・削除する /parts/skills`

### Task 5: 編集画面と部屋

**Files:**
- Modify: `rudinex/web/index.html`、`dev/check_room.py`
- Delete: `rudinex/web/img/room/book.png`（アイコンに置き換わる）

**Interfaces:**
- Consumes: `/parts/skills`（Task 4）、`skill_loaded` の `icon` と `file`（Task 3）

- [ ] **Step 1: 失敗する確認を書く**（`dev/check_room.py`）
  - `skills_editor`：tmp の workspace に `skills/w/SKILL.md` を置いて開く。上の帯の［スキル］で開き、一覧に w が出る。［新しく作る］で名前・説明・本文を入れ、アイコンを選び、「AI に届く形」に `- 名前: 説明` が出る。［保存］で一覧に出て、ディスクに SKILL.md ができる。［消す］（確かめのダイアログを受ける）で一覧からもディスクからも消える。
  - `skills_editor_legacy`：`skills/old.md` を選ぶと古い形の案内が出る。保存すると `skills/old/SKILL.md` に移る。
  - `skills_editor_dirty`：書きかけで別のスキルを選ぶと確かめが出て、「やめる」なら書きかけが残る。
  - `skills_editor_from_shelf`：本棚の説明パネルの［編集する］で同じ編集画面が開く。
  - `skill_icon_flies`：`skill_loaded`（`icon: "scroll"`）で `/img/icons/scroll.png` の絵が飛ぶ。
  - `header_one_row`：幅 1440px で、上の帯の部品がすべて同じ段にある。
- [ ] **Step 2:** `uv run --with playwright==1.61.0 python dev/check_room.py skills_editor skills_editor_legacy skills_editor_dirty skills_editor_from_shelf skill_icon_flies header_one_row` → 失敗（［スキル］がない、など）。
- [ ] **Step 3: 実装する。** 上の帯の［設定］の左に［スキル］。編集画面は左に一覧（アイコン、名前、説明）、右にフォーム（名前は作るときだけ書ける、説明、アイコンの候補、本文、フォルダの中のほかのファイル、保存先、AI に届く形）。下に［消す］［保存］［閉じる］。`parts_changed` で一覧だけを読み直す（書きかけのフォームは消さない）。`fly()` は絵の URL と幅を受け取る形にする。
- [ ] **Step 4:** `uv run --with playwright==1.61.0 python dev/check_room.py` → 36 個すべて通る。スクリーンショットを目で見る。
- [ ] **Step 5: Commit** `feat: スキルの編集画面。AI に届く形を見せ、部屋ではスキルのアイコンが飛ぶ`

### Task 6: サンプルを新しい形に移し、説明を直す

**Files:**
- Move: `workspace/skills/weather-app.md` → `workspace/skills/weather-app/SKILL.md`、`todo-app.md` → `todo-app/SKILL.md`（`metadata.icon` を足す）
- Modify: `.gitignore`、`README.md`、`docs/design.md`

- [ ] **Step 1:** `git mv` で移し、frontmatter を新しい形に書き直す。`.gitignore` の例外をフォルダに直す。
- [ ] **Step 2:** `uv run pytest` と `git status --ignored workspace` → サンプルの2つのフォルダが管理され、ほかは無視されている。
- [ ] **Step 3:** README にスキルの形、編集画面、use_skill の `file`、限界（スキルのスクリプトを AI は直接実行しない）を書く。
- [ ] **Step 4: Commit** `docs: サンプルのスキルを Agent Skills の形に移し、編集画面の使い方を書く`
