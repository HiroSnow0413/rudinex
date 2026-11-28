# ChatGPT の月額プランでログイン Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ［設定］の「OpenAI へのつなぎ方」に「ChatGPT にログイン」を足し、ChatGPT の月額プランの枠で OpenAI のモデルを動かせるようにする。

**Architecture:** ログインとトークンは新しい `rudinex/chatgpt.py` に閉じ込める（標準ライブラリだけ。保存は `~/.config/rudinex/chatgpt.json`）。`brain_openai.call_openai` は、つなぎ方（`brain.openai_auth()`）を見て、鍵（API キーかアクセストークン）と送り方（ストリームと namespace）だけを変え、同じ形の返事に `plan: True` を足す。サーバーは3つの道（`/chatgpt/login`、`/auth/callback`、`/chatgpt/logout`）と設定の `openai_auth` を足し、画面は［設定］、モデルの帯、料金の表、エラーのリンク、案内のダイアログを描く。

**Tech Stack:** Python 3.12 標準ライブラリ（secrets、hashlib、base64、urllib、json、threading、html）、vanilla JS、pytest、Playwright。

**Spec:** docs/design-chatgpt-login.md

## Global Constraints

- 返事、画面の文、コメントは日本語。公開リポジトリなので、学校名、学生のプロジェクトID、個人情報、API キー、トークン、本物の client_id とメールアドレスを書かない。テストのトークンとメールアドレスは作り物（`student@example.com` など）。`.env` はコミットしない。
- 新しい依存は足さない。
- 値（設計書 §6 のとおり）：`AUTH_BASE = "https://auth.openai.com"`、`API_BASE = "https://api.openai.com/v1"`、`SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"`、`PLAN_SCOPE = "chatgpt.tokens.use.direct"`、`RESOURCE = "https://api.openai.com/v1"`、`agent_name_hint = "Rudinex"`、`USAGE_URL = "https://chatgpt.com/settings/usage"`、namespace の名前は `rudinex`、説明は `Rudinex の道具`、ボタンの文は `Continue with ChatGPT`。
- 保存先 `STORE = Path.home() / ".config" / "rudinex" / "chatgpt.json"`。フォルダ 0700、ファイル 0600、一時ファイルから `os.replace()`。トークンは環境変数、.env、画面（`/state` と知らせ）、ログに出さない。
- `.env` の `RUDINEX_OPENAI_AUTH` は `api_key`（既定）か `chatgpt`。使えるログインがなくても勝手に `api_key` へ戻さない（戻すのはログアウトのときだけ）。
- 自動の再試行はしない（ほかのプロセスが更新したトークンを拾うのは再試行ではない）。
- API キーで動かすときの送るものは、今と同じ（`raw` に `via` が増えるだけ）。
- テストは `uv run pytest`（今 431 件）。`tests/test_safety.py` は pytest がなくても動く形を保つ（`monkeypatch` を使わない。値は引数で渡す）。部屋の確認は `uv run --with playwright==1.61.0 python dev/check_room.py`（今 65 個。出力はファイルに書いて OK/NG を数える。部屋の確認は本物の OpenAI にも auth.openai.com にもつながない）。
- main に直接コミットする。コミットの最後に `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。

## Review Focus

1. 確かめのスクリプトが残したファイル（`models` と `earliest_refresh_at` がない）、壊れたファイル、空のファイル：落ちずに読め、壊れたものはログインしていない扱い。モデルは `MODELS` に戻る。（Task 2 のテスト）
2. 戻りのタブを読み込み直す（同じ `/auth/callback` が2回）：2回目は「もう使われた」の案内で、保存したトークンを壊さない。違う `state` の戻りは、始めたログインを消さない。（Task 2 のテスト）
3. ストリームが `response.completed` の前に切れる：「途中で切れました」の案内になり、空の返事や固まりにならない。（Task 3 のテスト）
4. 同じ会話の途中で、API キー ⇔ ChatGPT、Gemini → ChatGPT と切り替える：`via` が違う `raw` は送り返さず、作り直した `function_call` に `namespace` が付く。（Task 3 のテスト）
5. 同僚が同時に AI を呼ぶときに期限が来る：更新は1回だけ。（Task 2 のテスト）

---

### Task 1: 柵がトークンを伏せ、ログイン情報に触れるコマンドに理由を出す（safety.py）

**Files:**
- Modify: `rudinex/safety.py`（`SECRET_VALUES`、`redact`、`SECRET_PATTERNS`、`DANGER_PATTERNS`、頭の説明）
- Test: `tests/test_safety.py`

**Interfaces:**
- Produces: `SECRET_VALUES: set[str]`（モジュールの集合。Task 2 が足す）。`redact(text: str, environ=os.environ, values=SECRET_VALUES) -> tuple[str, int]`。

- [ ] **Step 1: 失敗するテストを書く**（pytest なしで動く形。値は引数で渡す）

```python
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4eHh4eHh4eCJ9.c2lnbmF0dXJlLXh4eHg"  # 作り物

def test_redact_registered_values():
    text, n = redact("token=rt.abcdefghijklmnop end", environ={}, values={"rt.abcdefghijklmnop"})
    assert text == f"token={REDACTED} end" and n == 1

def test_redact_ignores_short_registered_values():
    assert redact("abc", environ={}, values={"abc"}) == ("abc", 0)

def test_redact_jwt_shape():
    text, n = redact(f"Authorization: Bearer {JWT}", environ={}, values=set())
    assert JWT not in text and n == 1

def test_danger_chatgpt_store():
    assert "ChatGPT のログイン情報に触れます" in danger("cat ~/.config/rudinex/chatgpt.json")
    assert "ChatGPT のログイン情報に触れます" in danger("type %USERPROFILE%\\.config\\rudinex\\chatgpt.json")
```

`QUIET_TEXTS` に `"data:application/json;base64,eyJhIjoxfQ=="` を足す（1つだけの base64 は伏せない）。

- [ ] **Step 2:** `uv run pytest tests/test_safety.py -q` → 4件 FAIL（`values` という引数がない、JWT が残る、理由がない）

- [ ] **Step 3: 実装**
  - `SECRET_VALUES: set[str] = set()`（`SECRET_ENV` の下。コメント：「ChatGPT のトークンなど、環境変数にない秘密。chatgpt.py が読んだときに足す」）。
  - `redact` は `SECRET_ENV` の値と `values` の値を、同じ「8文字以上」の決まりで探す（長いものから先に置き換える）。
  - `SECRET_PATTERNS` に JWT：`(?<![0-9A-Za-z_-])eyJ[0-9A-Za-z_-]{8,}\.eyJ[0-9A-Za-z_-]{8,}\.[0-9A-Za-z_-]*`（コメント：「JWT（ログインのトークン）」）。
  - `DANGER_PATTERNS` に `("ChatGPT のログイン情報に触れます", r"\.config[/\\]rudinex\b|chatgpt\.json")`。
  - 頭の説明の「キーを伏せる」に、ChatGPT のトークンも入ることを1行。

- [ ] **Step 4:** `uv run pytest -q` → すべて PASS

- [ ] **Step 5: コミット** `feat: 柵が ChatGPT のトークンと JWT を伏せ、ログイン情報に触れるコマンドに理由を出す`

---

### Task 2: ログインの部品（chatgpt.py）

**Files:**
- Create: `rudinex/chatgpt.py`
- Test: `tests/test_chatgpt.py`（新しく。偽の auth と API のサーバーを `ThreadingHTTPServer` で立て、`AUTH_BASE` と `API_BASE` と `STORE` を `monkeypatch` で差し替える。`tests/test_brain_openai.py` の `Fake` と同じ作り）

**Interfaces:**
- Consumes: `safety.SECRET_VALUES`（Task 1）。
- Produces（モジュール `rudinex.chatgpt`）：
  - 定数 `AUTH_BASE`、`API_BASE`、`STORE`、`SCOPE`、`PLAN_SCOPE`、`RESOURCE`、`USAGE_URL`、`LOGIN_TTL = 600`、`REFRESH_MARGIN = 300`。
  - 文 `NOT_LOGGED_IN`、`NO_PLAN`、`EXPIRED`（下の値）。
  - `class ChatGPTError(Exception)`：メッセージは画面に出せる日本語。
  - `load() -> dict`、`save(data: dict) -> None`、`status() -> dict`（`{"logged_in": bool, "plan": bool, "account": str | None}`）、`models() -> list[str]`。
  - `start_login(port: int) -> str`（行き先の URL）、`finish_login(query: dict[str, str]) -> dict`（`{"ok": bool, "plan": bool, "account": str | None, "message": str}`。例外は出さない）。
  - `access_token() -> str`（`ChatGPTError` を出す）、`forget_tokens() -> None`、`logout() -> None`。

文（そのまま使う）：

```python
NOT_LOGGED_IN = "ChatGPT にログインしていません。［設定］で Continue with ChatGPT を押すか、API キーのつなぎ方に切り替えてください。"
NO_PLAN = "ChatGPT のプランの利用が許可されていません。［設定］で Continue with ChatGPT を押して、許可してください。"
EXPIRED = "ChatGPT のログインが切れました。［設定］で Continue with ChatGPT を押して、ログインし直してください。"
```

`finish_login` の `message`：成功でプランあり「ChatGPT にログインしました。このタブを閉じて、Rudinex の画面に戻ってください。」、プランなし「ChatGPT にログインしましたが、プランの利用が許可されていません。Rudinex の画面から、もう一度 Continue with ChatGPT を押して、許可してください。」、始めたログインがない・`state` 違い「このログインは Rudinex が始めたものではないか、もう使われました。Rudinex の画面から、もう一度 Continue with ChatGPT を押してください。」、時間切れ「時間が切れました。Rudinex の画面から、もう一度 Continue with ChatGPT を押してください。」、`error=access_denied`「ログインをやめました。」、ほかの `error`「ログインできませんでした（{error}）。」、`iss` や ID トークンの確認の失敗「ChatGPT からの返事を確かめられませんでした。もう一度ログインしてください。」、交換の失敗「トークンを受け取れませんでした（{status}）。もう一度ログインしてください。」。

- [ ] **Step 0: `earliest_refresh_at` の形を確かめる。** 保存してあるトークンで更新を1回送り、`earliest_refresh_at` の型と、今の時刻との差だけを print する使い捨てのスクリプトを `dev/out/live/` で動かす（新しいトークンを保存し直す。値は出さない）。秒の数なら「その時刻より前は、切れていない限り更新しない」。数でなければ読まない。結果を台帳に `Ruling:` で残す。

- [ ] **Step 1: 失敗するテストを書く**（主なもの。名前と確かめること）

  - `test_start_login_first_time`：URL が `AUTH_BASE + "/api/accounts/authorize"`、`client_id=dynamic_agent_client`、`agent_name_hint=Rudinex`、`redirect_uri=http://127.0.0.1:8765/auth/callback`、`scope=SCOPE`、`resource=RESOURCE`、`code_challenge_method=S256`、`state` と `nonce` と `ext_agent_host_id`（`urn:uuid:` で始まる）がある。`host_id` が保存される。`prompt` はない。
  - `test_start_login_again_uses_saved_client`：保存した `client_id` を使い、`agent_name_hint` がない。ログイン済みでプランなしなら `prompt=consent`。
  - `test_finish_login_saves_tokens_and_models`：偽のサーバーが `code` と `code_verifier`（`code_challenge` と S256 で合う）と発行済み `client_id` と `redirect_uri` と `resource` を受け取る。返り値 `{"ok": True, "plan": True, "account": "st…@example.com"}`。ファイルに `client_id`、トークン、`expires_at`、`models`（`visibility == "list"` だけ、`[{"slug", "display_name"}]`）。ファイル 0600、フォルダ 0700。`safety.SECRET_VALUES` に3つのトークンが入る。
  - `test_finish_login_rejects_bad_state_without_forgetting`：違う `state` → `ok` False、保存しない。続けて正しい `state` なら成功する。
  - `test_finish_login_twice`：同じ戻りの2回目 → `ok` False、「もう使われました」を含み、1回目のトークンが残る。
  - `test_finish_login_timeout`：`LOGIN_TTL` を過ぎた（時刻を差し替える）→ 時間切れの文。
  - `test_finish_login_denied`：`error=access_denied` → 「ログインをやめました。」、トークン交換を送らない。
  - `test_finish_login_checks_id_token`：`iss` の引数が違う、ID トークンの `nonce` 違い、`aud` 違い、`exp` 過ぎ → どれも `ok` False、保存しない。
  - `test_finish_login_without_plan_scope`：`scope` に `PLAN_SCOPE` がない → `ok` True、`plan` False、`models` を取りにいかない。
  - `test_status_reads_spike_file`：`models` と `earliest_refresh_at` がないファイル → `logged_in` True、`models()` は `[]`。壊れた JSON、空、リスト → `{"logged_in": False, "plan": False, "account": None}`。
  - `test_access_token_fresh_and_refresh`：期限まで十分 → 送らずに返す。5分前を過ぎた → 更新を送り（`grant_type=refresh_token`、`refresh_token`、`client_id`、`resource`、`scope` なし）、新しいトークンを保存して返す。
  - `test_access_token_refreshes_once_for_two_threads`：2つのスレッドが同時に呼ぶ → 偽のサーバーへの更新は1回、どちらも新しいトークン。
  - `test_refresh_picks_up_other_process`：更新の前にファイルが新しくなっていた → 送らずにそれを使う。`refresh_token_reused` が返り、そのときファイルに違うリフレッシュトークンがある → それを使う。同じなら `ChatGPTError(EXPIRED)`、トークンが消え、`client_id` と `host_id` は残る。
  - `test_refresh_invalid_grant_forgets`：`invalid_grant` → `EXPIRED`、トークンが消える。つながらない → トークンは残り、つながらない旨の `ChatGPTError`。
  - `test_access_token_without_login`：ファイルなし → `NOT_LOGGED_IN`。プランなし → `NO_PLAN`。
  - `test_logout_revokes_and_keeps_client`：`/api/accounts/oauth/revoke` にリフレッシュトークンが届く。revoke が 500 でもトークンは消え、`client_id` と `host_id` は残る。

- [ ] **Step 2:** `uv run pytest tests/test_chatgpt.py -q` → すべて FAIL（モジュールがない）

- [ ] **Step 3: 実装**（決まりは設計書 §6 の「ログインの部品」「保存」「更新」「ログアウト」）
  - 始めたログインは1つだけモジュールに覚える（`state`、`nonce`、`code_verifier`、`redirect_uri`、`client_id`、始めた時刻）。`state` が一致した戻りだけが、それを1回で使い切る（一致しない戻りでは消さない。ほかのページが始めたログインを消せないように）。
  - ID トークンは2つ目の部分を base64url で読む（署名は確かめない。理由を設計書 §6 のとおりコメントに書く）。
  - メールアドレスの隠し方：`email[:2] + "…" + email[email.index("@"):]`（@ がなければ `email[:2] + "…"`）。
  - `load()` と `save()` は読んだ・書いたトークン（`access_token`、`refresh_token`、`id_token`）を `safety.SECRET_VALUES` に足す。
  - 更新は `threading.Lock` の中で、ファイルを読み直してから期限を見る。`# ponytail:` コメントで「ファイルのロックはない。同時に2つの Rudinex がほぼ同時に更新したときだけ、ログインし直しが要る」。
  - HTTP はフォーム（`application/x-www-form-urlencoded`）で送り、`timeout=30`。つながらないときは `ChatGPTError("ChatGPT のサーバーにつながりません。インターネットにつながっているかを確かめて、もう一度送ってください。")`。
  - 頭の説明に、学ぶ人向けのログインの流れ（①ブラウザでログイン ②127.0.0.1 に戻る ③合言葉（PKCE）と引き換えにトークン ④1時間ごとに更新）と、規約で守ること（Rudinex を名乗る、トークンは PC の中だけ）を書く。

- [ ] **Step 4:** `uv run pytest -q` → すべて PASS

- [ ] **Step 5: コミット** `feat: ChatGPT にログインし、トークンを手元に保存して更新する部品`

---

### Task 3: 頭脳が ChatGPT のプランで呼ぶ（brain.py、brain_openai.py、agent.py）

**Files:**
- Modify: `rudinex/brain.py`（`BrainError`、`openai_auth`、`available_models`、`maker`、`price_page`、頭の説明）
- Modify: `rudinex/brain_openai.py`（`to_input`、`call_openai`、ストリームを読む部分、失敗の見分け）
- Modify: `rudinex/agent.py`（エラーの `link`、料金の `plan`）
- Test: `tests/test_brain.py`、`tests/test_brain_openai.py`、`tests/test_agent.py`

**Interfaces:**
- Consumes: `chatgpt.access_token()`、`chatgpt.models()`、`chatgpt.status()`、`chatgpt.forget_tokens()`、`chatgpt.ChatGPTError`、`chatgpt.USAGE_URL`、`chatgpt.EXPIRED`（Task 2）。
- Produces：
  - `brain.BrainError(message: str, link: dict | None = None)`、属性 `link`（`{"text": "Manage usage", "url": USAGE_URL}` か None）。
  - `brain.openai_auth() -> str`（`"chatgpt"` か `"api_key"`）。
  - `brain_openai.to_input(history, model, via="api_key")`。`raw` は `{"model", "via", "output"}`。
  - `call_openai(...)` の返り値に、ChatGPT のときだけ `"plan": True`。
  - 知らせ：`error` に `link`（あるときだけ）、`usage` に `plan: True`（プランのときだけ。`cost_usd` と `cost_jpy` は 0）。

- [ ] **Step 1: 失敗するテストを書く**
  - test_brain：`test_openai_auth_reads_env`（未設定・`api_key`・`CHATGPT` 大文字 → `api_key`、`api_key`、`chatgpt`）。`test_available_models_in_chatgpt_mode`（`chatgpt.models` を差し替え：`chatgpt` でモデルあり → Gemini の2つ ＋ アカウントのモデル。モデルなし → `MODELS`。`api_key` → `MODELS`）。`test_maker_knows_chatgpt_models`（`gpt-` で始まらない保存モデルも `openai`）。`test_price_page_in_chatgpt_mode`（OpenAI のモデルは `USAGE_URL`）。
  - test_brain_openai（偽のサーバーが `text/event-stream` で `event:` と `data:` の行を返せるようにする）：
    - `test_chatgpt_request_shape`：`RUDINEX_OPENAI_AUTH=chatgpt`、`chatgpt.access_token` を差し替え → `Authorization: Bearer <作り物>`、body は API キーの body ＋ `"stream": True`、`tools` が `[{"type": "namespace", "name": "rudinex", "description": "Rudinex の道具", "tools": [{"type": "function", ...}]}]`。`response.completed` の `response` から今と同じ `text`、`tool_calls`、`usage`、`raw == {"model", "via": "chatgpt", "output"}`、`plan is True`。
    - `test_chatgpt_namespace_call_parsed`：`function_call` に `namespace: "rudinex"`、`name: "read_file"` → `tool_calls[0]["name"] == "read_file"`。
    - `test_chatgpt_stream_cut`：`response.completed` の前に接続が閉じる → `BrainError`（「途中で切れました」）。
    - `test_chatgpt_incomplete`：`response.incomplete` → `finish_reason` が今と同じ形。
    - `test_chatgpt_errors_explained`（parametrize）：ストリーム前の 429 `subscription_sharing_usage_limit_exceeded` → 上限の文と `link`。403 `subscription_sharing_user_not_eligible` → 文に OpenAI の `message`、`link`。503 `usage_unavailable` → 文、`link` なし。400 `unsupported_capability` と `param: "tools"` → 文に `tools`。403 `{"detail": "region"}` → 「ChatGPT からの返事（403）：region」。401 → `EXPIRED` で、`chatgpt.forget_tokens` が呼ばれる。`response.failed` の `error.code` が上限 → 上限の文と `link`。`error` の知らせ → 失敗の文。
    - `test_chatgpt_not_logged_in`：`access_token` が `ChatGPTError(NOT_LOGGED_IN)` → `BrainError` に同じ文。
    - `test_to_input_skips_other_via`：同じモデルでも `via` が違う `raw` は送り返さず、作り直す。`via` のない古い `raw` は `api_key` とみなす。
    - `test_to_input_rebuilt_calls_get_namespace_in_chatgpt`：Gemini の呼び出しを作り直すと、`via="chatgpt"` のときだけ `"namespace": "rudinex"` が付く。
    - 今ある `test_request_shape` の `raw` を `{"model", "via": "api_key", "output"}` に直す（body は変えない）。
  - test_agent：`test_plan_usage_costs_nothing`（偽の `call` が `plan: True` を返す → `usage` の知らせが `cost_usd == 0`、`cost_jpy == 0`、`plan is True`）。`test_error_link_is_passed`（偽の `call` が `BrainError("x", link={...})` → `error` の知らせに同じ `link`。`link` なしなら `link` の項目がない）。

- [ ] **Step 2:** `uv run pytest -q` → 新しいテストが FAIL

- [ ] **Step 3: 実装**
  - ストリームは `urllib` で1行ずつ読み、`data:` の JSON の `type` で見分ける。終わりの知らせ（`response.completed`、`response.incomplete`、`response.failed`、`error`）が来たら読むのをやめる。来ないまま閉じたら「ChatGPT からの返事が途中で切れました。インターネットにつながっているかを確かめて、もう一度送ってください。」。タイムアウトとつながらないときの文は今の `_post` と同じ。
  - 失敗の文は設計書 §5 の表のとおり（429 は「ChatGPT のプランの利用の上限に達しました。いつ戻るかは ChatGPT の使用量の画面で確かめてください。急ぐときは［設定］で API キーのつなぎ方に切り替えられます。」など）。分からないものは「ChatGPT の呼び出しに失敗しました（{status}）。{message}」。エラーの文にトークンの値が入らないよう `safety.redact` を通す。
  - `call_openai` の頭で `via = brain.openai_auth()`。`chatgpt` なら `chatgpt.access_token()`（`ChatGPTError` は `BrainError` に）。API キーの道（`_post`）は今のまま。

- [ ] **Step 4:** `uv run pytest -q` → すべて PASS

- [ ] **Step 5: コミット** `feat: ChatGPT のプランで OpenAI のモデルを呼び、料金を数えず、上限の案内にリンクを添える`

---

### Task 4: サーバーの道と設定（server.py）

**Files:**
- Modify: `rudinex/server.py`（`Session.state`、`do_GET`、`do_POST`、`_settings`、新しい `_callback`、`_chatgpt_login`、`_chatgpt_logout`）
- Test: `tests/test_server.py`（fixture `srv` で `RUDINEX_OPENAI_AUTH` を消し、`chatgpt.STORE` を `tmp_path` に、`chatgpt.AUTH_BASE` と `API_BASE` を `http://127.0.0.1:9`（つながらない）に差し替える）

**Interfaces:**
- Consumes: Task 2 の関数、`brain.openai_auth()`（Task 3）。
- Produces：
  - `POST /chatgpt/login`（合言葉あり）→ `{"url": …}`。AI が動いている間は 409。
  - `GET /auth/callback`（合言葉なし、Host の確認あり）→ HTML。`finish_login` の `ok` と `plan` が真なら `.env` に `RUDINEX_OPENAI_AUTH=chatgpt`。知らせ `chatgpt_login {"agent": "main", "ok", "plan", "account", "message"}`。
  - `POST /chatgpt/logout`（合言葉あり）→ `{"ok": True}`。AI が動いている間は 409。`.env` に `RUDINEX_OPENAI_AUTH=api_key`。
  - `/settings` の `openai_auth`（`api_key` か `chatgpt`）。
  - `/state` の `auth` に `"openai_method"` と `"chatgpt"`（`status()` の中身）。

- [ ] **Step 1: 失敗するテストを書く**
  - `test_chatgpt_login_returns_url`：URL の `redirect_uri` がサーバーの本当のポート。合言葉なし → 403。動いている間 → 409。
  - `test_callback_without_token_checks_state`：合言葉なしで受ける。違う `state` → 200 の HTML に「Rudinex が始めたものではない」、保存なし、`.env` は変わらない。悪い Host → 403。
  - `test_callback_success_switches_and_emits`：`chatgpt.finish_login` を差し替えて `{"ok": True, "plan": True, "account": "st…@example.com", "message": "…"}` → `.env` に `RUDINEX_OPENAI_AUTH=chatgpt`、知らせ `chatgpt_login` が届く、HTML に `message`（`html.escape` される：`<b>` を含む `message` がそのまま出ない）。
  - `test_callback_without_plan_keeps_auth`：`plan` False → `.env` に書かない。
  - `test_settings_openai_auth`：ログインなしで `chatgpt` → 400「先に Continue with ChatGPT でログインしてください」。ログイン済み（プランあり）のファイル → 200 で `.env` に書く。`api_key` に戻すと、選んでいた ChatGPT だけのモデル（`gpt-6.2-sol`）が `model_name()` に戻る。動いている間 → 409。悪い値 → 400。
  - `test_logout_switches_back`：ログイン済み → `/chatgpt/logout` → ファイルのトークンが消え、`.env` に `RUDINEX_OPENAI_AUTH=api_key`、選んでいたモデルが戻る。
  - `test_state_has_chatgpt_status_without_tokens`：ログイン済みのファイル → `auth.chatgpt == {"logged_in": True, "plan": True, "account": "st…@example.com"}`、`auth.openai_method`。`/state` の本文にトークンの値も `student@` もない。
  - `test_chatgpt_without_login_stays_chatgpt`：`RUDINEX_OPENAI_AUTH=chatgpt` でファイルなし → `/state` の `openai_method` は `chatgpt`、`models` は `MODELS`。

- [ ] **Step 2:** `uv run pytest tests/test_server.py -q` → 新しいテストが FAIL

- [ ] **Step 3: 実装**
  - 戻りのページは短い HTML（`<!doctype html>`、`<meta charset="utf-8">`、タイトル「Rudinex」、`<p>` に `html.escape(message)`）。`Cache-Control: no-store`（`_send` が付ける）。
  - つなぎ方を変えたあと（設定、ログイン、ログアウト）は、`session.settings["model"]` が `available_models()` になければ `model_name()` に戻す（1つの小さな関数にする）。
  - ログアウトの revoke は `chatgpt.logout()` に任せる。

- [ ] **Step 4:** `uv run pytest -q` → すべて PASS

- [ ] **Step 5: コミット** `feat: サーバーに ChatGPT のログイン、戻り、ログアウトの道と、OpenAI のつなぎ方の設定を足す`

---

### Task 5: 画面（index.html）と部屋の確認（check_room.py）

**Files:**
- Modify: `rudinex/web/index.html`
- Modify: `dev/check_room.py`（`Room` が `chatgpt.STORE` を一時フォルダに、`AUTH_BASE` と `API_BASE` を `http://127.0.0.1:9` に差し替え、`close` で戻す。`RUDINEX_OPENAI_AUTH` を消す。ログイン済みのファイルを置く小さな関数 `fake_login(r, plan=True)`：作り物のトークン、`student@example.com` の ID トークン、`models` に `gpt-6.2-sol` と `gpt-6-luna`）

**Interfaces:**
- Consumes: Task 3 と Task 4 の知らせと `/state`。
- 画面の部品の id：`#chatgpt-status`、`#chatgpt-login`、`#chatgpt-logout`、`input[name=openai-auth]`（`api_key`、`chatgpt`）、`#plan-notice`（dialog）。今の `#openai-key`、`#save-openai-key`、`#openai-key-hint` はそのまま。

- [ ] **Step 1: 失敗する部屋の確認を書く**
  - `check_settings_chatgpt_logged_out`：凡例「OpenAI へのつなぎ方」。`chatgpt` の丸が選べない。`#chatgpt-status` に「まだログインしていません」。`#chatgpt-logout` が見えない。`#chatgpt-login` の文が「Continue with ChatGPT」。`window.open` を偽物に差し替えて押す → 偽物のタブの行き先が `http://127.0.0.1:9/api/accounts/authorize` で始まり、`#settings-msg` に「新しいタブ」。
  - `check_settings_chatgpt_logged_in`：`fake_login` → 「st…@example.com」があり「student@」がない。［ログアウト］が見える。`chatgpt` の丸を押す → `.env` に `RUDINEX_OPENAI_AUTH=chatgpt`、モデルの帯の見出し「OpenAI（ChatGPT プラン）」と `gpt-6.2-sol`。
  - `check_chatgpt_login_notice`：`fake_login` と `.env` を chatgpt にして開き、知らせ `chatgpt_login`（`ok`、`plan`）→ `#plan-notice` が開き、Manage usage のリンクが `USAGE_URL`。［わかりました］で閉じる。
  - `check_plan_cost`：同じ準備で `gpt-6-luna` を選び、`usage`（`plan: True`、料金 0）を流す → ロボットの札「モデル：ChatGPT プラン」、帯のリンクの文「Manage usage」と行き先 `USAGE_URL`、ロボットのパネルの表とループのパネルに「プラン」。
  - `check_plan_error_link`：`error`（`link` 付き）→ チャットに「Manage usage」のリンク（`target=_blank`、行き先 `USAGE_URL`）。
  - 柵のパネルの「柵がしていること」に「ChatGPT」が入る（今ある `check_guard_panel` に1行足す）。

- [ ] **Step 2:** 5つの確認を名前で動かす → NG

- [ ] **Step 3: 実装**（見え方は設計書 §5 のとおり）
  - ［設定］の「OpenAI API キー」の欄を「OpenAI へのつなぎ方」の欄にし、2つの丸の下に、それぞれキーの行とログインの行を置く。注意書き（5時間枠、ChatGPT 側の切り方）は §5 の文。
  - ［Continue with ChatGPT］は、クリックのその場で `window.open("about:blank", "_blank")` を開き、`opener` を切ってから、`/chatgpt/login` の URL に向ける。開けなかったら（`null`）、`#settings-msg` に URL のリンクを出す。
  - 知らせ `chatgpt_login`：状態を読み直し、`#settings-msg` に `message`。`ok` と `plan` なら `#plan-notice` を開く。
  - モデルの帯：OpenAI の欄の見出しを、つなぎ方で「OpenAI（API キー）」か「OpenAI（ChatGPT プラン）」に。
  - 「プランのモデルか」は1つの関数（OpenAI のモデルで、`S.auth.openai_method === "chatgpt"`）。ロボットの札、`connectionText`、`updatePriceLink`（文と `title` を変える）が使う。
  - 料金：1行の料金は `u.plan` なら「プラン」。指示ごとの合計は、プランの行があり円が 0 なら「プラン」、円もあれば「推定 ¥… ＋ プラン」。
  - エラーの知らせに `link` があれば、注意の中に `a.btn.primary`（`target=_blank`、`rel=noopener noreferrer`）を足す。
  - `GUARD_DOES` のキーの行に「ChatGPT のログイン情報（トークン）」を足す。

- [ ] **Step 4:** 部屋の確認をすべて動かす（出力はファイルに書き、OK と NG を数える）→ 70 個すべて OK（`file_written_diff` がゆらいだら、それだけを3回動かす）。`uv run pytest -q` → PASS

- [ ] **Step 5: コミット** `feat: 画面に ChatGPT のログイン、プランの案内、料金の「プラン」、上限のリンクを出す`

---

### Task 6: 説明と、本物での確認

**Files:**
- Modify: `README.md`（「AI へのつなぎ方」に ChatGPT のプラン、コードを読む表に `chatgpt.py`、柵の行）
- Modify: `.env.example`（`RUDINEX_OPENAI_AUTH` の行）
- Create（git の管理外）: `dev/out/live/chatgpt_once.py`

- [ ] **Step 1: README と .env.example を書く**（設計書 §7。README には：使い方、トークンの置き場所 `~/.config/rudinex/chatgpt.json`、ログアウトと ChatGPT 側の切り方、Plus の5時間枠、規約の条件（無料、手元、Rudinex を名乗る、ほかのツールの窓口にしない）、学ぶ人向けのログインの流れ、同時に2つ動かすとまれにログインし直しが要ること）。stop-ai-slop-jp で書いた文を監査する。

- [ ] **Step 2: テストと部屋の確認** `uv run pytest -q` → PASS

- [ ] **Step 3: コミットと push** `docs: ChatGPT のプランでのつなぎ方を README に書く`

- [ ] **Step 4: 本物（最後のレビューと直しのあと）**
  - `uv run python dev/serve.py start` で起動し、ユーザーに画面の［Continue with ChatGPT］からログインしてもらう（保存した client_id での2回目の流れ）。戻りのページ、案内のダイアログ、［設定］の表示を確かめる。
  - `chatgpt_once.py`（`guard_once.py` と同じ作り）：`RUDINEX_OPENAI_AUTH=chatgpt`、`gpt-6-luna` で「hello.txt に挨拶を書いて」（承認は自動で許可）→ 道具が動き、`usage` の知らせが `plan: True`。同じ履歴で、Gemini で1手番動かしてから ChatGPT に切り替えて続ける → 通る。知らせとファイルにトークンが出ない。`~/.config/rudinex/chatgpt.json` が 0600。
