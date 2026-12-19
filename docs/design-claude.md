# Claude（Anthropic）につなぐ 設計書

2026-12-19。ユーザーが承認（モデルは案1）。ユーザーの指示：「Claude の API キーから始めて」（AI へのつなぎ方を増やす相談のあと）。

## 1. 目的

大手3社のうち、Claude だけがつながらない。コーディングのエージェントでは Claude がいちばん使われている（Menlo Ventures 2025：企業のコーディングへの支出の約 54%）。Gemini、OpenAI、Claude の3社がそろうと、同じループ・同じ道具のまま、送る直前の形だけが会社ごとに違うことを、3つ並べて見せられる（[design-models.md](design-models.md) §1 の学習の狙い）。

## 2. 目標・対象外・失敗とみなすもの

目標

- ［設定］の「AI へのつなぎ方」に「Claude へのつなぎ方」を足す。Anthropic の API キーを貼って［保存して使う］を押すと、上の帯のモデルに Claude のモデルが2つ並び、選ぶとそのモデルで動く。
- 会話の途中でモデルを替えても続きから話せる（Gemini、OpenAI、Claude のどの順でも）。
- 料金とトークン数（キャッシュの読み・書きを含む）が、ほかの会社と同じ表に出る。
- サブエージェントの `model:` と検品役にも Claude を書ける。

対象外

- Claude の月額プラン（Pro、Max）でのログイン。Anthropic は 2026年2月に、月額プランのログインを他社のアプリで使うことを禁じた。
- `ant auth login`（ブラウザでのサインイン）。別のコマンドを入れる必要があるので、今回は API キーだけにする。
- Amazon Bedrock、Google Cloud（Vertex AI）経由の Claude。
- 返事を少しずつ受け取る形（ストリーミング）。返事の待ち時間が 120 秒を超えることが測って分かったら足す。

失敗とみなすもの

- 新しい依存を足すこと（CLAUDE.md の決まり）。
- キーが画面やログに出ること。
- Claude を選んだら、ほかの会社のモデルの動きが変わること。

## 3. 作り方の案

| 案 | よいところ | 困るところ |
|---|---|---|
| A. 公式の Python SDK（`anthropic`） | 型とエラーの扱いが SDK にある | 依存が増える（CLAUDE.md で禁止） |
| B. Anthropic の OpenAI 互換の口 | `brain_openai.py` をほぼそのまま使える | 思考の送り返し、キャッシュ、料金の数が取れない。Claude の本来の形を見せられない |
| **C. 標準の urllib で Messages API を呼ぶ（採用）** | 依存が増えない。`brain_openai.py` と同じ作りで、上から読める | 送る形とエラーの扱いを自分で書く |

C にする。`brain_openai.py` と同じく、標準の urllib で書く。

## 4. 作るもの

### 4.1 ファイル

- `rudinex/brain_anthropic.py`（新規）：履歴を Claude の形に変える `to_messages` と、呼ぶ `call_claude`。
- `rudinex/brain.py`：`MODELS` と `PRICES` に2つ足す。`maker()` は `claude-` で始まるモデルを `"anthropic"` にし、`call_model` が `brain_anthropic` に振り分ける。`price_page` に Claude の料金表を足す。
- `rudinex/server.py`：キーの保存（`ANTHROPIC_API_KEY`）と、末尾4文字の表示。
- `rudinex/web/index.html`：［設定］に「Claude へのつなぎ方」の欄。
- `README.md`、`README.ja.md`：つなぎ方の節に Claude を足す。

### 4.2 モデル（ユーザーに決めてもらう）

ほかの会社と同じく、性能と値段の違う2つを並べる。値段は 100 万トークンあたりのドル（入力、出力）。

| 組 | 上位 | 安い方 |
|---|---|---|
| **案1（おすすめ）** | `claude-opus-5-5`（$4 / $20） | `claude-haiku-5-5`（$0.10 / $0.50。入力が 10 万トークンを超えると $0.50 / $2.50） |
| 案2 | `claude-sonnet-5-5`（$2 / $10） | `claude-haiku-5-5` |

参考：`gpt-6.1-sol` は $2 / $10、`gemini-3.8-flash` は $0.75 / $3.75。案2 は OpenAI の上位と同じ値段になる。キャッシュの単価は、作るときに公式の料金表で確かめて `PRICES` に入れる。

### 4.3 送る中身

- 送り先：`https://api.anthropic.com/v1/messages`。見出しは `x-api-key`、`anthropic-version: 2026-10-21`。
- `system`：システムプロンプトをつないだ文。`tools`：Rudinex の道具の `parameters` を `input_schema` にして渡す。
- `max_tokens`：16000。
- 思考：`thinking: {"type": "adaptive"}`。Opus 5.5 と Haiku 5.5 は思考を切れない。深さは `output_config.effort` を `"medium"` にする（どちらも既定は medium だが、書いておく）。
- キャッシュ：いちばん上に `cache_control: {"type": "ephemeral"}` を付け、自動でキャッシュさせる（5分）。
- 思考の送り返し：Claude の思考は、それを作ったときの会話（システムプロンプト、道具、それより前の履歴）に結びついている。Rudinex は、指示ごとにシステムプロンプト（メモリ、TODO など）を作り直し、コンパクトで古い会話を要約に替える。そのたびに 400 にならないよう、`thinking.block_binding.prefix_mismatch_behavior: "drop_block"` を付ける（見出し `anthropic-beta: thinking-binding-controls-2026-08-01`）。合わなくなった思考は API が捨て、要求はそのまま通る。
- 断られたとき：Opus 5.5 には `fallbacks: "default"` を付ける（見出し `server-side-fallback-2026-07-01`）。安全の判定で断られると、API が同じ要求をほかのモデルで答え直す。Haiku 5.5 にはこの仕組みがないので、断られたら理由（`stop_details.category`）を画面に出す。

### 4.4 履歴の変換（`to_messages`）

- user：`{"role": "user", "content": 文}`。
- assistant：Claude の返事（`raw` に `content` がある）は、モデルが違っても、`content` をそのまま返す（思考とフォールバックの印を含む。読めないものは API が黙って捨てる）。ほかの会社の返事は、文と `tool_use` から作り直す。名前（id）のない呼び出しには、順に `toolu_1`、`toolu_2` と付ける。空の文と空白だけの文は送らない（Claude は受け付けない）。文も呼び出しもない返事（断られた、思考だけで上限に届いた）は、`raw` があっても送らない。
- tool：続いた結果を1つの user の発言にまとめ、`tool_result` を並べる（分けると、Claude は道具を同時に使わなくなる）。
- `raw` は `{"model", "content"}` の形で持つ。会話の保存には `raw` を入れない（今の決まり）。起動し直したあとは、文と呼び出し（`toolu_…` の名前を含む）から作り直す。

### 4.5 トークン数と料金

| Rudinex | Claude の `usage` |
|---|---|
| input | `input_tokens` + `cache_read_input_tokens` + `cache_creation_input_tokens` |
| cached | `cache_read_input_tokens` |
| written | `cache_creation_input_tokens`（入力の 1.25 倍） |
| output | `output_tokens`（思考を含む。Claude は思考の数を分けて返さない） |
| thoughts | 0 |

- 料金は今の `cost_usd` で計算する。Haiku 5.5 の「10 万トークンを超えると高くなる」は、OpenAI の `LONG_INPUT` と同じように、モデルごとに書ける形にする。
- 断られてほかのモデルが答えたときは、答えたモデル（返事の `model`）の単価で計算する。表にないモデルなら「料金未設定」と出す。断られた試みの分は数えない（返事の `usage` は答えた試みの分だけ）。

### 4.6 エラー

401（キーが違う）、429（上限・残高）、529（混んでいる）、500 番台、つながらない、120 秒で返事がない、を `brain_openai.py` と同じ形の案内にする。返事が `stop_reason: "refusal"` のときは、途中まで書いた文と呼び出しを捨て、「Claude が安全のため答えませんでした（理由：cyber など）」と出す。`max_tokens` で切れたときも、途中まで書いた文と呼び出しを捨てて「返事が長さの上限（16000 トークン、思考を含む）に届き、途中で切れました」と出す（2026-12-19 の最終レビューで変更。切れた呼び出しをそのまま動かすと、ファイルを半分だけ書くことがある）。

## 5. 確かめ方

- テスト（TDD）：`tests/test_brain_anthropic.py`。送る中身（見出し、`thinking`、`cache_control`、`input_schema`、`fallbacks` は Opus だけ）、履歴の変換（結果のまとめ、`raw` の素通し、名前の振り方、空の文）、`usage` の読み替えと料金（Haiku の長い入力を含む）、エラーの案内。`urlopen` を差し替えて、ネットにはつながない。
- 画面：`dev/check_room.py` に、［設定］の Claude の欄とキーの保存を足す。
- 本物の AI（キーが要る）：今の台本（`dev/out/live/todo_live.py` など）を Claude の2つのモデルで回し、Gemini・OpenAI と同じ数で並べて、この設計書に書く。モデルを途中で替える会話（Gemini → Claude → OpenAI）も1回通す。

## 6. 決めてほしいこと

1. モデルの組：案1（Opus 5.5 と Haiku 5.5）か、案2（Sonnet 5.5 と Haiku 5.5）か。
2. 本物の AI で測るために、Anthropic の API キーを［設定］に入れてもらう（作ったあと）。キーは Claude Console の API keys の画面（`https://platform.claude.com/settings/keys`、2026-12-19 に確かめた）で作れる。新しいアカウントに無料の枠はなく、最初に $5 から買う。
