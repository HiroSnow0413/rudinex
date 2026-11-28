# 画面を使いやすくする Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 設定と編集画面のボタンを右上の帯に固定し、文の欄に大きくするボタンを付け、部屋の説明をポップアップで大きく見せ、設定をタブに分けて応援のボタンを置き、ロゴをタブのアイコンと左上に出す。

**Architecture:** ほぼすべて `rudinex/web/index.html`（CSS、HTML、JS が1つのファイル）の変更。説明のポップアップは、今の `#inspector` の要素そのものを `<dialog>` の中へ移し、閉じたら下の欄へ戻す（描く関数は1つのまま）。ロゴは選ばれた候補から PNG を作って `rudinex/web/img/logo.png` に置き、サーバーは今の `/img/` の配り方で配る。

**Tech Stack:** vanilla JS、CSS（sticky、`<dialog>`）、Playwright（dev/check_room.py）、pytest、Pillow（ロゴを作るときだけ `uv run --with pillow`。依存には足さない）。

**Spec:** docs/design-screen-polish.md

## Global Constraints

- 画面の文とコメントは日本語。ボタンの文は設計書のとおり：［保存］［閉じる］［消す］［大きく見る］［応援する（Stripe）］／準備中は［応援する（準備中）］、タブは「全般」「AI へのつなぎ方」「上限」。
- 新しい依存は足さない（Pillow はロゴの PNG を作るときに使い捨てで使う）。
- 応援の URL は `index.html` の `const DONATE_URL = ""`（空なら押せない）と README の1か所だけ。応援は任意で、開くたびのお願いや機能の制限はしない。
- ポップアップが開くのは、人が部屋の物か［大きく見る］を押したときだけ。プログラムの `select(id)` は開かない。
- 部屋の大きさは変えない。下の説明の欄は残す。
- テストは `uv run pytest`（今 500 件）。部屋の確認は `uv run --with playwright==1.61.0 python dev/check_room.py`（今 70 個。出力はファイルに書いて OK/NG を数える。`file_written_diff` はまれにゆらぐ）。
- main に直接コミットする。コミットの最後に `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。

## Review Focus

1. 説明のポップアップの中のボタン（「スキルを編集する」「上限を変える」など）を押す：ポップアップを閉じてから編集画面や設定を開き、2つが重ならない。（Task 5 の確認）
2. ポップアップを開いたまま、AI が動いて知らせが届く：中身（Context の束、料金の表、柵の記録）が書き換わり、閉じたあとの下の欄も同じ中身。（Task 5 の確認）
3. 狭い画面（幅 760px 以下、`check_narrow`）：帯のボタン、タブ、ポップアップがはみ出さない。（Task 2、3、5 の確認で 760px でも見る）
4. 欄の右下をつまんで引っぱったあとに、大きくするボタンを押す：ボタンの大きさに切り替わる（引っぱった高さが残らない）。（Task 4 の確認）
5. 設定を「上限」のタブで閉じたあと、右上の［設定］で開く：「全般」で開く。（Task 3 の確認）

---

### Task 1: ロゴとタブのアイコン

**Files:**
- Create: `rudinex/web/img/logo.png`（128×128、角の外は透明）
- Create（git の管理外）: `dev/out/logo/make_logo.py`
- Modify: `rudinex/web/index.html`（`<head>` に `<link rel="icon" href="/img/logo.png">`、左上の名前の左に `<img class="logo" src="/img/logo.png" alt="">`）
- Modify: `rudinex/server.py`（`CALLBACK_PAGE` に同じ `<link rel="icon">`）
- Test: `tests/test_server.py`、`dev/check_room.py`

**Interfaces:**
- Produces: `/img/logo.png`（Task 6 の README は参照しない）。

- [ ] **Step 1: 失敗するテストを書く**
  - `test_logo_is_served`：`GET /img/logo.png`（合言葉なし）→ 200、`Content-Type: image/png`、本文が `\x89PNG` で始まる。
  - `test_callback_page_has_icon`：`/auth/callback?state=x` の HTML に `<link rel="icon" href="/img/logo.png">`。
  - 部屋の確認 `check_logo`：`link[rel=icon]` の `href` が `/img/logo.png`、左上の `img.logo` が読み込めている（`naturalWidth > 0`）。
- [ ] **Step 2:** `uv run pytest tests/test_server.py -q -k "logo or icon"` → 2件 FAIL。`check_logo` → NG。
- [ ] **Step 3: ロゴを作る**：`make_logo.py` が `dev/out/logo/logo_candidates.png` の左上の区画（x, y < 512）から、紺のバッジの外枠を明るさで見つけて正方形に切り出す。四隅のクリーム色を、角からの塗りつぶし（近い色の許し）で透明にし、128×128 に縮めて（LANCZOS）`rudinex/web/img/logo.png` に保存する。出来上がりを Read で目で確かめる（32px に縮めた見え方も）。
- [ ] **Step 4: 実装**：`<link>` と左上の `<img class="logo">`（高さは名前の文字と同じくらい、`image-rendering: auto`）。
- [ ] **Step 5:** pytest PASS、`check_logo` OK、`check_header_one_row` OK（上の帯が1段のまま）。
- [ ] **Step 6: コミット** `feat: Rudinex のロゴを作り、タブのアイコンと左上に出す`

---

### Task 2: 見出しの帯に［保存］［閉じる］を固定する（設定と編集画面）

**Files:**
- Modify: `rudinex/web/index.html`（設定と編集画面の HTML、CSS）
- Modify: `dev/check_room.py`

**Interfaces:**
- Produces: CSS の `.dlg-head`（sticky の帯）。帯の中に、設定は `h2#settings-title`、`#settings-msg`、`button[value=close]`（`<form method="dialog">` の中）。編集画面は `h2#editor-title`、`#editor-lead`、`#ed-msg`、`#ed-save`、`#ed-close`。`#ed-delete` は `#editor-form` のいちばん下。Task 3 はこの帯の中にタブを足し、Task 5 は同じ `.dlg-head` を使う。

- [ ] **Step 1: 失敗する部屋の確認を書く**
  - `check_dialog_head_stays`：スキルの編集画面を開き、本文を長くして（100行）`#editor-form` をいちばん下までスクロールしても、`#ed-save` と `#ed-close` が見えていて、ダイアログの上から 120px 以内にある。［保存］の結果の文 `#ed-msg` も帯の中（上から 120px 以内）。設定を開き、ダイアログをいちばん下までスクロールしても、［閉じる］が見えていて上から 80px 以内。幅 760px でも同じ。
  - 今ある `check_limits_in_settings` の「結果の文がダイアログの下にある」ことを見ている所（`#settings-msg` の bounding_box）を「帯の中にある」に直す。
- [ ] **Step 2:** → NG
- [ ] **Step 3: 実装**：今の `.close-row` と `.msg-line` を、ダイアログの頭の `.dlg-head` に移す（`position: sticky; top: <ダイアログの上の余白をマイナス>`、背景あり、下に線）。設定の［閉じる］は `<form method="dialog">` の中のまま。編集画面の［消す］は、中身の最後に置く（`.close-row` の代わりの `p.delete-row`）。
- [ ] **Step 4:** 部屋の確認を全部動かす → すべて OK（`#ed-save` などの id は変えていないので、今の確認はそのまま通る）。
- [ ] **Step 5: コミット** `feat: 設定と編集画面の［保存］［閉じる］を、上の帯に固定する`

---

### Task 3: 設定のタブと応援のボタン

**Files:**
- Modify: `rudinex/web/index.html`
- Modify: `dev/check_room.py`（設定を開く確認は、タブを選ぶ小さな関数 `open_settings(r, tab)` を通す）

**Interfaces:**
- Consumes: Task 2 の `.dlg-head`。
- Produces: タブのボタン `button[role=tab][data-tab=general|connect|limits]`、中身 `div[role=tabpanel]#tab-general|#tab-connect|#tab-limits`、JS の `showSettings(tab = "general")`（設定を開いてタブを選ぶ。右上の［設定］と `openLimits` はこれを使う）、`const DONATE_URL = ""`、応援の部品 `#donate`。

- [ ] **Step 1: 失敗する部屋の確認を書く**
  - `check_settings_tabs`：［設定］で開くと「全般」が `aria-selected=true` で、`#lang` と `#confirm-write` と `#donate` が見え、`#api-key` は見えない。「AI へのつなぎ方」を押すと `#api-key` と `#openai-key` が見え、`#lang` は見えない。右矢印キーで次のタブに移る。「上限」で閉じてから［設定］で開くと「全般」（Review Focus 5）。部屋の「上限を変える」（`openLimits`）で開くと「上限」で、`#limit-max_steps` にフォーカス。
  - `check_donate`：`DONATE_URL` が空のとき、`#donate` は押せないボタンで文が「応援する（準備中）」。`DONATE_URL` に `https://example.com/donate` を入れて設定を開き直すと、`#donate` が `a`（`href` がその URL、`target=_blank`、`rel` に `noopener`）で文が「応援する（Stripe）」。「Rudinex は無料で使えます」の文がある。
  - 今ある設定の確認（`settings_api_key`、`settings_openai_key`、`settings_chatgpt_*`、`limits_in_settings`、`currency_follows_lang`、`confirm_write_in_settings` など）を `open_settings(r, tab)` に直す。
- [ ] **Step 2:** → NG
- [ ] **Step 3: 実装**
  - タブの帯（`role=tablist`）を `.dlg-head` の中に置く。中身は §4 の表のとおり、今の fieldset をタブごとの `div` に移す。
  - 「全般」に「Rudinex を応援する」の fieldset：文「Rudinex は無料で使えます。開発と保守にはお金がかかります。気に入ったら、Stripe から応援してもらえるとうれしいです。」と `#donate`。`DONATE_URL` のそばに、Stripe の Payment Link を作ったらここと README に書く、とコメント。
  - 矢印キー（左右）でタブを移り、選んだタブのボタンにフォーカス。
- [ ] **Step 4:** 部屋の確認を全部動かす → すべて OK。
- [ ] **Step 5: コミット** `feat: 設定をタブに分け、全般のタブに応援のボタンを置く`

---

### Task 4: 文の欄を大きくするボタン

**Files:**
- Modify: `rudinex/web/index.html`
- Modify: `dev/check_room.py`

**Interfaces:**
- Produces: JS の `addGrow(textarea: HTMLTextAreaElement)`（欄を `span.grow-wrap` で包み、右下の内側に `button.grow` を置く。押すと欄に `big` クラスを付け外しし、欄の `style.height` を消す）。対象：`#input`、`#ed-desc`、`#ed-params`、`#ed-body`。

- [ ] **Step 1: 失敗する部屋の確認を書く** `check_grow_button`
  - チャットの入力欄：`#input` のそばの `button.grow` の `aria-label` が「大きくする」。押すと `#input` の高さが 200px より大きくなり、`aria-label` が「元の大きさに戻す」。送信ボタン `#send` が見えたまま。もう一度押すと 100px より小さく戻る。
  - スキルの編集画面の本文：押すと `#ed-body` の高さが画面の高さの 60% より大きくなる。`#ed-body` の `style.height` を 300px にしてから押すと、`big` の高さになり `style.height` が空（Review Focus 4）。
- [ ] **Step 2:** → NG
- [ ] **Step 3: 実装**：CSS は `.grow-wrap { position: relative; display: grid; }`、`button.grow` は右下の内側（欄のスクロールの棒と重ならないよう少し内側）。`#input.big { height: 45vh }`、`.editor-form textarea.big { height: 70vh }`。チャットの入力欄の `resize: none` はそのまま、編集画面の欄は `resize: vertical`。
- [ ] **Step 4:** 部屋の確認を全部動かす → すべて OK。
- [ ] **Step 5: コミット** `feat: 文の欄の右下に、大きくするボタンを付ける`

---

### Task 5: 説明のポップアップ

**Files:**
- Modify: `rudinex/web/index.html`
- Modify: `dev/check_room.py`

**Interfaces:**
- Consumes: Task 2 の `.dlg-head` の見た目。
- Produces: `<dialog id="part-dialog">`、JS の `openPart(id)`（選んでポップアップを開く。部屋の物の `onclick` と［大きく見る］が呼ぶ）、`closePart()`（開いていれば閉じる）。`select(id)` は今のまま（選んで下の欄に描くだけ）。

- [ ] **Step 1: 失敗する部屋の確認を書く** `check_part_popup`
  - 起動したあと `#part-dialog` は開いていない。
  - 柵の部品（`button.part[aria-label^="Guardrails"]`）を押す → `#part-dialog` が開き、`#inspector` が `#part-dialog` の中にあり「柵がしていること」が見える。帯に［閉じる］があり、中身をスクロールしても上に残る。
  - 開いたまま `guard_found` を流す → ポップアップの中の記録が増える（Review Focus 2）。
  - Esc で閉じる → `#inspector` が `.left` の中に戻り、柵の説明が出ている。下の欄の［大きく見る］を押す → また開く。［閉じる］で閉じる。
  - 開いたまま `approval_request` を流す → 閉じる。
  - 道具箱を押して開き、中の［道具を編集する］を押す → ポップアップは閉じ、編集画面が開いている（Review Focus 1）。
  - 暗いところ（ダイアログの外）を押す → 閉じる。幅 760px でも、ポップアップが画面に収まる。
- [ ] **Step 2:** → NG
- [ ] **Step 3: 実装**
  - `renderInspector` の頭を、`h2` と右上のボタンの帯（`.dlg-head`）にする。ボタンは、`#inspector` が `#part-dialog` の中なら［閉じる］（`closePart`）、下の欄なら［大きく見る］（`openPart(S.selected)`）。
  - `openPart(id)`：`select(id)` してから `#inspector` を `#part-dialog` に移し、`showModal()`、もう一度描く。`#part-dialog` の `close` の知らせで `#inspector` を `.left` に戻して描き直す。ダイアログそのものを押したら（`e.target === dialog`）閉じる。
  - `openEditor`、右上の［設定］、`openLimits` の頭で `closePart()`。`approval_request` の知らせでも `closePart()`。
  - ポップアップの大きさ：幅 `min(56rem, calc(100vw - 32px))`、高さは画面の 85% まで、中身はスクロール。
- [ ] **Step 4:** 部屋の確認を全部動かす → すべて OK。
- [ ] **Step 5: コミット** `feat: 部屋の物の説明を、画面を暗くしたポップアップで大きく見せる`

---

### Task 6: 説明と、全体の確かめ

**Files:**
- Modify: `README.md`（「部屋の見方」か「使い方」に、物を押すとポップアップで開き、閉じると下の欄に残ること。設定のタブ。文の欄の大きくするボタン。「寄付」の節を「応援」として、設定の［応援する］と同じリンクであること）

- [ ] **Step 1: README を書く**。stop-ai-slop-jp の check.sh で監査する。
- [ ] **Step 2:** `uv run pytest -q` → PASS。部屋の確認を全部 → すべて OK（予定 76 個）。
- [ ] **Step 3: コミット** `docs: 説明のポップアップ、設定のタブ、応援のボタンを README に書く`

---

### Task 7: Context の絵を資料の束にする（ユーザーの追加の要望、設計書 §9）

**Files:**
- Create: `rudinex/web/img/room/papers_1.png`〜`papers_4.png`（`dev/out/papers/make_papers.py` で、緑の背景を抜いて切り分けた絵。同じ幅 293px、同じ底の線）
- Modify: `rudinex/web/index.html`（`#papers` を `img` にし、`data-stage` と絵を替える。`.papers.glow` は `filter: drop-shadow`）
- Modify: `dev/check_room.py`

**Interfaces:**
- Produces: `paperStage(tokens: number) -> 0|1|2|3|4`（設計書 §9 の表）。`setPapers(tokens)` は数えながら `data-stage` と `src` を替える。

- [ ] **Step 1: 失敗する部屋の確認を書く** `check_papers_stack`：`setPapers(0)` → `#papers` が見えない。`setPapers(2000)` → `data-stage=1` で `src` が `papers_1.png`。`setPapers(50000)` → `data-stage=4`。束4の高さが束1より高い。束の底が机の上（今の `.papers` の bottom と同じ位置）。今ある確認のうち `#papers` の高さを見ているもの（束が増えていくこと）は、`data-stage` が増えることを見る形に直す。
- [ ] **Step 2:** → NG
- [ ] **Step 3: 実装**：`#papers` は `<img class="papers" id="papers" alt="">`。幅は今の `.papers` と同じ 7.4%、高さは絵の比のまま。束が 0 のときは `hidden`。
- [ ] **Step 4:** 部屋の確認を全部動かす → すべて OK。
- [ ] **Step 5: コミット** `feat: Context の絵を、厚さが4段階で変わる資料の束にする`
