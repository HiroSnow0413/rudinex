# モデルを足す 設計書

2026-11-27。docs/design-editors.md §8 の3つ目。

## 1. 目的

§8 の1行：「モデルを足す：OpenAI 互換の API につなぐ部品を1つ作る。OpenAI と、ローカル LLM（Ollama や LM Studio は OpenAI 互換の API を持っている）の両方に届く。」

方針（ユーザーの言葉）：「第一優先は、学習用というコンセプトです。学習用だけど、普通に開発にもいける」。将来は他社とローカル LLM も使いたい（メモ：rudinex-direction）。

今の作り：頭脳は Gemini だけ。`rudinex/brain.py` の `call_model` が google-genai で呼び、`{text, tool_calls, raw, usage, finish_reason}` を返す。会話の履歴は Rudinex 独自の形（user、assistant、tool）で持ち、送る直前に Gemini の形に変える（`to_contents`）。`agent.py` は頭脳を呼ぶだけで、どの会社のモデルかを知らない。

学習の狙い：

- エージェントの頭脳は取り替えられる。同じ Agent Loop、同じ道具、同じ履歴のまま、送る直前の「変換」だけが会社ごとに違う。
- ローカル LLM なら、料金がかからず、会話が PC の外に出ない。代わりに、賢さは PC の性能しだいで、道具をうまく使えない小さなモデルもある。それを、部屋の料金の数字と、AI の動きで比べられる。

この次の項目（ChatGPT の月額プランでログイン）は、この部品の上に作る。調べた結果は dev/out/research/reports/ChatGPT 月額プラン 接続方法.md（git の管理外）。

## 2. 目標・対象外・失敗とみなすもの

目標

- ［設定］で OpenAI の API キーを入れると、上の帯のモデルの選択に OpenAI のモデルが並び、選ぶとそのモデルで動く。
- ［設定］でローカル LLM の URL を入れて［つなぐ］を押すと、そのサーバーにあるモデルが並び、選ぶとそのモデルで動く。
- 会話の途中でモデルを替えても、続きから話せる（Gemini → OpenAI → ローカル、どの順でも）。
- 部屋と画面で、今どの会社のモデルで動いているかと、料金（ローカルは 0 円）が見える（§4）。
- サブエージェントの `model:` にも、OpenAI とローカルのモデルを書ける。

対象外

- ChatGPT の月額プランでのログイン（次の項目）。そのためのストリーム（`stream: true`）も次の項目で足す。
- Anthropic など、ほかの会社の API。
- OpenAI のモデルの一覧を API から取ること（決めた2つを並べる。Gemini と同じ）。
- 推論の強さ（reasoning effort）を選ぶこと。各モデルの既定のまま。
- AI に送った JSON そのものを画面で見せること（あとで足せる。§7）。

失敗とみなすもの

- API キーが画面や会話やログに出る。
- 会話の途中でモデルを替えると、エラーで止まる。
- ローカル LLM のサーバーが起動していないと、Rudinex が固まる、起動できない。
- OpenAI のモデルの料金が、Gemini の単価で計算される。ローカルの料金が「料金未設定」になる。

## 3. やり方の候補

### API の形

- **A. Responses API（`/v1/responses`）で作る（選ぶ）。** OpenAI の今の標準の形。Ollama（0.13.3 から）と LM Studio（0.3.29 から）も、この形と function 道具に対応している。ChatGPT の月額プランは、この形でしか使えない。次の項目をこの部品の上に作れる。
- B. Chat Completions（`/v1/chat/completions`）で作る。古くからある形で、対応しているサービスが一番多い（ほかの会社の「OpenAI 互換」の API など）。ただし ChatGPT の月額プランに届かず、次の項目で作り直しになる。
- A と B の両方：コードが倍になる。B しか持たないサービスが要るようになったら、そのときに足す。

### 呼び出し方

- **標準ライブラリ（`urllib.request` と `json`）で HTTP を直接送る（選ぶ）。** 送る JSON と返る JSON がそのままコードに見えるので、学ぶ人が「AI を呼ぶとは、この JSON を送ることだ」と読める。依存も増えない。
- openai の SDK を足す：細かいところを任せられるが、送る形が隠れる。依存が1つ増える。

### ファイル

`rudinex/brain_openai.py` を新しく作り、Responses API の呼び出しと、履歴の変換を置く。`brain.py` は今までどおり Gemini の呼び出しと、台本、モデル、料金を持ち、`call_model` がモデルの名前を見て、Gemini か OpenAI 形式かを振り分ける。agent.py は変えない。

## 4. 部屋と画面での見え方（先に決める）

### 上の帯のモデルの選択

会社ごとにまとめて並べる（`<optgroup>`）。

```
モデル [ gemini-3.8-flash        ▾]
         ── Gemini ──
         gemini-3.8-flash
         gemini-3.5-flash-lite
         ── OpenAI ──
         gpt-6.1-sol
         gpt-6-luna
         ── ローカル ──
         local/qwen3:8b
```

- Gemini と OpenAI のモデルは、いつも並べる。キーを入れていないモデルを選んで指示を送ると、「［設定］で OpenAI の API キーを入れてください」と出る（今の Gemini と同じ考え方）。
- ローカルのモデルは、［設定］でつないだときだけ並べる。名前の頭に `local/` を付ける（Ollama のモデル名と、Gemini や OpenAI のモデル名がぶつからないように）。

### 部屋

- ロボット（モデル）の札：「モデル」を「モデル：Gemini」「モデル：OpenAI」「モデル：ローカル」にする。モデルを替えると、札が替わる。
- ロボットを押したときの説明：今のモデルの下に、つなぎ先を1行足す。
  - 「つなぎ先：Gemini（Vertex AI）」「つなぎ先：Gemini（API キー）」
  - 「つなぎ先：OpenAI（Responses API、API キー）」
  - 「つなぎ先：ローカル LLM（http://127.0.0.1:11434/v1）。Rudinex は料金を数えません（0 円と出ます）。127.0.0.1 や localhost なら、会話は PC の外に出ません。」
- ステップごとの料金の表：今までどおり、行ごとにモデルの名前が出る。途中でモデルを替えると、行ごとに違うモデルが並ぶ。ローカルの行は ¥0.00。

### ［設定］

今の「AI へのつなぎ方」と「Gemini API キー」の区切りを、会社ごとに並べ直す。

```
┌ Gemini へのつなぎ方 ───────────────┐   （今の「AI へのつなぎ方」）
│ ○ Google Cloud にログイン（Vertex AI） │
│ ○ API キー（Gemini API）               │
└──────────────────────────────┘
┌ Gemini API キー ──────────────────┐   （今のまま）
┌ OpenAI API キー ──────────────────┐
│ 保存してあるキー：…abcd                │
│ [ここに貼り付ける        ] [保存して使う] │
│ キーは OpenAI のサイト（API keys）で作れます。│
│ 保存先は .env です。使った分だけ料金がかかります。│
└──────────────────────────────┘
┌ ローカル LLM ─────────────────────┐
│ [http://127.0.0.1:11434/v1  ] [つなぐ]   │
│ 3 個のモデルが見つかりました。           │
│ Ollama は …:11434/v1、LM Studio は …:1234/v1。│
│ モデルは先に Ollama などで入れておきます。 │
│ 小さいモデルは、道具をうまく使えないことがあります。│
└──────────────────────────────┘
```

- OpenAI のキーを保存すると「キーを保存しました。上の帯で OpenAI のモデルを選ぶと、このキーで動きます。」と出す。
- ［つなぐ］でつながらなければ「http://127.0.0.1:11434/v1 につながりません。Ollama や LM Studio が起動しているかを確かめてください。」と出し、保存しない。
- AI が動いている間は、キーと URL を変えられない（今の Gemini のキーと同じ）。

## 5. 決まり

### モデルの名前と会社

| 名前 | 会社 | 料金（100 万トークンあたりのドル。入力、キャッシュ、出力） |
|---|---|---|
| gemini-3.8-flash、gemini-3.5-flash-lite | Gemini | 今のまま |
| gpt-6.1-sol | OpenAI | 2.00、0.10、10.00 |
| gpt-6-luna | OpenAI | 0.10、0.01、0.50 |
| `local/` で始まる名前 | ローカル | 0（料金なし） |

- 会社は名前で決める：`local/` で始まればローカル、`gpt-` で始まれば OpenAI、ほかは Gemini。
- OpenAI の2つは、性能と料金の違うものを並べる（Gemini と同じ考え方）。料金は 2026-11-27 に、OpenAI の公式の料金ページ（Standard、272K トークン以下）をエージェントに読ませて得た値。人の目ではまだ確かめていない（公開前の確認の項目に足す）。
- 料金表のリンク（画面の「推定」）は、OpenAI なら公式の料金ページ、ローカルは出さない。

### 送る形（Responses API）

```
POST {つなぎ先}/responses
{
  "model": "gpt-6-luna",                ← ローカルは local/ を外した名前
  "instructions": "台本（基本ルール、AGENTS.md、スキルの一覧…）",
  "input": [ 履歴を変換したもの ],
  "tools": [ {"type": "function", "name": …, "description": …, "parameters": …}, … ],
  "store": false,                        ← OpenAI だけ
  "include": ["reasoning.encrypted_content"]  ← OpenAI だけ
}
```

- つなぎ先：OpenAI は `https://api.openai.com/v1`（`Authorization: Bearer <キー>`）。ローカルは［設定］の URL（キーは送らない）。
- ストリームは使わない（次の項目で足す）。待つのは、OpenAI は今の `TIMEOUT_SECONDS`（120 秒）まで、ローカルは 300 秒まで（ストリームなしで返事を書き終えるまで待つので、PC で動く遅いモデルには 120 秒では足りないことがある）。
- `store: false` にするのは、会話を OpenAI 側に残さないため。代わりに、AI が考えた中身（暗号化された推論）を `include` で受け取り、次の手番で送り返す。Gemini 3 の思考の署名を送り返しているのと同じ考え方。ローカルのサーバーには送らない（知らない項目で断られないように）。

### 返事の読み方

- `output` の中の `message` の文章をつないで `text` にする。
- `function_call` を `tool_calls` にする（`name`、`arguments` は JSON の文字列なので dict に直す、`call_id` を `id` に）。`arguments` が JSON として読めなければ `{}` にする（道具が「引数が足りません」と返し、AI が言い直せる）。
- `usage`：`input_tokens` を入力、`input_tokens_details.cached_tokens` をキャッシュ、`output_tokens_details.reasoning_tokens` を思考、`output_tokens` から思考を引いたものを出力にする（OpenAI の `output_tokens` は思考を含むため。今の料金の計算は、出力と思考を足して出力の単価を掛ける）。`usage` がなければ 0。
- `raw`：OpenAI のときは `{"model": モデル名, "output": output}` を持つ（次の手番で、推論ごと送り返すため）。ローカルのときは持たない（`None`。次の手番では文章と道具の呼び出しから作り直す）。
- `finish_reason`：`status` が `completed` でなければ、その `status`（と `incomplete_details.reason`）。

### 履歴の変換（会話の途中で替えても続けられるように）

| 履歴 | Responses API の `input` |
|---|---|
| `{"role": "user", "text"}` | `{"role": "user", "content": text}` |
| `{"role": "assistant", …}`、`raw` が OpenAI の返事で、送るモデルと同じ | `raw["output"]` の項目をそのまま並べる |
| `{"role": "assistant", …}`、それ以外（Gemini の返事、ローカル、別のモデルの返事） | 文章があれば `{"role": "assistant", "content": text}`、道具の呼び出しごとに `{"type": "function_call", "call_id", "name", "arguments": JSON}` |
| `{"role": "tool", …}` | `{"type": "function_call_output", "call_id", "output": result}` |

- `raw` がどの会社のものかは、型で見分ける。Gemini は `types.Content`、OpenAI は dict。推論の項目はモデルごとのものなので、OpenAI の返事は同じモデルに送るときだけそのまま送る（ローカルや別のモデルには、暗号化された推論を送らない）。Gemini の `to_contents` も、`raw` が `types.Content` のときだけそのまま送り、それ以外は文章と道具の呼び出しから作り直す（今は `raw` があれば必ずそのまま送っている）。
- Gemini の道具の呼び出しには `id` がないことがある。Responses API は `call_id` が要るので、変換のときに `call_1` のような名前を付け、続く道具の結果に、呼び出しと同じ順で同じ名前を付ける。

### 失敗の案内（画面に出す文）

| とき | 文 |
|---|---|
| OpenAI のキーがない | OpenAI の API キーがありません。画面の右上の［設定］で、OpenAI API キーを入れてください。 |
| 401 | OpenAI の API キーが正しくありません（401）。［設定］で入れ直してください。 |
| 429 | OpenAI の利用の上限に達したか、残高が足りません（429）。OpenAI のサイトで使用量と支払いを確かめてください。 |
| 404 | モデルが見つかりません（404）。ローカルなら、そのモデルが入っているかを確かめてください。 |
| ローカルにつながらない | ローカル LLM（URL）につながりません。Ollama や LM Studio が起動しているかを確かめてください。 |
| ほかの 4xx、5xx | 返ってきた `error.message` を付けて出す（例：ローカルのモデルが道具に対応していない）。 |
| 時間切れ、ネットにつながらない | 今の Gemini と同じ文。 |

### 保存（.env）

- `OPENAI_API_KEY`：今の Gemini のキーと同じ形の確かめ（英数字と `._-` の 10〜300 文字）。画面には末尾の4文字だけを出す。
- `RUDINEX_LOCAL_URL`：`http://` か `https://` で始まり、空白と制御文字がなく、200 文字以下。最後の `/` は外して持つ。
- ローカルのモデルの一覧は、［つなぐ］を押したときと、起動したときに `GET {URL}/models` で取り、`data[].id` に `local/` を付けて覚える。起動のときは2秒で諦め、つながらなくても起動は止めない（一覧が空になるだけ）。
- AI は、どれも変えられない（`.env` は workspace の外）。キーはサーバーの中だけで使い、`/state` にも知らせ（SSE）にも入れない。

## 6. ほかに変えるところ

- `rudinex/brain.py`：`MODELS`、`PRICES`、`PRICE_PAGES`（OpenAI の公式の料金ページの URL）、`maker(model)`、`available_models()`（ローカルのモデルを足す）、`call_model` の振り分け、`cost_usd`（ローカルは 0）、`to_contents`（`raw` の型を見る）。
- `rudinex/server.py`：`/settings` で `openai_key` と `local_url` を受け付ける。`/state` に、モデルごとの会社と、OpenAI のキーの末尾、ローカルの URL を入れる。起動のときにローカルのモデルを取る。
- `rudinex/web/index.html`：モデルの選択の `<optgroup>`、ロボットの札と説明、［設定］の区切り。
- `.env.example`、README（つなぎ方、ローカル LLM の始め方、料金、限界）、docs/design.md。
- メモ rudinex-release-checklist：OpenAI の料金の目視確認を足す。

## 7. 作る人に任せること

- `brain_openai.py` の関数の分け方と名前。
- ローカルのモデルの一覧を覚えておく場所（モジュールの変数か、Session か）。
- 画面の細かい文言と並べ方。
- あとで足すもの：AI に送った JSON を、ロボットの説明で見せる（会社ごとの形の違いが分かる教材になる）。

## 8. 確かめ方

pytest（先に書いて、失敗を見る）

- 偽の Responses API のサーバー（標準ライブラリの http.server をテストの中で立てる）を使う。
  - 送る形：`instructions`、`input`、`tools`。OpenAI だけ `store: false` と `include` と `Authorization`。ローカルは `local/` を外したモデル名で、キーを送らない。
  - 返事の読み方：文章、道具の呼び出し（`arguments` の JSON、読めないときは `{}`）、`usage` の分け方、`raw`。
  - 失敗：401、429、404、つながらない、時間切れ、`error.message` 付きの 400。
- 履歴の変換：Gemini の返事（`types.Content`）を Responses API の形に、OpenAI の `raw` をそのまま、`id` のない呼び出しに名前を付ける。Gemini 側は、OpenAI の `raw` が来ても作り直す。
- 振り分け：`maker()`、`available_models()`、`cost_usd`（OpenAI の単価、ローカルは 0）。
- サーバー：キーと URL の保存と確かめ、動いている間は 409、`/state` にキーが入らない、つながらない URL は保存しない。

部屋の確認（dev/check_room.py）

- モデルの選択が会社ごとにまとまっている。ローカルをつなぐと「ローカル」が増える。
- モデルを替えると、ロボットの札が「モデル：OpenAI」などに替わる。ロボットの説明につなぎ先が出る。
- ［設定］で OpenAI のキーを保存すると末尾4文字が出て、キーそのものはページに残らない。つながらない URL の案内が出る。

本物で確かめる

- Gemini：OpenAI の形の履歴（`call_` の名前の付いた道具の呼び出しと結果）を、本物の Gemini に送って続きが返る（会話の途中で替えたときの確認）。数円。
- OpenAI かローカル LLM：どちらか1つで、道具を使う指示を1回。§9 で決める。

## 9. 作る人の確認（2026-11-27）

設計書を読んだ作る人の問いに、Claude が次のように決めた。上の節に書き込んである。

1. OpenAI の返事（推論を含む）を送り返すのは、同じモデルに送るときだけ。`raw` にモデル名を入れて見分ける。agent.py は変えない。
2. AI が動かすコマンドには、今までどおり環境変数（API キーを含む）が渡る。承認したコマンドは `cat ../.env` で設定ファイルを読めるので、環境変数から外しても守りにならない。README の「コマンドの実行には限界があります」に、キーも読めることを書き足す。
3. ローカルは、返事を 300 秒まで待つ。
4. ローカル LLM の URL には、LAN の別の PC なども入れられる。画面は「自分の PC で動く」と書かず、「127.0.0.1 や localhost なら、会話は PC の外に出ません」と書く。
