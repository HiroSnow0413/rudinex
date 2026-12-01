# ChatGPT の月額プランでログイン 設計書

2026-11-28。本格化の5つ目（上限 → モデル → ガードレール → **ChatGPT の月額プラン** → 会話を残す・縮める → 好きなフォルダ → MCP）。

## 1. 目的

ユーザーの言葉：「今のエージェントの脳みそとしては ADC 認証と API キーっていうのがあるんですけど、なんか月額プランの、やつを使って入れたら利用できたらすごく嬉しいなと思ってます。」

Gemini や OpenAI の API キーでは、1回の指示ごとに1〜6円かかる。自分の開発に Rudinex を使うとき、従量課金を気にせず、払っている ChatGPT の月額プラン（Plus）の枠で頭脳を動かしたい。授業より、作る人自身が使うための機能。

使うのは OpenAI の「Sign in with ChatGPT」の、オープンソースで手元で動くアプリ向けの枠。申請も審査も要らない（調査報告：dev/out/research/reports/ChatGPT 月額プラン 接続方法.md、git の管理外）。

学習の狙い（副）：エージェントがどうやって頭脳にログインするのか（ブラウザでログイン → 127.0.0.1 に戻る → 合言葉と引き換えにトークン → 1時間ごとに更新）を、`rudinex/chatgpt.py` のコメントと README で読める。

## 2. 本物で確かめたこと（2026-11-28）

ユーザーの ChatGPT アカウント（Plus）で一度ログインし、使い捨てのスクリプト（dev/out/live/chatgpt_spike.py）で確かめた。

| 確かめたこと | 結果 |
|---|---|
| 日本から使えるか | 使える。`/v1/responses` が 200 を返した |
| 戻りの項目 | `code`、`state`、`scope`、`iss`（`https://auth.openai.com`）、`client_id`（`oaiapp_` で始まる32文字） |
| トークンの交換 | 200。返る項目は `access_token`（JWT、約2100文字）、`refresh_token`（`rt.` で始まる約200文字）、`id_token`、`scope`、`expires_in`（3600）、`token_type`、`earliest_refresh_at` |
| scope | `chatgpt.tokens.use.direct` を含む |
| ID トークン | `iss` は `https://auth.openai.com`、`aud` は発行された client_id、`nonce` が一致、`email` あり |
| `/v1/models` | `{"models": [{"slug", "display_name", "visibility"}, …]}`。`visibility: "list"` が10個（gpt-6.2-sol、gpt-6.2-astra、gpt-6.1-terra、gpt-6.1-sol、gpt-6-astra、gpt-6-sol、gpt-6-luna、gpt-5.6-sol、gpt-5.6-terra、gpt-5.6-luna）、`"hide"` が2個 |
| 平らに並べた function 道具 | 通る |
| namespace に包んだ道具 | 通る。返る `function_call` は `name: "get_time"`（前に何も付かない）と `namespace: "rudinex"` |
| 道具の結果を返して続ける | 通る（返ってきた項目をそのまま送り返し、`function_call_output` を足した） |
| `include: ["reasoning.encrypted_content"]` | 断られない |
| usage | `response.completed` の `usage` に、`input_tokens`、`input_tokens_details.cached_tokens`、`output_tokens`、`output_tokens_details.reasoning_tokens` が入る |
| ストリームの知らせ | `response.created` … `response.output_item.done`、`response.metadata`、`response.completed` |
| トークンの更新 | 200。リフレッシュトークンは毎回入れ替わる |

トークンは `~/.config/rudinex/chatgpt.json`（0600）に残してある。

## 3. 目標・対象外・失敗とみなすもの

目標

- ［設定］で、OpenAI へのつなぎ方を「API キー」と「ChatGPT にログイン」から選べる（Gemini の「Vertex AI」と「API キー」と同じ並び）。
- ［Continue with ChatGPT］を押すと、ブラウザの新しいタブで ChatGPT のログインと同意の画面が開く。終わると Rudinex に戻り、そのまま ChatGPT のプランで動かせる。
- ChatGPT のときは、モデルの帯の OpenAI の欄に、そのアカウントで使えるモデルが並ぶ。
- ChatGPT のプランで動いた分は、料金の欄に「プラン」と出し、円の合計に足さない。
- プランの上限に達したなど、OpenAI が返す理由を、日本語の案内と ChatGPT の使用量の画面へのリンクで見せる。
- トークンは Rudinex のフォルダ（Dropbox の中）にも .env にも置かず、`~/.config/rudinex/` に本人だけが読める形で置く。画面（ブラウザ）にも渡さない。
- トークンは柵で伏せる。AI にも画面にも出ない。
- ログアウトできる。ChatGPT 側の接続を切る方法も、画面と README に書く。

対象外

- ChatGPT のプランで動かせる、ほかのツール向けの窓口（OpenAI と同じ形の API を Rudinex のサーバーに作ること）。規約（SIWC Terms §3.1「Connected application only」）で禁じられている。
- Anthropic と Google の月額プランでのログイン。どちらも規約で禁じられている。
- Codex CLI や Codex app-server を裏で呼ぶこと。Rudinex の Agent Loop が脇役になる。
- プランの残りの量を出すこと。残りを返す API がない。
- 1つの PC で複数の ChatGPT アカウントを切り替えること。
- ストリームの文字を、届いたそばから画面に出すこと。今の Gemini と API キーの OpenAI と同じく、返事がそろってから出す。
- 推論の強さ（`reasoning.effort`）を選ぶ欄。
- ID トークンの署名を、OpenAI の公開鍵で確かめること（§6 の「ID トークン」）。

失敗とみなすもの

- トークンが画面、ログ、.env、Dropbox の中のファイル、AI への送信、git に出る。
- ほかの Web ページやほかの人が、Rudinex に偽のログインを渡せる（`/auth/callback` は合言葉なしで受けるので、`state` で必ず照合する）。
- 失敗の理由が分からない。上限に達したのに「失敗しました」とだけ出る、ログインが切れたのに何をすればよいか分からない。
- ChatGPT のプランの分が、円の料金として数えられる。または「料金未設定」と出る。
- API キーで動かしている人（ChatGPT を使わない人）の画面や動きが変わる。
- 制御ループ（`agent.py`）が、どの頭脳かを気にするようになる（料金の扱いの1か所だけは除く）。

## 4. やり方の候補

| 案 | 中身 | 採るか |
|---|---|---|
| A. OpenAI のつなぎ方を選ぶ | ［設定］の「OpenAI へのつなぎ方」で「API キー」か「ChatGPT にログイン」を選ぶ。モデルの帯は今のまま、会社ごとに並ぶ | **採る**。Gemini のつなぎ方と同じ形で、学ぶ人が「同じモデルに、鍵の違う2つの入り方がある」と読める |
| B. ChatGPT を3つ目の会社にする | モデルの帯に「ChatGPT プラン」の欄を足す | 採らない。同じ gpt-6-luna が2か所に出て、どちらで動くか見分けにくい。モデル名に印を付ける作りが要り、`maker()` と料金の表がややこしくなる |
| C. Codex CLI を裏で呼ぶ | 利用者が Codex にログインし、Rudinex が `codex exec` を呼ぶ | 採らない。道具の実行と判断を Codex の Agent Loop がするので、Rudinex の部屋が何も見せられない |

ユーザーは作り方を任せている（「どんどん進めて」）ので、A で進める。

## 5. 部屋と画面での見え方（先に決める）

### ［設定］：OpenAI へのつなぎ方

今の「OpenAI API キー」の欄を、つなぎ方の欄にする。

```
┌ OpenAI へのつなぎ方 ─────────────────────────────┐
│ ( ) API キー（使った分だけ料金がかかる）                │
│     保存してあるキー：…a1b2                            │
│     [ここに貼り付ける            ] [保存して使う]        │
│ (•) ChatGPT にログイン（月額プランの枠で動く）          │
│     ログイン中：ab…@example.com                        │
│     [Continue with ChatGPT]  [ログアウト]              │
│  ChatGPT の Plus は、5時間ごとの枠をほかのアプリと分け合い│
│  ます。Rudinex でログアウトしても、ChatGPT の「ログイン │
│  接続」には残ります。切るときは ChatGPT の Settings >   │
│  Security and login > Login connections で Rudinex を │
│  選んで Disconnect を押してください。                   │
└──────────────────────────────────────────┘
```

- ［Continue with ChatGPT］のボタンは、OpenAI の決まりどおり英語で書く。ロゴは使わない（OpenAI の素材の置き場所が公開されていない）。
- ログインしていないときは「まだログインしていません。」と出し、［ログアウト］を隠す。「ChatGPT にログイン」の丸は選べない（押すと「先に Continue with ChatGPT でログインしてください」）。
- つなぎ方が「ChatGPT にログイン」のまま、この PC に使えるログインがないとき（`.env` は Dropbox でほかの PC に同期されるが、トークンは PC ごと。またはログインが切れた）：丸は「ChatGPT にログイン」のまま、「まだログインしていません。」を出す。API キーの丸は選べる。勝手に API キーへは切り替えない（黙って従量課金にしない）。
- ログインしたが、同意の画面でプランの利用を断ったとき：「ログイン中：ab…@example.com（プランの利用が許可されていません。もう一度 Continue with ChatGPT を押して、許可してください）」。丸は選べない。
- メールアドレスは頭の2文字と @ 以降だけ出す（プロジェクターに映すため）。
- ［Continue with ChatGPT］を押すと：新しいタブで ChatGPT の画面が開き、設定の下の行に「ブラウザの新しいタブで、ChatGPT にログインしてください。」と出る。
- AI が動いている間は、つなぎ方の切り替え、ログイン、ログアウトを断る（今の API キーと同じ）。

### ログインのあと

- 戻り先のタブ（`/auth/callback`）には、Rudinex の小さなページを出す：「ChatGPT にログインしました。このタブを閉じて、Rudinex の画面に戻ってください。」。失敗したときは理由（「ログインをやめました」「時間が切れました。Rudinex の画面から、もう一度 Continue with ChatGPT を押してください」など）。
- Rudinex の画面には知らせ（`chatgpt_login`）が届き、状態を読み直す。OpenAI のつなぎ方は自動で「ChatGPT にログイン」になる（API キーを保存したときに、そのキーで動くのと同じ）。選んでいるモデルは変えない。
- 続けて案内を出す（OpenAI の UI の決まり「You're using your ChatGPT plan」に当たるもの）：

```
┌ ChatGPT のプランで動かします ──────────────────┐
│ 上の帯で OpenAI のモデル（gpt-…）を選ぶと、ChatGPT  │
│ のプランの枠で動きます。API の料金はかかりません。   │
│ Plus は5時間ごとの枠を、ほかのアプリと分け合います。 │
│ Rudinex は1つの指示で AI を何度も呼ぶので、重いモデル│
│ では早めに枠に当たります。                        │
│ 使った量：Manage usage（ChatGPT の画面が開きます）    │
│                               [わかりました]     │
└────────────────────────────────────────┘
```

  ログインのたびに出す（ログインは30日に1回ほどなので、覚えておく仕組みは作らない）。

### モデルの帯と料金

- モデルの選び方は今のまま、会社ごとの欄に並べる。OpenAI の欄の見出しを、つなぎ方で変える：「OpenAI（API キー）」か「OpenAI（ChatGPT プラン）」。ChatGPT のときの中身は、ログインのときに取ったアカウントのモデル一覧。
- ChatGPT のプランのモデルを選んでいるとき：
  - ロボットの札：「モデル：ChatGPT プラン」
  - 帯の「推定」のリンク：文字を「Manage usage」に変え、`https://chatgpt.com/settings/usage` を開く。
  - 合計の金額：プランで動いた分は足さない（¥0 のまま）。
- ロボットのパネル：「つなぎ先：OpenAI（Responses API、ChatGPT プラン）」。ステップの表の料金の欄は「プラン」。指示ごとの合計は、トークン数と「プラン」（API キーの分が混じれば、その円だけ）。

### うまくいかないとき（チャットのエラー）

チャットのエラーに、OpenAI が返した理由を日本語で出す。使用量に関わるものには、リンクのボタン［Manage usage］を添える（主のボタン）。

| OpenAI が返すもの | 出す文 | リンク |
|---|---|---|
| 429 `subscription_sharing_usage_limit_exceeded` | ChatGPT のプランの利用の上限に達しました。いつ戻るかは ChatGPT の使用量の画面で確かめてください。急ぐときは［設定］で API キーのつなぎ方に切り替えられます。 | Manage usage |
| 403 `subscription_sharing_user_not_eligible` | このアカウントのプランでは、ほかのアプリから ChatGPT を使えません（OpenAI の説明：…）。 | Manage usage |
| 503 `subscription_sharing_usage_unavailable` | ChatGPT のプランの確認が一時的にできません。少し待ってから、もう一度送ってください。 | なし |
| 400 `subscription_sharing_unsupported_capability` | Rudinex が、ChatGPT のプランでは使えない項目（`error.param`）を送りました。Rudinex の不具合です。 | なし |
| ストリーム前の `{"detail": …}`（403、503） | ChatGPT からの返事：…（中身をそのまま） | なし |
| 更新の失敗（`invalid_grant`、`refresh_token_reused` など）、401（本文の形によらず） | ChatGPT のログインが切れました。［設定］で Continue with ChatGPT を押して、ログインし直してください。 | なし |
| `response.failed` | 上の表と同じ見分け方（`error.code`）。分からなければ「ChatGPT が途中で失敗しました：…」 | 上限ならあり |

自動の再試行はしない（OpenAI の SDK の例も切っている）。

### 柵

- 柵のパネルの「柵がしていること」の、キーを伏せる行に「ChatGPT のログイン情報（トークン）」を足す。
- AI が `~/.config/rudinex/` や `chatgpt.json` に触れるコマンドを出したら、承認のカードに赤い理由「ChatGPT のログイン情報に触れます」を出す（§6 の「柵」）。

## 6. 決まり

### つなぎ方の設定

- `.env` の `RUDINEX_OPENAI_AUTH`：`api_key`（既定）か `chatgpt`。`brain.openai_auth()` が読む。
- `/settings` に `openai_auth` を足す。`chatgpt` は、ログインしていてプランが許可されているときだけ受け付ける（そうでなければ 400「先に Continue with ChatGPT でログインしてください」）。AI が動いている間は 409。
- `chatgpt` なのに使えるログインがないときも `chatgpt` のまま（起動のときも、ログインが切れたときも）。OpenAI の欄は今の固定の一覧（`MODELS`）に戻し、呼ぶと「ChatGPT にログインしていません。［設定］で Continue with ChatGPT を押すか、API キーのつなぎ方に切り替えてください。」
- 切り替えたあと、選んでいるモデルが選べる一覧にないとき（ChatGPT だけのモデル gpt-6.2-sol を選んだまま API キーに戻したなど）は、既定のモデル（`model_name()`）に戻す。

### ログインの部品（新しく `rudinex/chatgpt.py`）

標準ライブラリだけで書く（`secrets`、`hashlib`、`base64`、`urllib`、`json`、`threading`）。依存は増やさない。

ログインを始める（`POST /chatgpt/login`、合言葉あり）：

| 送るもの | 値 |
|---|---|
| 行き先 | `https://auth.openai.com/api/accounts/authorize` |
| `response_type` | `code` |
| `client_id` | 保存した `oaiapp_…` があればそれ、なければ `dynamic_agent_client` |
| `agent_name_hint` | `Rudinex`（`dynamic_agent_client` のときだけ） |
| `ext_agent_host_id` | 保存した値。なければ `urn:uuid:` + UUIDv4 を作って保存する |
| `redirect_uri` | `http://127.0.0.1:<サーバーの本当のポート>/auth/callback`（`localhost` にはしない） |
| `scope` | `openid profile email offline_access resource.invoke chatgpt.tokens.use.direct` |
| `resource` | `https://api.openai.com/v1` |
| `state`、`nonce` | 試すたびに新しい乱数（`secrets.token_urlsafe`） |
| `code_challenge`、`code_challenge_method` | PKCE（S256）。`code_verifier` はサーバーの中だけに持つ |
| `prompt` | プランの利用を断られたあと、もう一度ログインするときだけ `consent` |

返すのは `{"url": …}`。画面はクリックのその場で空のタブを開き、URL が届いたら、そのタブを行き先に向ける（ポップアップを止められないように）。始めたログインは1つだけ覚え（新しく始めたら古いものは捨てる）、10分で切れる。

戻り（`GET /auth/callback`、合言葉なし。Host の確認はする）：

1. 覚えているログインがない、10分を過ぎた、`state` が一致しない（`hmac.compare_digest`）→ 断る。覚えているログインは、成功でも失敗でも1回で捨てる。
2. `iss` があれば `https://auth.openai.com` か確かめる。
3. `error` があれば（`access_denied` など）、理由のページを出して終わる。
4. `client_id`（`oaiapp_…`）が付いていれば保存する。
5. `https://auth.openai.com/api/accounts/oauth/token` に、`grant_type=authorization_code`、`code`、`client_id`（発行されたもの）、`code_verifier`、`redirect_uri`、`resource` をフォームで送る。クライアントシークレットはない。
6. ID トークンの中身（2つ目の部分を base64 で読む）を確かめる：`iss` が `https://auth.openai.com`、`aud` に client_id が入っている、`exp` が過ぎていない、`nonce` が一致する。
7. 返った `scope` に `chatgpt.tokens.use.direct` があるかで、プランの利用が許可されたかを決める。
8. 保存する。プランが許可されていれば `/v1/models` を取り、`visibility == "list"` のものを保存し、`RUDINEX_OPENAI_AUTH=chatgpt` にする。
9. 知らせ `chatgpt_login {ok, plan, account}` を出し、ページを返す。

ID トークン：署名は確かめない。トークンは Rudinex が `auth.openai.com` から TLS で直接受け取るので、OpenID Connect Core 1.0 の 3.1.3.7 の6番目（トークンエンドポイントから直接受け取ったときは、署名の代わりに TLS の確認でよい）に当たる。署名を確かめるには PyJWT と cryptography を足すことになる。ID トークンは、画面に出すメールアドレスにしか使わない。ChatGPT のプランを使ってよいかは `scope` で決める。

保存（`~/.config/rudinex/chatgpt.json`）：

- フォルダは `Path.home() / ".config" / "rudinex"`（Windows でも同じ書き方。そこは利用者のホームの中）。フォルダは 0700、ファイルは 0600。一時ファイルに書いて `os.replace()`。
- 中身：`client_id`、`host_id`、`access_token`、`refresh_token`、`id_token`、`scope`、`expires_at`（UNIX 時刻）、`earliest_refresh_at`、`models`（`[{slug, display_name}]`）。確かめのスクリプトが残したファイル（`models` と `earliest_refresh_at` がない）も読めること。
- 画面（`/state`）に返すのは `{"logged_in", "plan", "account"}`（account は頭の2文字と @ 以降）だけ。

更新：

- AI を呼ぶ前に、`expires_at` の5分前を過ぎていたら更新する（`earliest_refresh_at` より前なら、切れていない限り更新しない）。
- `grant_type=refresh_token`、`refresh_token`、`client_id`、`resource` を送る（`scope` は送らない）。新しいトークンをまとめて保存する。
- 同じプロセスの中の更新は `threading.Lock` で1つずつ（同僚のサブエージェントも同時に呼ぶため）。ロックを取ったあとで、ファイルを読み直してから期限を見る（ほかのスレッドや、同じファイルを使うほかの Rudinex が更新済みなら、それを使う）。
- 更新が `refresh_token_reused` で断られたら、ファイルを読み直す。送ったものと違うリフレッシュトークンが入っていれば（ほかの Rudinex が先に更新した）、それを使い、ログインは消さない。同じなら下と同じくログインが切れた扱い。これは同じ要求を送り直すのではなく、ほかのプロセスの結果を拾うだけなので、§5 の「自動の再試行はしない」に当たらない。
- ファイルのロック（OS ごとに書き方が違う）は作らない。2つの Rudinex がほぼ同時に更新したときだけ、ログインし直しが要ることがある。README に「同じ PC で Rudinex を同時に2つ動かすと、まれにログインし直しが要る」と書く。
- 更新が `invalid_grant`、`refresh_token_reused` などで断られた、または AI の呼び出しが 401 → トークンを消し（`client_id` と `host_id` は残す）、「ログインが切れました」の案内。ネットにつながらないときは、トークンを残して、つながらない案内。

ログアウト（`POST /chatgpt/logout`、合言葉あり）：`https://auth.openai.com/api/accounts/oauth/revoke` にリフレッシュトークンを送る（失敗してもログアウトは続ける）。トークンを消し（`client_id` と `host_id` は残す）、`RUDINEX_OPENAI_AUTH=api_key` に戻す。

### AI の呼び出し（`rudinex/brain_openai.py`）

`call_openai` は、つなぎ方を見て鍵と送り方を変える。返り値の形は今のまま。

| | API キー | ChatGPT |
|---|---|---|
| 鍵 | `OPENAI_API_KEY` | `chatgpt.access_token()`（必要なら更新する） |
| `stream` | 送らない | `true`。知らせを1行ずつ読み、`response.completed` か `response.incomplete` の `response` を、今と同じ読み方で読む。`response.failed` と `error` は失敗 |
| 道具 | 平らに並べる | `{"type": "namespace", "name": "rudinex", "description": "Rudinex の道具", "tools": [...]}` に包む |
| 作り直した `function_call` | 今のまま | `"namespace": "rudinex"` を足す |
| `store`、`instructions`、`include` | 今のまま | 同じ |
| 返り値 | 今のまま | `"plan": True` を足す |

- 平らに並べても通ることは確かめた。それでも包むのは、OpenAI の文書がプレビュー中の決まりとして書いているため。
- `raw` は `{"model", "via", "output"}` にする（`via` は `api_key` か `chatgpt`）。送り返すのは、モデルもつなぎ方も同じときだけ。違えば今と同じく作り直す（暗号化した推論は、別の鍵では読めないかもしれないため）。
- 失敗の見分けは §5 の表。`_explain` に ChatGPT の分を足す。リンクを添えるため、`brain.BrainError` に `link`（`{"text", "url"}` か None）を足し、`agent.py` はエラーの知らせにそのまま載せる。

### 料金（`rudinex/agent.py` と `rudinex/brain.py`）

- `agent.py`：返事に `plan` があれば、料金を 0 にし、`usage` の知らせに `plan: true` を足す。ほかは変えない。
- `brain.available_models()`：ChatGPT でログインしていてプランが許可され、つなぎ方が `chatgpt` なら、OpenAI の欄を保存したモデル一覧に置き換える。そうでなければ今のまま。
- `brain.maker()`：`gpt-` で始まるか、保存したモデル一覧にあれば `openai`。
- `brain.price_page()`：ChatGPT のときの OpenAI のモデルは `https://chatgpt.com/settings/usage`。

### 柵（`rudinex/safety.py`）

- 値で伏せる：`SECRET_VALUES: set[str]` を足し、`redact` が `SECRET_ENV` と同じく探す（8文字以上だけ）。`chatgpt.py` は、トークンを読んだときと更新したときに、`access_token`、`refresh_token`、`id_token` を入れる（古い値も残してよい）。
- 形で伏せる：JWT（`eyJ` で始まる3つの部分）を `SECRET_PATTERNS` に足す。学ぶ人のアプリに入った JWT も伏せる。
- 危ないコマンドの表 `DANGER_PATTERNS` に「ChatGPT のログイン情報に触れます」を足す（`.config/rudinex` か `chatgpt.json` を含むコマンド）。
- トークンは環境変数に入れないので、AI が動かすコマンドには最初から渡らない。

### サーバー（`rudinex/server.py`）

- 足す道：`POST /chatgpt/login`、`POST /chatgpt/logout`（どちらも合言葉あり、AI が動いている間は 409）、`GET /auth/callback`（合言葉なし）。
- `/state` の `auth` に `openai_method`（`api_key` か `chatgpt`）と `chatgpt`（`{logged_in, plan, account}`）を足す。
- ログは今も出していない（`log_message` が何もしない）ので、`/auth/callback` の URL の `code` は残らない。

### 規約（SIWC Terms、2026-11-04 施行）を守るところ

- 名前は `Rudinex`（`agent_name_hint`）。OpenAI やほかのアプリを名乗らない。Codex の client ID や `~/.codex/auth.json` を使わない。
- 無料で配り、利用者の PC から呼ぶ（127.0.0.1 だけで待ち受ける今のまま）。
- ほかのツールが Rudinex 経由で ChatGPT を呼べる道を作らない。
- トークンは利用者の PC の中だけ（Dropbox などのクラウドに同期されるフォルダに置かない）。
- OpenAI の名前は「Continue with ChatGPT」「ChatGPT プラン」のように説明として使い、後援や推薦を匂わせない。

## 7. ほかに変えるところ

- README：「AI へのつなぎ方」に、ChatGPT のプランの使い方、トークンの置き場所、ログアウトと ChatGPT 側の切り方、Plus の5時間枠の注意、規約の条件。学ぶ人向けに、ログインの流れ（PKCE と 127.0.0.1 への戻り）を数行で。コードを読む表に `chatgpt.py` の行。
- `.env.example`：`RUDINEX_OPENAI_AUTH` の行（コメント付き）。
- `brain.py` の先頭の説明：OpenAI に2つのつなぎ方があること。

## 8. 作る人に任せること

- `chatgpt.py` の関数の分け方と名前。テストで保存先を差し替える方法（モジュールの定数を差し替えるなど）。
- ストリームを読む細かいところ（`event:` 行と `data:` の `type` のどちらで見分けるか。確かめでは、どちらも同じ名前だった）。
- 戻り先のページの見た目（短い HTML。画面の index.html は使わない）。
- 画面の部品の細かい配置と文言（§5 の意味を変えない範囲で）。

## 9. 確かめ方

テスト（`uv run pytest`）：本物の OpenAI は呼ばず、`urllib.request.urlopen` を差し替える。

- ログインの URL に §6 の項目がそろう。初回は `dynamic_agent_client` と `agent_name_hint`、2回目は保存した client_id で `agent_name_hint` なし。
- 戻り：`state` が違う、時間切れ、2回目の同じ戻り、`iss` が違う、`error=access_denied`、`nonce` が違う → どれも保存しない。
- 戻り：`scope` に `chatgpt.tokens.use.direct` がない → ログインは残し、プランは許可されていない状態。つなぎ方は変えない。
- 保存したファイルが 0600、フォルダが 0700。確かめのスクリプトが残した形も読める。
- 更新：5分前を過ぎたら更新、新しいリフレッシュトークンを保存。2つのスレッドが同時に呼んでも更新は1回。`invalid_grant` でトークンが消え、client_id は残る。ほかのプロセスがファイルを更新済みなら、更新を送らずにそれを使う。`refresh_token_reused` のあと、ファイルに新しいトークンがあればそれを使う。
- `RUDINEX_OPENAI_AUTH=chatgpt` でログインがない：つなぎ方は `chatgpt` のまま、OpenAI の欄は `MODELS`、呼ぶと「ログインしていません」。
- ストリーム：`response.completed` から今と同じ返り値。`response.failed`、`error`、ストリーム前の 429・403・`{"detail"}` が §5 の文とリンクになる。途中で切れた → 案内。
- 道具が namespace に包まれ、作り直した `function_call` に `namespace` が付く。`raw` の `via` が違えば送り返さない。
- 料金：`plan` のときは 0 で、`usage` の知らせに `plan: true`。
- 柵：保存したトークンの値と、ほかの JWT が伏せられる。`cat ~/.config/rudinex/chatgpt.json` に赤い理由が出る。
- サーバー：`/auth/callback` は合言葉なしで受け、`/chatgpt/login` と `/chatgpt/logout` は合言葉がないと 403。AI が動いている間は 409。`openai_auth=chatgpt` はログインしていないと 400。`/state` にトークンが入っていない。
- API キーで動かすときの body が、今と1バイトも変わらない（`raw` の `via` を除く）。

画面の確認（`dev/check_room.py`）：本物のログインはせず、保存先を一時フォルダにして、ログイン済みのファイルを置いて確かめる。

- ［設定］：ログインしていないと「ChatGPT にログイン」が選べない。［Continue with ChatGPT］を押すと新しいタブを開こうとする。ログイン済みなら、隠したメールアドレスと［ログアウト］。
- `chatgpt_login` の知らせで、案内が出て、OpenAI の欄の見出しが「OpenAI（ChatGPT プラン）」になる。
- プランのモデルで、ロボットの札、Manage usage のリンク、表の「プラン」。
- 上限のエラーで、チャットに［Manage usage］のリンク。

本物（最後に、ユーザーにもう一度ログインしてもらう）：

- 画面の［Continue with ChatGPT］から、保存した client_id でログインし直す（2回目の流れ）。
- gpt-6-luna で、ファイルを作る小さな指示を1つ。道具を使い、プランで動き、料金の欄が「プラン」になる。
- 同じ会話の途中で Gemini から ChatGPT に切り替えても続く（作り直した `function_call` に `namespace` を付けたものが通るか）。
- 画面とチャットにトークンが出ない。`~/.config/rudinex/chatgpt.json` が 0600。

## 10. 作る人の確認（2026-11-28）

作る人の目で読むエージェントの問いは2つ。どちらも、§3 の「失敗とみなすもの」から私（Claude）が決めた。

1. `.env` が `RUDINEX_OPENAI_AUTH=chatgpt` なのに、この PC に使えるログインがないとき（Dropbox で同期された別の PC、ログインが切れたあと）→ `chatgpt` のまま、ログインしていない案内を出す。API キーに戻すと、同期された `OPENAI_API_KEY` で黙って従量課金になるため。どちらで入るかを PC ごとのファイルに置く案は、§6 の設定の置き場所を変えるので採らない。（§5、§6 に反映）
2. 同じ `chatgpt.json` を、同時に動く複数の Rudinex が使うとき → 更新の前にファイルを読み直し、`refresh_token_reused` のあとも読み直して、ほかのプロセスの更新を拾う。ファイルのロックは作らない。（§6 に反映）

作る人が自分で決めると書いたもの：401 は本文によらず「ログインが切れました」にそろえる（§5 に反映）。`earliest_refresh_at` の単位は作るときに確かめる。`models` のない古いファイルは `MODELS` で代える。
