# 部屋の画面 v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 部屋の絵を部品ごとのドット絵に分け、エージェントの動きをロボットのポーズと小物の動きで見せる（案A）。承認はロボットの吹き出しとチャットの両方に出し、チャットの差分は閉じておく。

**Architecture:** `rudinex/web/index.html` の部屋を、背景1枚の上に部品の `<img>` を重ねる形に作り直す。知らせは「動きの順番待ち」（`anim`）に入れて1つずつ再生し、ロボットなどの状態は要素の `data-pose` で持つ。サーバー（Python）は変えない。確認は、Rudinex のサーバーを同じプロセスで立てて知らせを直接流し、Playwright で画面の状態を確かめるスクリプト（`dev/check_room.py`）で行う。

**Tech Stack:** HTML・CSS・素の JS（1ファイル）。絵は agy（nano-banana）で生成し、Pillow で切り抜く（作業用。依存には入れない）。確認は Playwright（`uv run --with playwright`。依存には入れない）。

**Spec:** `docs/design-room-v2.md`（元の設計は `docs/design.md` §6.8）

## Global Constraints

- サーバー（`rudinex/*.py`）は変えない。知らせの種類は今のまま。
- 依存ライブラリを増やさない（`pyproject.toml` は変えない）。Pillow と Playwright は作業と確認のときだけ `uv run --with` で使う。
- 外部の CDN やビルドの手順に頼らない。サーバーが配るのは `web/` の中だけ。
- 画像の生成スクリプトはリポジトリに入れない（design.md §6.8）。
- 文字は `h()` と `append` で入れる（`innerHTML` を使わない）。
- 画面の文言は日本語。部品の名前は授業の言葉にそろえる。
- `prefers-reduced-motion` のときは、動きを止めてもポーズは変える。
- 絵は `image-rendering: pixelated` で表示する。
- 公開リポジトリなので、学校名・学生のプロジェクトID・個人情報を書かない。

## Review Focus

1. 道具の知らせが一瞬で大量に来る（read_file を10回、50ミリ秒で）：部屋の動きが何秒も遅れ続けず、同じ道具は1回の動きにまとまる。→ Task 3 の確認 `burst`
2. 吹き出しが出ている承認を、チャットのカードで答える（逆も）：もう片方のボタンも押せなくなり、吹き出しは消える。→ Task 4 の確認 `answer_in_chat`
3. 承認を待っている間に画面を再読み込みする：吹き出しが出直す（`pending_approvals` から）。→ Task 4 の確認 `reload_pending`
4. サブエージェントからの承認：吹き出しは同僚の側に出て、「同僚が求めています」と分かる。→ Task 4 の確認 `sub_approval`
5. 動きの途中で停止を押す：ロボットが道具を持ったまま固まらず、待機に戻る。→ Task 3 の確認 `stop_mid`

---

### Task 1: 部品の絵を生成して切り抜く

**Files:**
- Create: `rudinex/web/img/room/bg.png`, `desk.png`, `robot_idle.png`, `robot_think.png`, `robot_tool.png`, `robot_ask.png`, `robot_done.png`, `toolbox_closed.png`, `toolbox_open.png`, `sub_sleep.png`, `sub_work.png`, `guard.png`, `stop.png`, `book.png`, `wrench.png`
- Create（リポジトリの外）: 作業用の切り抜きスクリプト（scratchpad）

**Interfaces:**
- Produces: 上の15ファイル。`bg.png` は 1376×768（今の `office.png` と同じ大きさ・同じ構図）。ほかは背景が透明で、余白を切り詰めた PNG。

- [ ] **Step 1: 背景を作る。** `office.png` を見本に、机・椅子・ロボット・道具箱・同僚と机・柵・STOP の標識を消し、床と壁で埋めた絵を描かせる（nano-banana の編集）。大きさを 1376×768 に合わせる。
- [ ] **Step 2: 部品を描かせる。** 見本は `office.png`。背景はマゼンタ（#FF00FF）一色。同じ回で描くもの：ロボット5ポーズを横一列（待機・考え中・道具を持つ・片手を挙げて吹き出しを指す・両手を挙げて喜ぶ）。道具箱の閉と開。同僚の寝ている姿と作業中の姿（机ごと）。机と椅子。柵、STOP、本、工具はまとめて1枚。
- [ ] **Step 3: 切り抜く。** マゼンタに近い色を透明にし、横一列の絵は部品ごとに切り分け、余白を切り詰めて保存する（`uv run --with pillow`）。
- [ ] **Step 4: 確かめる。**

Run: 各ファイルを開き、四隅が透明（アルファ0）で、ドット絵の絵柄が `office.png` とそろっているかを目で見る。`bg.png` は `file` で 1376 x 768。
Expected: 15ファイルすべてそろう。マゼンタのふちが残っていない。

- [ ] **Step 5: Commit**

```bash
git add rudinex/web/img/room/
git commit -m "feat: 部屋の部品ごとのドット絵（背景、机、ロボット5ポーズ、道具箱、同僚、柵、STOP、本、工具）"
```

### Task 2: 部品を重ねた部屋と、確かめる道具

**Files:**
- Modify: `rudinex/web/index.html`（`.stage` の中身、部屋の CSS、`PARTS`）
- Create: `dev/check_room.py`（確認用。Rudinex のサーバーを同じプロセスで立て、知らせを流して画面を調べる）、`dev/README.md`（使い方3行）

**Interfaces:**
- Consumes: Task 1 の15ファイル
- Produces:
  - DOM：`#robot`（`img`、属性 `data-pose` = `idle|think|tool|ask|done`）、`#sub`（`data-pose` = `sleep|work`）、`#toolbox`（`data-open` = `0|1`）、`#guard`、`#stop`、`#desk`。画像は `/img/room/<名前>.png`。
  - JS：`setPose(el, pose)`（`data-pose` と `src` を同時に変える）
  - `dev/check_room.py`：`python dev/check_room.py [確認の名前…]` で、名前ごとの確認を順に実行し、`OK 名前` か `NG 名前: 理由` を出す。最後に NG があれば終了コード1。スクリーンショットは `dev/out/`（git 管理外）に保存。起動は `uv run --with playwright python dev/check_room.py`。

- [ ] **Step 1: 確認を書く。** `dev/check_room.py` に確認 `static` を書く：ページを開き、(1) `#robot` の `data-pose` が `idle`、(2) 部屋の画像がすべて読み込めている（`naturalWidth > 0`）、(3) `.part` の枠線が見えない（`getComputedStyle` の `border-style` が `none`、または色が透明）、(4) コンソールのエラーが0件。
- [ ] **Step 2: 失敗を見る。**

Run: `uv run --with playwright python dev/check_room.py static`
Expected: `NG static`（`#robot` がない）

- [ ] **Step 3: 部屋を作る。** `<img class="room">` を `bg.png` に替え、部品の `<img>` を % で重ねる。位置は `office.png` での位置に合わせる。前後関係は、背景 → ロボット → 机 → 紙の束 → 道具箱・同僚・柵・STOP → 飛ぶ小物 → 吹き出し。`.part` のボタンは残し（クリックで説明）、赤枠・点線・点滅の CSS を消す。マウスを乗せたときは薄く光らせ（例：`background: rgba(255,255,255,.18)`）、`:focus-visible` はオレンジの輪郭のまま。Memory と Evaluator の灰色と「未実装」は残す。`.gitignore` に `dev/out/` を足す。
- [ ] **Step 4: 通るのを見る。**

Run: `uv run --with playwright python dev/check_room.py static`
Expected: `OK static`。スクリーンショットを目で見て、部品の位置と大きさが部屋に合っている。

- [ ] **Step 5: Commit**

```bash
git add rudinex/web/index.html dev/ .gitignore
git commit -m "feat: 部屋を部品の絵を重ねる形にし、赤枠をやめる。画面を確かめるスクリプト"
```

### Task 3: 動きの順番待ちと、知らせごとの動き

**Files:**
- Modify: `rudinex/web/index.html`（JS：`anim`、`HANDLERS`）
- Modify: `dev/check_room.py`（確認を足す）

**Interfaces:**
- Consumes: Task 2 の `setPose(el, pose)` と DOM
- Produces:
  - `anim.push(key, run, ms = 900)`：動きを並べる。`key` が直前の未再生の動きと同じなら、まとめて回数を数える（吹き出しに「read_file ×3」）。
  - `anim.flush()`：未再生の動きを、待たずに最後の状態まで進める。
  - `anim.clear()`：未再生の動きを捨てる。
  - `fly(itemName, fromEl, toEl)`：本や工具を飛ばす。

- [ ] **Step 1: 確認を書く。** `dev/check_room.py` に次の確認を足す（知らせは `session.emit` で流す）。
  - `think`：`thinking` を流すと、1秒以内に `#robot[data-pose=think]`。
  - `tool`：`tool_start`（list_files）を流すと、`#toolbox[data-open="1"]` と `#robot[data-pose=tool]` になり、`tool_end` と `usage` のあと待機に戻る。
  - `done`：`done` と `idle` を流すと `done` のポーズになり、3秒以内に `idle` に戻る。
  - `sub`：`sub_start` で `#sub[data-pose=work]`、`sub_end` のあと `sleep`。
  - `blocked`：`sandbox_blocked` で `#guard` に揺れのクラスが付く。
  - `burst`（Review Focus 1）：`tool_start`/`tool_end`（read_file）を10組、続けて流す。最後の知らせから3秒以内にロボットが道具のポーズを終え、吹き出しに「×」でまとめた回数が出たことがある。
  - `stop_mid`（Review Focus 5）：`tool_start` を3つ流した直後に `stopped` と `idle` を流すと、2秒以内に `#robot[data-pose=idle]`、`#toolbox[data-open="0"]`。
- [ ] **Step 2: 失敗を見る。**

Run: `uv run --with playwright python dev/check_room.py think tool done sub blocked burst stop_mid`
Expected: すべて NG（動きがまだない）

- [ ] **Step 3: `anim` と動きを作る。** 動きは design-room-v2.md §5.3 の表のとおり。サブエージェントの動き（`agent === "sub"`）は同僚の側で見せる。`done` は1.5秒見せてから待機。`stopped` と `error` は `anim.clear()` のあと待機。`idle` で道具箱を閉じる。チャットと説明パネルの更新は今までどおり、知らせが届いたらすぐ行う（`anim` を通さない）。`prefers-reduced-motion` のときは飛ぶ動きを省き、ポーズだけ変える。今の `binder` と `say()` の吹き出しは、この仕組みに置き換える。
- [ ] **Step 4: 通るのを見る。**

Run: `uv run --with playwright python dev/check_room.py static think tool done sub blocked burst stop_mid`
Expected: すべて OK

- [ ] **Step 5: Commit**

```bash
git add rudinex/web/index.html dev/check_room.py
git commit -m "feat: 知らせを動きの順番待ちに入れ、ロボットのポーズと小物の動きで見せる"
```

### Task 4: 承認の吹き出しと、差分のアコーディオン

**Files:**
- Modify: `rudinex/web/index.html`（`approvalCard`、吹き出し、`HANDLERS.approval_request`）
- Modify: `dev/check_room.py`

**Interfaces:**
- Consumes: Task 3 の `anim.flush()`、Task 2 の `#robot` と `#sub`
- Produces:
  - `#ask-bubble`（部屋の中の承認の吹き出し。中に `.ask-yes`、`.ask-no`、`.ask-diff`）
  - `answerApproval(id, ok)`：吹き出しとチャットのカードの両方を押せなくし、吹き出しを消し、`/approve` を送る。

- [ ] **Step 1: 確認を書く。**
  - `bubble`：別スレッドで `session.approvals.ask("main", "write_file", {...})` を呼ぶと、`#ask-bubble` が見え、「作っていい？」と［許可する］［拒否する］がある。`#robot[data-pose=ask]`。
  - `answer_in_bubble`：吹き出しの［許可する］を押すと、`ask()` が `True` を返し、チャットのカードのボタンが `disabled` になり、吹き出しが消える。
  - `answer_in_chat`（Review Focus 2）：チャットのカードの［拒否する］を押すと、`ask()` が `False` を返し、吹き出しが消える。
  - `diff_closed`：チャットのカードの差分は `<details>` で閉じていて、見出しが「変更を見る（+2行 −1行）」の形。吹き出しの「変更を見る」を押すと、その `<details>` が開く。
  - `sub_approval`（Review Focus 4）：`ask("sub", "run_command", ...)` では、吹き出しが同僚の近くに出て、「同僚」の文字を含む。
  - `reload_pending`（Review Focus 3）：承認を待っている間に再読み込みすると、吹き出しが出直す。
  - `narrow`：画面の幅を 900px にすると、吹き出しは見えず、チャットのカードだけが出る。
- [ ] **Step 2: 失敗を見る。**

Run: `uv run --with playwright python dev/check_room.py bubble answer_in_bubble answer_in_chat diff_closed sub_approval reload_pending narrow`
Expected: すべて NG

- [ ] **Step 3: 作る。** `approval_request` が来たら `anim.flush()` してから吹き出しを出す。文言は design-room-v2.md §5.4。差分の行数は `+`（`+++` を除く）と `-`（`---` を除く）で始まる行を数える。コマンドの承認は開いたまま。幅 980px 以下（今の `@media` と同じ境目）では吹き出しを出さない。`idle` で吹き出しを消す。
- [ ] **Step 4: 通るのを見る。**

Run: `uv run --with playwright python dev/check_room.py`（引数なし＝すべての確認）
Expected: すべて OK

- [ ] **Step 5: Commit**

```bash
git add rudinex/web/index.html dev/check_room.py
git commit -m "feat: 承認をロボットの吹き出しにも出し、チャットの差分は閉じておく"
```

### Task 5: 仕上げ（録画、文書、古い絵の削除）

**Files:**
- Delete: `rudinex/web/img/office.png`
- Modify: `docs/design.md`（§6.8 の冒頭に v2 への案内）、`README.md`（部屋の見方の表、スクリーンショット、`dev/` の一言）、`docs/images/screenshot.png`
- Create（git 管理外）: 一連の動きの録画（`dev/out/`）

- [ ] **Step 1: 一連の動きを録画する。** `dev/check_room.py` に `demo` を足す：指示 → 考え中 → スキル → 道具 → 承認 → 許可 → サブエージェント → 完了を、本物に近い間隔で流し、Playwright の録画で保存する。gif にできれば gif にする（ffmpeg があれば）。
- [ ] **Step 2: 文書を直す。** README の部屋の表を新しい動きに合わせ、スクリーンショットを撮り直す。design.md §6.8 の冒頭に「部屋の絵と動きは design-room-v2.md」と書く。`office.png` を消し、参照が残っていないことを `git grep office.png` で確かめる。
- [ ] **Step 3: すべての確認を通す。**

Run: `uv run pytest -q` と `uv run --with playwright python dev/check_room.py`
Expected: pytest はすべて PASS（66件）。画面の確認はすべて OK。

- [ ] **Step 4: Commit**

```bash
git add -A rudinex/web docs README.md
git commit -m "docs: 部屋の画面 v2 に合わせて README と設計書を直し、古い部屋の絵を消す"
```
