# 応援（Stripe）の準備 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** リンクが空のまま、応援の画面、README、Sponsor ボタンを公開の日に備える。

**Architecture:** リンクは3か所の文字だけ。画面は今の `renderDonate` を直す。3か所の食い違いと、テスト用のリンクは、新しいテスト1つで見つける。

**Tech Stack:** 素の JS、Python 標準ライブラリ、pytest、Playwright（画面の確認）。

**Spec:** [design-support.md](design-support.md)

## Global Constraints

- 画面の文、会社名、URL は設計書 §3 のとおり。特定商取引法のリンクは `https://wonder-create.jp/legal/transactions/`。
- `rudinex/`、`README.md`、`.github/` に「寄付」「募金」「donat」（大文字小文字を問わない）を書かない。
- 住所、電話番号、メールアドレスを書かない。新しい依存は足さない。
- リンクはまだ空：`SUPPORT_URL = ""`、README は `[応援する（準備中）](#)`、`FUNDING.yml` は `custom:` だけ。

## Review Focus

- 3か所のうち1か所だけ書き換えた → テストが落ちる（Task 1）。
- Stripe のテスト用のリンク（`https://buy.stripe.com/test_…`）や `donate.stripe.com` を書いた → テストが落ちる（Task 1）。
- リンクを書いたのに、README のボタンの文が「準備中」のまま、会社の行が出ていない → テストが落ちる（Task 1）。
- リンクが空なのに、会社の行や特定商取引法のリンクが画面に出る → 出ない（Task 2）。
- 幅の狭い画面で、会社の行が枠からはみ出す → はみ出さない（Task 2）。

---

### Task 1: 3か所のリンクのテストと、README、Sponsor ボタン

**Files:** Create `tests/test_support.py`、`.github/FUNDING.yml`。Modify `README.md`（「応援」）、`rudinex/web/index.html`（定数の名前とコメントだけ）、`dev/check_room.py`（`DONATE_URL` と `#donate` の名前だけ）、`docs/design.md:90`、`docs/plan-mvp.md:390`、`docs/design-screen-polish.md:21,37`（「寄付」を「応援」に。ユーザーの言葉の引用は変えない）。

**Interfaces:** Produces：`SUPPORT_URL`（`let`）、`renderSupport()`、`#support-box`、`#support`。`tests/test_support.py` の `problems(html, readme, funding) -> list[str]`（食い違いの一覧。なければ空）。

- [ ] **Step 1: 失敗するテストを書く**
  - `test_today`：本物の3つのファイルで `problems(...) == []`。
  - `test_words`：`rudinex/` の `.py` と `.html`、`README.md`、`.github/FUNDING.yml` に、禁じた語がない。
  - `test_published`：リンク入りの3つの文（`https://buy.stripe.com/abc123`、会社の行あり）で `problems(...) == []`。
  - `test_mistakes`（parametrize）：1か所だけ空、3か所が違う、`test_` のリンク、`donate.stripe.com`、`http://`、README が「準備中」のまま、README の会社の行がコメントの中、のそれぞれで `problems(...)` が空でない。
- [ ] **Step 2: 落ちるのを見る**：`uv run pytest tests/test_support.py -q` → `test_today` と `test_words` が落ちる。
- [ ] **Step 3: README、FUNDING.yml、名前を直す**
- [ ] **Step 4: 通るのを見る**：同じコマンドで全部通る。
- [ ] **Step 5: コミット** `feat: 応援のリンクを書く3か所をそろえ、食い違いをテストで見つける`

### Task 2: 設定の応援の欄

**Files:** Modify `rudinex/web/index.html`（`fieldset` の文、`renderSupport`）、`dev/check_room.py`（`check_support`）。

**Interfaces:** Consumes：Task 1 の名前。Produces：`#support-seller`（会社の行。リンクがあるときだけ）。

- [ ] **Step 1: 画面の確認を書く**：空のとき、`#support` は押せず、`#support-seller` がなく、文「応援しなくても、使える機能は変わりません」がある。`SUPPORT_URL` を入れて開き直すと、`#support` と `#support-seller a` が新しいタブで開くリンク（`noopener`）で、`#support-seller` に「株式会社 WONDER CREATE が Stripe で受け付けます」。幅 400px でも `#support-seller` がダイアログの中に収まる。
- [ ] **Step 2: 落ちるのを見る**：`uv run --with playwright==1.61.0 python dev/check_room.py support < /dev/null` → FAIL。
- [ ] **Step 3: 実装する**（`renderSupport` の中で、リンクがあるときだけ会社の行を作る）
- [ ] **Step 4: 通るのを見る**：`support` と `settings_tabs` が OK。
- [ ] **Step 5: コミット** `feat: 設定の応援の欄に、受け付ける会社と特定商取引法の表記を出す`

最後に `uv run pytest -q` と画面の確認を全部流し、レビューを受けて push する。
