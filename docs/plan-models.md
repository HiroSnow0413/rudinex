# モデルを足す Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** OpenAI の Responses API で2つ目の頭脳をつなぎ、上の帯で Gemini と OpenAI のモデルを選べるようにする。ローカル LLM は「将来対応予定」として、選べない枠だけを置く。

**Architecture:** `rudinex/brain_openai.py` に、履歴を Responses API の `input` に変える関数と、標準ライブラリ（urllib）で `/v1/responses` を呼ぶ関数を置く。`brain.call_model` がモデルの名前（`gpt-` で始まるか）で振り分ける。返り値の形は Gemini と同じ `{text, tool_calls, raw, usage, finish_reason}` なので、agent.py は変えない。

**Tech Stack:** Python 3.12 標準ライブラリ（urllib.request、json、http.server はテストの偽サーバー）、google-genai、vanilla JS、pytest、Playwright。

**Spec:** docs/design-models.md

## Global Constraints

- 返事、画面の文、コメントは日本語。公開リポジトリなので、学校名、学生のプロジェクトID、個人情報、API キーを書かない。`.env` はコミットしない。
- OpenAI のモデルは `gpt-6.1-sol`（2.00, 0.10, 10.00）と `gpt-6-luna`（0.10, 0.01, 0.50）。料金は 100 万トークンあたりのドル（入力、キャッシュ、出力）。料金表の URL は `https://developers.openai.com/api/docs/pricing`。
- 会社は名前で決める：`gpt-` で始まれば `"openai"`、ほかは `"gemini"`。
- 送る JSON：`model`、`instructions`、`input`、`tools`（`{"type": "function", "name", "description", "parameters"}`）、`store: false`、`include: ["reasoning.encrypted_content"]`。ストリームは使わない。待つのは `brain.TIMEOUT_SECONDS`。
- `raw` は `{"model": モデル名, "output": output}`。同じモデルに送るときだけ `raw["output"]` をそのまま並べる。
- キー（`OPENAI_API_KEY`）は画面にも知らせにも入れない。画面には末尾4文字だけ。
- ローカル LLM は選べない（`disabled`）。
- テストは `uv run pytest`（今 365 件）。部屋の確認は `uv run --with playwright==1.61.0 python dev/check_room.py`（今 58 個。出力はファイルに書いて OK/NG を数える）。
- main に直接コミットする。コミットの最後に `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。

## Review Focus

1. Gemini の返事（`types.Content`）が入った履歴を OpenAI に送るとき、`id` のない道具の呼び出しと結果に、同じ順で同じ `call_id` が付く（ずれると OpenAI が 400 を返す）。
2. OpenAI の `raw`（dict）が入った履歴を Gemini に送るとき、`to_contents` が `raw` をそのまま送らずに作り直す（今は `raw` があれば必ずそのまま送っている）。
3. OpenAI の返事の `arguments` が JSON として読めない、`output` に文章も道具もない、`usage` がない、`status` が `incomplete`、のどれでも例外にならない。
4. HTTP のエラーの本文が JSON でない（HTML のエラーページなど）ときも、BrainError の日本語の案内になる。
5. キーが `/state`、SSE の知らせ、BrainError の文、テストの出力に出ない。

---

### Task 1: Responses API の部品（rudinex/brain_openai.py）

**Files:**
- Create: `rudinex/brain_openai.py`
- Test: `tests/test_brain_openai.py`

**Interfaces:**
- Consumes: `brain.BrainError`、`brain.TIMEOUT_SECONDS`（brain_openai が brain を import する。brain は brain_openai を `call_model` の中で import する）
- Produces:
  - `BASE_URL = "https://api.openai.com/v1"`（テストは monkeypatch で偽サーバーに向ける）
  - `to_input(history: list[dict], model: str) -> list[dict]`
  - `call_openai(system: list[dict], history: list[dict], tools: list[dict], model: str) -> dict`（返り値は brain.call_model と同じ形）

- [ ] **Step 1: Write the failing tests**

偽サーバー：テストの中で `http.server.ThreadingHTTPServer` を 127.0.0.1:0 に立て、届いた本文とヘッダーを覚え、決めた状態コードと本文を返す fixture `fake`（`fake.reply(status, body)` で次の返事を決め、`fake.requests[-1]` で届いたものを読む）。`monkeypatch.setattr(brain_openai, "BASE_URL", fake.url)` と `monkeypatch.setenv("OPENAI_API_KEY", "sk-test-0000")`。

```python
def test_request_shape(fake):
    fake.reply(200, {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": "はい"}]}],
                     "usage": {"input_tokens": 50, "output_tokens": 30, "input_tokens_details": {"cached_tokens": 10},
                               "output_tokens_details": {"reasoning_tokens": 20}}})
    tools = [{"name": "list_files", "description": "一覧", "parameters": {"type": "object", "properties": {}, "required": []}}]
    out = call_openai([{"text": "台本1"}, {"text": "台本2"}], [{"role": "user", "text": "やって"}], tools, "gpt-6-luna")
    req = fake.requests[-1]
    assert req["path"] == "/responses" and req["headers"]["Authorization"] == "Bearer sk-test-0000"
    assert req["body"] == {"model": "gpt-6-luna", "instructions": "台本1\n\n台本2", "input": [{"role": "user", "content": "やって"}],
                           "tools": [{"type": "function", **tools[0]}], "store": False, "include": ["reasoning.encrypted_content"]}
    assert out["text"] == "はい" and out["tool_calls"] == [] and out["finish_reason"] is None
    assert out["usage"] == {"input": 50, "cached": 10, "output": 10, "thoughts": 20}
    assert out["raw"]["model"] == "gpt-6-luna"
```

ほかのテスト（名前と確かめること）：

- `test_no_tools_sends_no_tools`：道具が空なら `tools` を送らない。
- `test_tool_calls_parsed`：`function_call`（`call_id: "c1"`、`arguments: '{"path": "a.txt"}'`）→ `tool_calls == [{"name": "read_file", "args": {"path": "a.txt"}, "id": "c1"}]`。
- `test_bad_arguments_become_empty`：`arguments: "{oops"` → `args == {}`。
- `test_empty_output_and_incomplete`：`output: []`、`status: "incomplete"`、`incomplete_details: {"reason": "max_output_tokens"}`、`usage` なし → `text == ""`、`tool_calls == []`、`usage` はすべて 0、`finish_reason` に `incomplete` と `max_output_tokens`。
- `test_missing_key`：`OPENAI_API_KEY` なし → BrainError「OpenAI の API キーがありません」。偽サーバーには何も届かない。
- `test_errors_explained`（parametrize）：401 →「API キーが正しくありません（401）」、429 →「（429）」、404 →「モデルが見つかりません（404）」、400 と `{"error": {"message": "bad tool"}}` →「bad tool」、500 と本文 `<html>` → BrainError（「500」を含む）。どの文にもキーの値が入っていない。
- `test_unreachable`：`BASE_URL` を閉じたポートに → BrainError「つながりません」。
- `test_to_input_rebuilds_gemini_turn_with_ids`：Gemini の `types.Content` の `raw` を持つ assistant（道具の呼び出し2つ、`id` なし）と、続く tool 2つ → `function_call` の `call_id` が `call_1`、`call_2`、`function_call_output` も同じ順で `call_1`、`call_2`。文章があれば `{"role": "assistant", "content": text}` が先。
- `test_to_input_replays_same_model_raw`：`raw = {"model": "gpt-6-luna", "output": [{"type": "reasoning", "encrypted_content": "x"}, {"type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}"}]}` → model が `gpt-6-luna` なら `raw["output"]` がそのまま並ぶ。`gpt-6.1-sol` なら reasoning は送らず、作り直した `function_call`（`call_id: "c1"`）になる。

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_brain_openai.py -q`
Expected: FAIL（`ModuleNotFoundError: rudinex.brain_openai`）

- [ ] **Step 3: Implement**

docstring に「OpenAI の Responses API で AI を呼ぶ部分。標準ライブラリで JSON を送り、JSON を受け取る。将来のローカル LLM（Ollama など）も同じ形を持つので、BASE_URL を変えれば届く」。`urllib.request.Request(BASE_URL + "/responses", data=json.dumps(body).encode(), headers={"Authorization": ..., "Content-Type": "application/json"})`、`urlopen(req, timeout=brain.TIMEOUT_SECONDS)`。`HTTPError` は本文を読んで `error.message` を探し（JSON でなければ使わない）、状態コードで案内を選ぶ。`URLError` と `TimeoutError`（`socket.timeout`）は brain の Gemini と同じ文。

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest tests/test_brain_openai.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

`git commit -m "feat: OpenAI の Responses API で AI を呼ぶ部品（標準ライブラリだけ）"`

---

### Task 2: brain の振り分けとモデルと料金

**Files:**
- Modify: `rudinex/brain.py`（`MODELS`、`PRICES`、`PRICE_PAGES["openai"]`、`maker`、`openai_key_hint`、`call_model`、`to_contents`、モジュールの docstring）
- Test: `tests/test_brain.py`

**Interfaces:**
- Consumes: Task 1 の `brain_openai.call_openai`
- Produces: `maker(model: str) -> str`（`"openai"` か `"gemini"`）、`openai_key_hint() -> str | None`（Task 3 が使う）。`available_models()` は `["gemini-3.8-flash", "gemini-3.5-flash-lite", "gpt-6.1-sol", "gpt-6-luna"]`。

- [ ] **Step 1: Write the failing tests**

- `test_two_models_to_compare` を `test_models_from_two_makers` に書き換え：`available_models()` が上の4つ、`PRICES["gpt-6.1-sol"] == (2.00, 0.10, 10.00)`、`PRICES["gpt-6-luna"] == (0.10, 0.01, 0.50)`。
- `test_maker_by_name`：`maker("gpt-6-luna") == "openai"`、`maker("gemini-3.8-flash") == "gemini"`、`maker("my-model") == "gemini"`。
- `test_call_model_routes_openai`：`monkeypatch.setattr(brain_openai, "call_openai", lambda *a: {"marker": a[3]})` → `call_model([], [], [], "gpt-6-luna") == {"marker": "gpt-6-luna"}`。
- `test_to_contents_rebuilds_openai_raw`：assistant の `raw` が dict（OpenAI）、`text: "やあ"`、`tool_calls: [{"name": "list_files", "args": {}, "id": "c1"}]` → `Content(role="model")` で、文章と `function_call`（`id == "c1"`）を持つ。`raw` の dict はそのまま送らない。
- `test_openai_key_hint`：`OPENAI_API_KEY=sk-proj-abcd1234` → `"…1234"`、なければ None。
- `test_price_page_follows_model_and_auth_method` の `gpt-5.5` は `gpt-6-luna` に（URL は新しい公式の料金ページ）。

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_brain.py -q`
Expected: 新しいテストが FAIL

- [ ] **Step 3: Implement**

`PRICES` のコメントに「OpenAI の2つは 2026-11-27 に公式の料金ページ（Standard、272K 以下）をエージェントに読ませて得た値。人の目ではまだ確かめていない」。`call_model` の頭で `if maker(model or model_name()) == "openai": from rudinex import brain_openai; return brain_openai.call_openai(system, history, tools, model)`。`to_contents` は `isinstance(item.get("raw"), types.Content)` のときだけそのまま。

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`
Expected: すべて PASS

- [ ] **Step 5: Commit**

`git commit -m "feat: モデルの名前で Gemini と OpenAI を振り分ける"`

---

### Task 3: サーバー（OpenAI のキーと、モデルの会社）

**Files:**
- Modify: `rudinex/server.py`（`state()`、`_settings`）、`.env.example`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: Task 2 の `maker`、`openai_key_hint`
- Produces: `/state` の `makers: {model: "gemini"|"openai"}`、`auth.openai_key_hint`。`/settings` の `{"openai_key": str}`。

- [ ] **Step 1: Write the failing tests**

srv の fixture に `monkeypatch.delenv("OPENAI_API_KEY", raising=False)` を足す。

- `test_state_has_makers`：`makers["gpt-6-luna"] == "openai"`、`makers["gemini-3.8-flash"] == "gemini"`、`auth["openai_key_hint"] is None`。
- `test_openai_key_saved`：`{"openai_key": "sk-proj-Abc_123-xyz9"}` → 200、`.env` に `OPENAI_API_KEY=sk-proj-Abc_123-xyz9`、`/state` の `auth.openai_key_hint == "…xyz9"`、`/state` の本文にキーそのものがない。
- `test_openai_key_bad_form`：`"abc def"`、`"sk\nRUDINEX_MODEL=x"`、`123` → 400、`.env` なし。
- `test_openai_key_while_running`：`running = True` → 409。
- `test_settings_accepts_openai_model`：`{"model": "gpt-6-luna"}` → 200。

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_server.py -q`
Expected: 新しいテストが FAIL

- [ ] **Step 3: Implement**

`_settings` の「先に全部を確かめる」部分に、`openai_key` を足す（Gemini のキーと同じ `API_KEY_FORM`、動いている間は 409）。変えるところで `save_env(env_path, OPENAI_API_KEY=key)`。`.env.example` に OpenAI の区切り（`# OPENAI_API_KEY=ここにキーを書く`、画面の［設定］で入れられること、使った分だけ料金がかかること）。

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`
Expected: すべて PASS

- [ ] **Step 5: Commit**

`git commit -m "feat: OpenAI の API キーを［設定］から保存し、モデルの会社を画面に渡す"`

---

### Task 4: 画面（モデルの選択、ロボットの札と説明、［設定］）

**Files:**
- Modify: `rudinex/web/index.html`
- Test: `dev/check_room.py`

**Interfaces:**
- Consumes: Task 3 の `/state`（`makers`、`auth.openai_key_hint`）と `/settings`（`openai_key`）
- Produces: `#model` の `<optgroup label="Gemini">`、`<optgroup label="OpenAI">`、`<optgroup label="ローカル LLM（将来対応予定）">`（中に `disabled` の option）。`#openai-key`、`#save-openai-key`、`#openai-key-hint`。`fieldset#local-llm[disabled]`。

- [ ] **Step 1: Write the failing checks**

- `check_model_groups`：`#model optgroup` のラベルが `["Gemini", "OpenAI", "ローカル LLM（将来対応予定）"]`。ローカルの option は `disabled`。`gpt-6-luna` を選ぶと `session.settings["model"] == "gpt-6-luna"`、ロボットの札（`.tag[data-part="model"]`）が「モデル：OpenAI」。Gemini に戻すと「モデル：Gemini」。`select('model')` の説明に「つなぎ先：OpenAI（Responses API、API キー）」。
- `check_settings_openai_key`：［設定］に「OpenAI API キー」の区切り。形の悪いキーで案内。`sk-proj-CHECK_key-0123456789` を保存すると `#openai-key-hint` に「…6789」、入力欄が空、ページにキーそのものがない、`.env` に保存。`#local-llm` が `disabled` で、中に「将来対応予定」。凡例が「Gemini へのつなぎ方」。

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --with playwright==1.61.0 python dev/check_room.py model_groups settings_openai_key`
Expected: 2つとも NG

- [ ] **Step 3: Implement**

`renderState` でモデルの選択を `makers` から会社ごとに組み、最後にローカルの `optgroup` と `disabled` の option「Ollama、LM Studio（選べません）」。`updateModelTag()` を足し、モデルの選択が変わったときと `renderState` で呼ぶ。ロボットの説明に「つなぎ先：…」（Gemini は `S.auth.method` で Vertex AI か API キー）。［設定］は「AI へのつなぎ方」を「Gemini へのつなぎ方」に、「OpenAI API キー」と「ローカル LLM（将来対応予定）」の区切りを「Gemini API キー」のあとに足す。OpenAI のキーの保存は今の `saveSetting` を使う（案内「キーを保存しました。上の帯で OpenAI のモデルを選ぶと、このキーで動きます。」）。

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --with playwright==1.61.0 python dev/check_room.py > .superpowers/sdd/plan-models/room-all.txt 2>&1` のあと OK/NG を数える。
Expected: 60 個すべて OK

- [ ] **Step 5: Commit**

`git commit -m "feat: モデルの選択を会社ごとにまとめ、ロボットの札とつなぎ先、OpenAI のキーの設定を見せる"`

---

### Task 5: 文書と、本物の Gemini で途中から替える確認

**Files:**
- Modify: `README.md`、`docs/design.md`、`docs/design-editors.md`（§8 の3つ目）
- Modify: メモ `rudinex-release-checklist`（OpenAI の料金の目視確認を足す）

- [ ] **Step 1: 書き換える**

README：つなぎ方に OpenAI（API キー、料金、platform.openai.com で作る）、モデルの選択、ローカル LLM は将来対応予定、「コマンドの実行には限界があります」に API キーも環境変数と `.env` から読めること、「ほかのモデルを使う」の改造の案内を brain_openai.py に。design-editors §8 の3つ目に「OpenAI は API キーで。ローカル LLM は枠だけ（将来対応予定）。docs/design-models.md」。

- [ ] **Step 2: 本物の Gemini で、OpenAI の形の履歴から続ける**

dev/out/live/switch_once.py（git の管理外）：`raw` が OpenAI の dict で、`call_1` の名前の付いた `list_files` の呼び出しと結果を持つ履歴に、「いま見えたファイルの数を答えて」を足して `brain.call_model(..., "gemini-3.8-flash")` を呼ぶ。Expected：エラーにならず、文章が返る。料金は数円。

- [ ] **Step 3: Commit**

`git commit -m "docs: OpenAI のモデルを選べること、ローカル LLM は将来対応予定であることを書く"`
