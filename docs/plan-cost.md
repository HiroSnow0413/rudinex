# GPT の推定料金と「推定」の札 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** GPT の推定料金にキャッシュの書き込みと長い入力を入れ、上の帯の「推定」を札にする。

**Architecture:** `brain_openai` が `usage.written` を返し、`brain.cost_usd` が計算する。画面は `#price-link` に `chip` の組を付け、表に列を1つ足すだけ。

**Tech Stack:** Python 標準ライブラリ、素の JS と CSS、pytest、Playwright（画面の確認）。

**Spec:** [design-cost.md](design-cost.md)

## Global Constraints

- 書き込みは 1.25 倍、長い入力は 272,000 トークン**超**で入力とキャッシュが 2 倍、出力が 1.5 倍、その回の全部。OpenAI のモデルだけ。
- 札は黄色の地（`--yellow`）に紺の字（`--ink`）。「Manage usage」は札にしない。
- 新しい依存は足さない。画面の文とコメントは日本語。

## Review Focus

- ちょうど 272,000 トークン → 高くならない（Task 1）。
- Gemini で 272K を超えた → 高くならない（Task 1）。
- 前に保存した会話の `usage`（`written` がない） → 表に 0 と出て、金額は前のまま（Task 2）。
- プランと API キーのモデルを切り替えた → 札とリンクが、そのたびに替わる（Task 2）。
- 幅 1280px の画面 → 札にしたことで、上の帯の段が増えない（Task 2）。

### Task 1: 料金の計算

**Files:** Modify `rudinex/brain.py`（`cost_usd`、定数 `CACHE_WRITE = 1.25`、`LONG_INPUT = 272_000`、`PRICES` の上のコメント）、`rudinex/brain_openai.py`（`usage["written"]`）。Test `tests/test_brain.py`、`tests/test_brain_openai.py`。

- [ ] **Step 1: 失敗するテスト**：`cost_usd({"input": 12_000, "cached": 4_000, "written": 7_000, "output": 0, "thoughts": 0}, "gpt-6.1-sol")` が 0.0199。272,001 トークンで2倍と1.5倍、272,000 ではならない。Gemini は 300,000 でもならない。`written` と `cached` の和が `input` より多くても、ふつうの入力は 0。`call_openai` の `usage` に `written`。
- [ ] **Step 2: 落ちるのを見る** → **Step 3: 実装** → **Step 4: 通るのを見る**：`uv run pytest tests/test_brain.py tests/test_brain_openai.py -q`
- [ ] **Step 5: コミット** `fix: GPT の推定料金に、キャッシュの書き込みと長い入力の単価を入れる`

### Task 2: 「推定」の札と、表の列

**Files:** Modify `rudinex/web/index.html`（`.chip`、`updatePriceLink`、表の列）、`dev/check_room.py`（`check_price_chip`、`check_chatgpt` の中の札でないこと）、`README.md`（「料金について」）。

- [ ] **Step 1: 画面の確認を書く**：`#price-link` が `chip` の組を持ち、地が透明でなく、角が丸く、料金表のリンク。幅 1280px で、札の組を外したときと上の帯の高さが同じ。表に「うち書き込み」の列があり、`written` のない行は 0。プランのとき `chip` がない。
- [ ] **Step 2: 落ちるのを見る** → **Step 3: 実装** → **Step 4: 通るのを見る**
- [ ] **Step 5: コミット** `feat: 金額の横の「推定」を札にし、料金の表にキャッシュの書き込みを出す`

最後に `uv run pytest -q` と画面の確認を全部流し、レビューを受けて push する。
