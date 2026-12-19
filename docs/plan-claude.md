# Claude（Anthropic）につなぐ 計画

**Spec:** [design-claude.md](design-claude.md)（2026-12-19 承認。モデルは案1：`claude-opus-5-5` と `claude-haiku-5-5`）。main に直接コミットする。TDD。

## 決まっている値（2026-12-19 に公式の料金表で確かめた）

- `PRICES`：`claude-opus-5-5` = (4.00, 0.20, 20.00)、`claude-haiku-5-5` = (0.10, 0.01, 0.50)。キャッシュの書き込みは入力の 1.25 倍（今の `CACHE_WRITE`）。
- Haiku 5.5 は、入力（キャッシュの読み書きを含む）が 10 万トークンを超えた呼び出しだけ、入力・キャッシュ・出力のすべてが 5 倍。
- 料金表：`https://platform.claude.com/docs/en/about-claude/pricing`。キーを作る画面：`https://platform.claude.com/settings/keys`。新しいアカウントに無料の枠はなく、最初に $5 から買う。

## 気を付けて見るところ

1. Gemini の返事（`id` のない呼び出し）のあとに Claude を選ぶ → `toolu_1`… が付き、結果にも同じ順で同じ名前が付く。続いた結果は1つの user の発言にまとまる。
2. 中身のない assistant（文も呼び出しもない。断られた返事など）→ 送らない（Claude は空の content を 400 にする）。
3. Claude の返事が入った履歴を Gemini・OpenAI に送る → 作り直す（`raw` をそのまま送らない）。
4. 断られた（`refusal`）→ 途中まで書いた文と呼び出しは捨て、理由のカテゴリを `finish_reason` に入れる。`stop_details` が null でも落ちない。
5. キーが、エラーの案内、`/state`、テストの出力に出ない。

## Task 1：`rudinex/brain_anthropic.py`（`tests/test_brain_anthropic.py`）

- `to_messages(history) -> list[dict]`、`call_claude(system, history, tools, model) -> dict`（返り値は `brain.call_model` と同じ形）。
- 送る中身・見出し・`usage` の読み替え・エラーの案内は設計書 §4.3〜4.6 のとおり。偽のサーバーは `test_brain_openai.Fake` を使う。
- テスト：送る中身（Opus だけ `fallbacks` と見出し）、履歴の変換（上の 1〜3）、`usage`、`refusal`、`max_tokens`、HTTP のエラー（401、429、529、本文が JSON でない）、キーがないとき。

## Task 2：`rudinex/brain.py`、`rudinex/safety.py`、`rudinex/agent.py`

- `MODELS` と `PRICES` に2つ。`maker()` は `claude-` で始まれば `"anthropic"`。`call_model` が振り分ける。`price_page` と `PRICE_PAGES["anthropic"]`。`anthropic_key_hint()`。
- `LONG_INPUT` をモデルの会社ごとの表にする：OpenAI は (272_000, 2, 1.5)、Haiku 5.5 は (100_000, 5, 5)。
- `safety.SECRET_ENV` に `ANTHROPIC_API_KEY`（コマンドに渡さない、結果から伏せる）。
- `agent._usage_event` は、返事に `model`（断られてほかのモデルが答えたとき）があれば、その単価で計算する。
- テスト：`tests/test_brain.py`（maker、料金、長い入力、price_page）、`tests/test_safety.py`、`tests/test_agent.py`。

## Task 3：`rudinex/server.py`（`tests/test_server.py`）

- `/settings` の `anthropic_key`：形を見て `.env` の `ANTHROPIC_API_KEY` に保存、動いている間は 409。`ENV_FIRST` に足す。`/state` の `auth.anthropic_key_hint`（末尾4文字）。

## Task 4：画面（`rudinex/web/index.html`、`dev/check_room.py`）

- ［設定］の「AI へのつなぎ方」に「Claude へのつなぎ方」の欄（キーの欄、［保存して使う］、キーを作る画面へのリンク、保存先は .env）。
- 上の帯に「Claude（API キー）」のまとまり。モデルの札は「Claude」、つなぎ方の説明は「Claude（Messages API、API キー）」。
- 確認：`check_claude_key`（キーを保存すると末尾4文字が出て、帯に Claude の2つが並ぶ）。

## Task 5：README と仕上げ

- `README.md` / `README.ja.md`：つなぎ方の節と料金表に Claude。全部のテストと部屋の確認。commit と push。

## Task 6：本物の AI（ユーザーが［設定］でキーを入れたあと）

- 今の台本を Claude の2つで回し、Gemini・OpenAI と同じ数で並べる。モデルを途中で替える会話（Gemini → Claude → OpenAI）を1回通す。結果を設計書に書く。
