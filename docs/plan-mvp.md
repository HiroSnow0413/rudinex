# Rudinex MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ブラウザの「ハーネスの部屋」（ドット絵）でエージェントの中身を見ながら、workspace の中でアプリを作れる教育用エージェント Rudinex の MVP を作る。

**Architecture:** 標準ライブラリの `http.server` で手元のPCだけのサーバーを立て、エージェントは別スレッドで動かす。サーバーからの知らせは SSE で画面に流し、承認は画面から POST で返す。会話の履歴は Rudinex 独自の dict で持ち、Gemini の形への変換は `brain.py` の中だけで行う。

**Tech Stack:** Python 3.11+、google-genai 3.6+、python-dotenv、pytest（開発用のみ）、素の HTML/CSS/JS、Gemini の画像生成で作るドット絵の PNG。

**Spec:** `docs/design.md`

## Global Constraints

- 実行時の依存は `google-genai>=3.6` と `python-dotenv` の2つだけ。pytest は `[dependency-groups] dev` に入れる。
- `requires-python = ">=3.11"`。ビルドは hatchling。パッケージは `rudinex/` 直下に置く（src/ を挟まない）。コマンドは `rudinex = "rudinex.server:main"`。
- 認証情報をコードに書かない。`load_dotenv()` のあと `genai.Client()` を引数なしで作る。
- 既定のモデルは `gemini-3.8-flash`。`RUDINEX_MODEL` で変えられる。`.env.example` は `GOOGLE_CLOUD_LOCATION=global`。
- サーバーが待ち受けるのは `127.0.0.1` だけ。既定のポートは 8765。
- 画面の文言とコードのコメントは日本語。
- 画面は外部の CDN やビルドの手順に頼らない。
- 公開リポジトリなので、学校名、学生のプロジェクトID、個人情報を書かない。

## Review Focus

1. Windows の受講者が `run_command` を使う場合：cmd.exe の出力が cp932 でも落ちずに、読める形で返ること（`encoding="utf-8", errors="replace"`）。システムプロンプトに OS の種類が入っていること。
2. 実行中に画面を再読み込みした場合：`/state` から履歴、累計、承認待ちのカードが描き直され、承認を待ったまま固まらないこと。
3. 承認を待っている間に停止ボタンを押した場合：承認待ちはすべて「拒否」として解け、ループは次のステップに入る前に止まること。
4. 認証の設定がない、またはプロジェクトが違う場合：Python のトレースバックではなく、日本語の案内（`gcloud auth application-default login` や `.env` の確認）が画面に出ること。
5. AI が存在しないツール名や、引数が足りない呼び出しを返した場合：例外で止まらず、エラー文を結果として返してループが続くこと。

---

### Task 1: 土台（pyproject、.gitignore、.env.example、LICENSE、git）

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `LICENSE`, `rudinex/__init__.py`, `rudinex/__main__.py`

**Interfaces:**
- Produces: パッケージ `rudinex`（`__version__ = "0.1.0"`）。`python -m rudinex` は `rudinex.server.main()` を呼ぶ（server.py は Task 6 で作る）。

- [ ] **Step 1:** `git init -b main` を実行し、`git remote add origin https://github.com/HiroSnow0413/rudinex.git` でリモートを設定する。
- [ ] **Step 2:** `pyproject.toml` を書く（Global Constraints の値）。`.gitignore` には次を入れる：`.env`、`.venv/`、`__pycache__/`、`_spike/`、`.DS_Store`、`workspace/*`、`!workspace/AGENTS.md`、`!workspace/skills/`、`workspace/skills/*`、`!workspace/skills/weather-app.md`、`!workspace/skills/todo-app.md`。
- [ ] **Step 3:** `.env.example` を書く。方式A（Vertex AI + ADC：`GOOGLE_GENAI_USE_VERTEXAI=true`、`GOOGLE_CLOUD_PROJECT=your-project-id`、`GOOGLE_CLOUD_LOCATION=global`）を有効にし、方式B（`GOOGLE_GENAI_USE_VERTEXAI=false`、`GEMINI_API_KEY=`）と `GOOGLE_APPLICATION_CREDENTIALS` はコメントで載せる。`RUDINEX_MODEL=gemini-3.8-flash` も書く。
- [ ] **Step 4:** `LICENSE` に MIT License（`Copyright (c) 2026 HiroSnow0413`）を書く。
- [ ] **Step 5:** `uv sync` を実行してから、`xattr -w com.dropbox.ignored 1 .venv` を実行する。`uv run python -c "import rudinex; print(rudinex.__version__)"` を実行し、`0.1.0` と出ることを確かめる。
- [ ] **Step 6:** コミットする（`docs/` も含める）。

### Task 2: 安全装置（safety.py）

**Files:**
- Create: `rudinex/safety.py`
- Test: `tests/test_safety.py`

**Interfaces:**
- Produces:
  - `class SandboxError(Exception)`
  - `resolve_in_workspace(workspace: Path, path: str) -> Path`：workspace の外を指すときは `SandboxError` を出す。
  - `make_diff(path: str, old: str, new: str) -> str`：unified diff を返す。新しいファイルなら `old=""`。
  - `class Approvals(emit: Callable[[str, dict], None])`
    - `.ask(agent: str, kind: str, detail: dict) -> bool`：`emit("approval_request", {"id", "agent", "kind", "detail"})` を呼び、答えが届くまで止まる。
    - `.answer(request_id: str, ok: bool) -> None`
    - `.cancel_all() -> None`：待っているものを全部「拒否」で解く。
    - `.pending() -> list[dict]`：再読み込みしたときの描き直し用。

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_inside_ok(tmp_path):
    assert resolve_in_workspace(tmp_path, "a/b.txt") == (tmp_path / "a/b.txt").resolve()

@pytest.mark.parametrize("bad", ["../x", "/etc/passwd", "a/../../x"])
def test_outside_rejected(tmp_path, bad):
    with pytest.raises(SandboxError):
        resolve_in_workspace(tmp_path, bad)

def test_symlink_escape_rejected(tmp_path):
    (tmp_path / "link").symlink_to(tmp_path.parent)
    with pytest.raises(SandboxError):
        resolve_in_workspace(tmp_path, "link/x")

def test_diff_shows_change():
    d = make_diff("a.txt", "hello\n", "world\n")
    assert "-hello" in d and "+world" in d

def test_approvals_answer_and_cancel():
    events = []
    ap = Approvals(lambda name, data: events.append(data))
    t = threading.Thread(target=lambda: events.append(ap.ask("main", "run_command", {"command": "ls"})))
    t.start(); wait_until(lambda: len(events) == 1)
    ap.answer(events[0]["id"], True); t.join(2)
    assert events[-1] is True
    t = threading.Thread(target=lambda: events.append(ap.ask("sub", "write_file", {})))
    t.start(); wait_until(lambda: len(ap.pending()) == 1)
    ap.cancel_all(); t.join(2)
    assert events[-1] is False and ap.pending() == []
```

（`wait_until` はテストファイルの中の小さな補助関数。0.01 秒ごとに条件を見て、最長 2 秒待つ。）

- [ ] **Step 2:** `uv run pytest tests/test_safety.py -v` を実行し、import エラーで失敗することを確かめる。
- [ ] **Step 3:** `safety.py` を実装する。パスは `(workspace / path).resolve()` を `workspace.resolve()` と `is_relative_to` で比べる。承認は、1件ごとに `threading.Event` と結果を持つ dict を使う。id は `uuid4().hex[:8]`。`run_command` の限界（コマンド自体はPC全体に触れる）をコメントに書く。
- [ ] **Step 4:** テストを実行し、すべて PASS することを確かめる。
- [ ] **Step 5:** コミットする。

### Task 3: 手足（tools.py）

**Files:**
- Create: `rudinex/tools.py`
- Test: `tests/test_tools.py`

**Interfaces:**
- Consumes: Task 2 の `resolve_in_workspace`、`make_diff`、`SandboxError`
- Produces:
  - `@dataclass ToolEnv(workspace: Path, ask: Callable[[str, dict], bool], settings: dict, emit: Callable[[str, dict], None], agent: str = "main")`
    - `ask(kind, detail)` は、agent の名前をすでに束ねた承認の関数。
    - `settings["confirm_write"]: bool`
  - `DECLARATIONS: list[dict]`：各要素は `{"name", "description", "parameters": JSON Schema}` の形。モデルの種類に依存しない。順番は list_files, read_file, write_file, run_command, use_skill, delegate。
  - `load_skills(workspace: Path) -> dict[str, dict]`：`{name: {"description": str, "body": str}}`
  - `run_tool(name: str, args: dict, env: ToolEnv) -> str`：例外を外に出さず、失敗は `"エラー: ..."` の文字列で返す。`delegate` はここでは扱わない（agent.py が横取りする）。
  - 定数：`MAX_RESULT_CHARS = 10_000`、`COMMAND_TIMEOUT = 60`

- [ ] **Step 1: 失敗するテストを書く**

```python
def env(tmp_path, approve=True, confirm=True):
    return ToolEnv(tmp_path, ask=lambda k, d: approve, settings={"confirm_write": confirm}, emit=lambda n, d: None)

def test_write_then_read(tmp_path):
    assert "書き込みました" in run_tool("write_file", {"path": "a.txt", "content": "hi"}, env(tmp_path))
    assert run_tool("read_file", {"path": "a.txt"}, env(tmp_path)) == "hi"

def test_write_denied(tmp_path):
    out = run_tool("write_file", {"path": "a.txt", "content": "hi"}, env(tmp_path, approve=False))
    assert "拒否" in out and not (tmp_path / "a.txt").exists()

def test_outside_path_is_error_not_exception(tmp_path):
    assert run_tool("read_file", {"path": "../x"}, env(tmp_path)).startswith("エラー")

def test_run_command_denied_does_not_run(tmp_path):
    out = run_tool("run_command", {"command": "echo hi > made.txt"}, env(tmp_path, approve=False))
    assert "拒否" in out and not (tmp_path / "made.txt").exists()

def test_run_command_stdin_closed(tmp_path):
    out = run_tool("run_command", {"command": f'"{sys.executable}" -c "input()"'}, env(tmp_path))
    assert "EOFError" in out   # 入力待ちで止まらない

def test_long_result_truncated(tmp_path):
    (tmp_path / "big.txt").write_text("x" * 20_000)
    out = run_tool("read_file", {"path": "big.txt"}, env(tmp_path))
    assert len(out) < 10_500 and "切り詰め" in out

def test_unknown_tool_and_missing_args(tmp_path):
    assert run_tool("nope", {}, env(tmp_path)).startswith("エラー")
    assert run_tool("read_file", {}, env(tmp_path)).startswith("エラー")

def test_skills_frontmatter(tmp_path):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills/w.md").write_text("---\nname: weather-app\ndescription: 天気アプリの作り方\n---\n本文です\n")
    assert load_skills(tmp_path) == {"weather-app": {"description": "天気アプリの作り方", "body": "本文です\n"}}
    assert "本文です" in run_tool("use_skill", {"name": "weather-app"}, env(tmp_path))
```

- [ ] **Step 2:** テストを実行し、失敗することを確かめる。
- [ ] **Step 3:** `tools.py` を実装する。
  - `run_command` は `subprocess.run(command, shell=True, cwd=workspace, stdin=DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=COMMAND_TIMEOUT)`。終了コード、stdout、stderr をまとめて返す。
  - `write_file` は、`confirm_write` がオンのときだけ `ask("write_file", {"path", "diff"})` を呼ぶ。`run_command` は毎回 `ask("run_command", {"command"})` を呼ぶ。
  - `SandboxError` は `emit("sandbox_blocked", {"agent", "path"})` してからエラー文で返す。
  - `use_skill` は `emit("skill_loaded", {"agent", "name", "chars"})` してから本文を返す。
  - フロントマターは `---` で囲まれた中の `key: value` を自前で読む。
- [ ] **Step 4:** テストを実行し、PASS することを確かめる。
- [ ] **Step 5:** コミットする。

### Task 4: 頭脳（brain.py）

**Files:**
- Create: `rudinex/brain.py`
- Test: `tests/test_brain.py`

**Interfaces:**
- Consumes: Task 3 の `load_skills`、`DECLARATIONS`
- Produces:
  - 履歴の形：
    - `{"role": "user", "text": str}`
    - `{"role": "assistant", "text": str, "tool_calls": [{"name": str, "args": dict}], "raw": types.Content | None}`
    - `{"role": "tool", "name": str, "result": str}`
  - `model_name() -> str`（`RUDINEX_MODEL`、既定 `gemini-3.8-flash`）
  - `PRICES: dict[str, tuple[float, float, float] | None]`：100万トークンあたりの（入力, キャッシュされた入力, 出力）のドル。`USD_TO_JPY = 150.0`（「授業の前に更新」とコメントを付ける）
  - `build_system_prompt(workspace: Path) -> list[dict]`：`[{"kind": "rules" | "agents_md" | "skills_index", "label": str, "text": str}]`
  - `to_contents(history: list[dict]) -> list[types.Content]`
  - `call_model(system: list[dict], history: list[dict], tools: list[dict]) -> dict`：`{"text", "tool_calls", "raw", "usage": {"input", "cached", "output", "thoughts"}}`
  - `cost_usd(usage: dict, model: str) -> float | None`
  - `class BrainError(Exception)`：画面に出せる日本語の案内を持つ。

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_to_contents_groups_tool_results_and_keeps_raw():
    raw = types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name="list_files", args={}), thought_signature=b"sig")])
    h = [{"role": "user", "text": "hi"},
         {"role": "assistant", "text": "", "tool_calls": [{"name": "list_files", "args": {}}], "raw": raw},
         {"role": "tool", "name": "list_files", "result": "a.txt"}]
    c = to_contents(h)
    assert [x.role for x in c] == ["user", "model", "user"]
    assert c[1] is raw                                     # 思考の署名を失わない
    assert c[2].parts[0].function_response.name == "list_files"

def test_cost_uses_cache_rate(monkeypatch):
    monkeypatch.setitem(PRICES, "m", (1.0, 0.1, 10.0))
    usage = {"input": 1_000_000, "cached": 500_000, "output": 100_000, "thoughts": 100_000}
    assert cost_usd(usage, "m") == pytest.approx(0.5 * 1.0 + 0.5 * 0.1 + 0.2 * 10.0)
    assert cost_usd(usage, "unknown-model") is None

def test_system_prompt_sections(tmp_path):
    (tmp_path / "AGENTS.md").write_text("ルールA")
    kinds = [s["kind"] for s in build_system_prompt(tmp_path)]
    assert kinds[:2] == ["rules", "agents_md"]
```

- [ ] **Step 2:** テストを実行し、失敗することを確かめる。
- [ ] **Step 3:** 料金を確かめる。`gemini-3.8-flash` と `gemini-3.5-flash-lite` の Vertex AI の標準単価（入力、キャッシュされた入力、出力。思考トークンの扱いも）を公式の料金ページで確かめる（Web 検索の extended モードか、ask-gemini スキルを使う）。確かめられた値だけを `PRICES` に入れ、確かめた日をコメントに書く。確かめられなければ `None` にする。
- [ ] **Step 4:** `brain.py` を実装する。
  - `GenerateContentConfig(system_instruction=..., tools=[Tool(function_declarations=[FunctionDeclaration(name, description, parameters_json_schema=...)])], automatic_function_calling=AutomaticFunctionCallingConfig(disable=True))` を使う。
  - 続いている tool の要素は、1つの `Content(role="user")` の `Part.from_function_response` にまとめる。
  - 基本ルールには次を入れる：日本語で答える、workspace の外は触れない、OS の種類（`platform.system()`）、§6.9 のアプリの方針（サーバーを立てない、pip install しない、入力待ちのプログラムは人に実行を任せる）。
  - `genai.Client()` は初めて呼ぶときに作る。認証のエラー（`google.auth.exceptions.DefaultCredentialsError` と、API の 401/403/404）は、`BrainError` の日本語の案内に変える。
- [ ] **Step 5:** テストを実行し、PASS することを確かめる。
- [ ] **Step 6:** コミットする。

### Task 5: 制御ループ（agent.py）

**Files:**
- Create: `rudinex/agent.py`
- Test: `tests/test_agent.py`

**Interfaces:**
- Consumes: Task 2 の `Approvals`、Task 3 の `ToolEnv` / `run_tool` / `DECLARATIONS`、Task 4 の `build_system_prompt` / `call_model` / `cost_usd` / `model_name` / `USD_TO_JPY` / `BrainError`
- Produces:
  - `MAX_STEPS = 10`、`SUB_MAX_STEPS = 5`
  - `run_agent(instruction: str, history: list[dict], *, emit, approvals, settings: dict, stop: threading.Event, workspace: Path, agent: str = "main", max_steps: int = MAX_STEPS, call=None) -> str`
    - `call` が None なら `brain.call_model` を使う（テストでは偽物を渡す）。
    - `history` はその場で書き足す。
  - 知らせ（`emit(name, data)`。data には必ず `agent` を入れる）：
    - `step {step, max_steps}`
    - `thinking {}`
    - `usage {step, input, cached, output, thoughts, cost_usd, cost_jpy}`
    - `context {sections: [{kind, label, tokens}], total, history: [...]}`
    - `assistant_text {text}`
    - `tool_start {name, args}`
    - `tool_end {name, result}`
    - `sub_start {task}`
    - `sub_end {result}`
    - `done {text}`
    - `limit {}`
    - `stopped {}`
    - `error {message}`
    - （`skill_loaded` と `sandbox_blocked` は tools から、`approval_request` は Approvals から出る）

- [ ] **Step 1: 失敗するテストを書く**（`call` には、決めた返事を順番に返す偽物を渡す）

```python
def test_tool_then_answer(tmp_path):
    replies = iter([reply(tool_calls=[{"name": "list_files", "args": {}}]), reply(text="できました")])
    h = []
    out = run_agent("やって", h, **deps(tmp_path), call=lambda s, hist, t: next(replies))
    assert out == "できました"
    assert [x["role"] for x in h] == ["user", "assistant", "tool", "assistant"]

def test_step_limit(tmp_path):
    events = []
    always_tool = lambda s, h, t: reply(tool_calls=[{"name": "list_files", "args": {}}])
    run_agent("x", [], **deps(tmp_path, events), call=always_tool, max_steps=3)
    assert [e for e in events if e[0] == "step"][-1][1]["step"] == 3 and events[-1][0] == "limit"

def test_stop_before_next_step(tmp_path):
    d = deps(tmp_path); d["stop"].set()
    run_agent("x", [], **d, call=lambda *a: pytest.fail("呼ばれてはいけない"))

def test_delegate_runs_child_with_fresh_history(tmp_path):
    seen = []
    def call(s, hist, tools):
        seen.append((len(hist), [t["name"] for t in tools]))
        if len(seen) == 1: return reply(tool_calls=[{"name": "delegate", "args": {"task": "調べて"}}])
        if len(seen) == 2: return reply(text="子の報告")
        return reply(text="親の答え")
    h = []
    run_agent("x", h, **deps(tmp_path), call=call)
    assert seen[1][0] == 1 and "delegate" not in seen[1][1]   # 子は空の履歴に task だけ。孫は作れない
    assert h[2] == {"role": "tool", "name": "delegate", "result": "子の報告"}
```

（`reply(text="", tool_calls=())` は、`usage` を全部 0 にした返事の dict を作る補助関数。`deps(tmp_path, events=None)` は、emit、Approvals、`settings={"confirm_write": False}`、`stop=threading.Event()`、workspace を入れた dict を作る補助関数。）

- [ ] **Step 2:** テストを実行し、失敗することを確かめる。
- [ ] **Step 3:** `run_agent` を、design.md §6.1 の擬似コードどおりの for ループで実装する。
  - 子のエージェントは同じ `run_agent` を、`history=[]`、`agent="sub"`、`max_steps=SUB_MAX_STEPS` で呼ぶ。ツールの宣言からは `delegate` を除く。
  - コンテキストの内訳は、システムプロンプトの各部分と、履歴の種類（会話、ツールの結果、読み込んだスキル＝`use_skill` の結果）ごとの文字数の比率で、`usage["input"]` を割り振る。
  - `BrainError` を受けたら、`error` を emit して終わる。
- [ ] **Step 4:** テストを実行し、PASS することを確かめる。
- [ ] **Step 5:** コミットする。

### Task 6: 窓口（server.py）

**Files:**
- Create: `rudinex/server.py`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: Task 2 の `Approvals`、Task 5 の `run_agent`、Task 4 の `model_name`
- Produces:
  - `main(argv: list[str] | None = None) -> None`：`--port`（既定 8765）、`--no-browser`
  - `make_server(port: int, workspace: Path, token: str) -> ThreadingHTTPServer`（テストで使う）
  - ルート：
    - `GET /`
    - `GET /img/<name>`
    - `GET /events?token=`
    - `GET /state`
    - `POST /chat {text}`
    - `POST /approve {id, ok}`
    - `POST /stop`
    - `POST /reset`
    - `POST /settings {confirm_write}`
  - POST と `/state` には `X-Rudinex-Token` ヘッダーを求める。
  - `/state` は `{history（raw を除く）, totals, settings, running, pending_approvals, model}` を返す。

- [ ] **Step 1: 失敗するテストを書く**（サーバーをスレッドで起動し、`http.client` で叩く）

```python
def test_rejects_bad_host(srv):      assert get(srv, "/", host="evil.example:8765").status == 403
def test_rejects_missing_token(srv): assert post(srv, "/chat", {"text": "x"}, token=None).status == 403
def test_state_with_token(srv):      assert json.loads(get(srv, "/state", token=TOKEN).read())["running"] is False
def test_img_traversal(srv):         assert get(srv, "/img/../server.py").status in (403, 404)
def test_events_need_query_token(srv): assert get(srv, "/events?token=wrong").status == 403
```

- [ ] **Step 2:** テストを実行し、失敗することを確かめる。
- [ ] **Step 3:** `server.py` を実装する。
  - セッションは1つで、history、totals、settings、stop、approvals を持つ。
  - 知らせは、接続中の SSE の購読者ごとの `queue.Queue` に配る。
  - `/chat` は実行中なら 409 を返す。そうでなければ `run_agent` を daemon スレッドで動かす。
  - `/stop` は `stop.set()` と `approvals.cancel_all()` を行う。
  - 起動するときは、`load_dotenv()`、workspace（`Path.cwd() / "workspace"`）の作成、`secrets.token_urlsafe(16)` によるトークンの作成を行い、`webbrowser.open(f"http://127.0.0.1:{port}/?token=...")` でブラウザを開く。ターミナルにも URL を出す。
  - workspace の中のファイルは配らない（design.md §6.6）。
- [ ] **Step 4:** テストを実行し、PASS することを確かめる。
- [ ] **Step 5:** コミットする。

### Task 7: ドット絵の部屋（web/img/）

**Files:**
- Create: `rudinex/web/img/office.png`

- [ ] **Step 1:** nano-banana スキルで `_spike/office_v1.png` を編集し、机の上の紙の束だけを消した版を作る（紙の束は、Context の量に応じて画面の側で描くため）。ほかは変えない。文字は入れない。
- [ ] **Step 2:** Read ツールで開き、紙の束が消えていること、ほかの部品（ドア、STOP、柵、貼り紙、ロボット、指示書、床の矢印、本棚、同僚、道具箱、本、クリップボード）が残っていることを確かめる。
- [ ] **Step 3:** `rudinex/web/img/office.png` に置き、各部品の位置（画像の幅と高さに対する % の矩形）を測って、Task 8 で使うメモにする。
- [ ] **Step 4:** コミットする。

### Task 8: 画面（web/index.html）

**Files:**
- Create: `rudinex/web/index.html`

**Interfaces:**
- Consumes: Task 6 のルート、Task 5 / 3 / 2 の知らせ、Task 7 の画像と部品の位置

- [ ] **Step 1:** frontend-design スキルを読み込み、design.md §6.8 の配置で画面を作る。
  - 構成：ヘッダー（モデル名、累計トークン、円とドル、停止、会話のリセット、書き込み確認の切り替え）、部屋、部品の説明パネル、チャット。
  - 部品は `office.png` の上に % で置いた透明のボタンで作る（ホバーで説明、クリックで中身）。
  - 動き：考え中の吹き出し、道具箱の上にツール名、STOP の点滅、柵の赤、同僚の吹き出し、床の「Step n/10」、机の上の紙の山（高さは Context のトークン数に比例）。
  - Memory と Evaluator は灰色の幕で覆い、「改造して足してみよう」と出す。
  - 承認カードには差分（+ と − の色分け）か、コマンドを出す。親と子のどちらが求めているかも出す。
  - 起動したら `/state` で描き直してから、`EventSource('/events?token=')` で知らせを受け取る。トークンは `location.search` から取る。
- [ ] **Step 2:** `--no-browser` でサーバーを起動し、webapp-testing スキル（Playwright）でページを開く。偽の知らせ（`step`、`tool_start`、`approval_request`、`skill_loaded`、`sub_start`）を流して、スクリーンショットで各部品の動きを確かめる。画像を開いて目で確認する。
- [ ] **Step 3:** コミットする。

### Task 9: workspace のサンプル、README、本物のモデルでの確認

**Files:**
- Create: `workspace/AGENTS.md`, `workspace/skills/weather-app.md`, `workspace/skills/todo-app.md`, `README.md`

- [ ] **Step 1:** `AGENTS.md` を書く（§6.9 の方針、日本語で短く）。スキルを2つ書く。
  - お天気アプリ：HTML・CSS・JS で作り、Open-Meteo を API キーなしで使い、ファイルを開いて確かめる。
  - ToDo アプリ：HTML と localStorage で作る。
- [ ] **Step 2:** `README.md` を書く。内容は次のとおり。
  - コンセプトと名前の由来
  - 部屋の画像
  - セットアップ（uv / pip、方式A：ADC、方式B：API キー）
  - 授業での使い方
  - 安全について（run_command の限界）
  - 改造のヒント（Memory と Evaluator を足す）
  - 寄付（Stripe のリンクを入れる場所）
  - ライセンス
  - 書き終えたら、stop-ai-slop-jp スキルでチェックする。
- [ ] **Step 3:** ユーザーに ADC のログインをしてもらい、`.env` を用意する。`uv run rudinex` で「天気アプリを作って」と頼み、次の5点を確かめる。
  - スキルの読み込み
  - 書き込みの承認
  - コマンドの承認
  - 料金の表示
  - サブエージェント（「調べ物をサブエージェントに任せて」と頼む）
- [ ] **Step 4:** `uv run pytest -v` がすべて PASS することを確かめる。そのうえでコミットする。push はユーザーに確認してから行う。
