# 上限を設定で変える Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 8つの上限（親と同僚の回数、道具の6つ）を［設定］から変えられるようにし、部屋でその値と、上限で止まったことが見えるようにする。

**Architecture:** 上限の表を `rudinex/limits.py` に1つだけ置く。値は `session.settings["limits"]` に持ち、制御ループと道具はそこから読む（なければ既定の値）。サーバーは起動のときに `.env` から読み、`/settings` で確かめてから `.env` に書く。画面は `/state` の表から入力欄を作る。

**Tech Stack:** Python 3.12 標準ライブラリ、python-dotenv、vanilla JS、pytest、Playwright（dev/check_room.py）。

**Spec:** docs/design-limits.md

## Global Constraints

- 返事、画面の文、コメントは日本語。公開リポジトリなので、学校名、学生のプロジェクトID、個人情報、API キーを書かない。`.env` はコミットしない。
- 上限の値は設計書 §5 の表のとおり（max_steps 10 / 1〜100、sub_max_steps 5 / 1〜50、result_chars 10000 / 1000〜100000、list_files 200 / 10〜5000、search_matches 100 / 10〜1000、line_chars 200 / 50〜500、search_file_mb 1 / 1〜100、command_seconds 60 / 5〜600）。
- 値は整数だけ。`bool`、小数、文字、範囲の外、知らない名前は断る。断る文は「<画面の名前>は <下>〜<上> <単位>で入れてください。」。
- 1つでも変な値があれば何も変えない。AI が動いている間は 409「AI が動いている間は、上限を変えられません」。
- 起動のとき `.env` の値が使えなければ、その上限だけ既定の値（起動は止めない）。
- 道具の説明書（DECLARATIONS）に上限の数を書かない。
- テストは `uv run pytest`（今 324 件）。部屋の確認は `uv run --with playwright==1.61.0 python dev/check_room.py`（今 55 個。出力はファイルに書いて OK/NG を数える）。
- main に直接コミットする。コミットの最後に `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。

## Review Focus

1. テストが `os.environ` に書いた `RUDINEX_MAX_STEPS` などが、次のテストの Session に漏れる（`save_env` は os.environ も変える）→ srv の fixture で8つの名前を `monkeypatch.delenv` しておく。
2. 同僚の回数：`_delegate` が `settings` の `sub_max_steps` を使う。親の `max_steps` を引き継がない。
3. 道具の結果の長さを一番小さい 1000 にしても、list_files、search_files、read_file の書き置きが上限の中に収まり、予算が負にならない。
4. 画面で範囲の外を入れたとき、入力欄が保存してある値に戻る（入れた値のまま残らない）。
5. `/settings` に `{"limits": "abc"}` や `{"limits": {"max_steps": true}}` が来ても 400 で、500 にならない。

---

### Task 1: 上限の表（rudinex/limits.py）

**Files:**
- Create: `rudinex/limits.py`
- Test: `tests/test_limits.py`

**Interfaces:**
- Produces:
  - `LIMITS: dict[str, Limit]`（順番は §5 の表のとおり）。`Limit` は frozen dataclass で `label: str, unit: str, default: int, low: int, high: int, env: str`。
  - `defaults() -> dict[str, int]`
  - `get(settings: dict, name: str) -> int`：`settings["limits"][name]`、なければ既定の値。
  - `from_env(environ: Mapping[str, str] = os.environ) -> dict[str, int]`：使えない値は既定の値。
  - `check(values) -> dict[str, int]`：変な値は `ValueError`（文は Global Constraints のとおり。知らない名前は「<name> という上限はありません。」、dict でなければ「上限は {名前: 数} の形で送ってください。」）。
  - `table() -> list[dict]`：`[{"name", "label", "unit", "default", "low", "high"}]`（画面用）。

- [ ] **Step 1: Write the failing tests**

```python
from rudinex import limits

def test_defaults_follow_the_spec():
    assert limits.defaults() == {"max_steps": 10, "sub_max_steps": 5, "result_chars": 10000, "list_files": 200,
                                 "search_matches": 100, "line_chars": 200, "search_file_mb": 1, "command_seconds": 60}

def test_get_falls_back_to_default():
    assert limits.get({}, "max_steps") == 10
    assert limits.get({"limits": {"max_steps": 3}}, "max_steps") == 3

def test_from_env_reads_values():
    assert limits.from_env({"RUDINEX_MAX_STEPS": "20"})["max_steps"] == 20

@pytest.mark.parametrize("raw", ["abc", "0", "101", "", "2.5", " 20x"])
def test_from_env_ignores_bad_values(raw):
    assert limits.from_env({"RUDINEX_MAX_STEPS": raw})["max_steps"] == 10

def test_check_accepts_ints():
    assert limits.check({"max_steps": 20, "command_seconds": 5}) == {"max_steps": 20, "command_seconds": 5}

@pytest.mark.parametrize("value", [True, 2.5, 20.0, "20", 0, 101, None])
def test_check_rejects_bad_values(value):
    with pytest.raises(ValueError, match="1つの指示で AI に問い合わせる回数は 1〜100 回で入れてください"):
        limits.check({"max_steps": value})

def test_check_rejects_unknown_name_and_non_dict():
    with pytest.raises(ValueError, match="foo という上限はありません"):
        limits.check({"foo": 1})
    with pytest.raises(ValueError, match="の形で送ってください"):
        limits.check("abc")

def test_table_for_screen():
    row = limits.table()[0]
    assert row == {"name": "max_steps", "label": "1つの指示で AI に問い合わせる回数", "unit": "回", "default": 10, "low": 1, "high": 100}
    assert len(limits.table()) == 8
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_limits.py -q`
Expected: FAIL（`ImportError: cannot import name 'limits'`）

- [ ] **Step 3: Implement `rudinex/limits.py`**

モジュールの docstring に「ハーネスの上限。暴走と料金を抑える。画面の［設定］で変えられ、.env に残る。上を超えたいときは、この表を書き換える」と書く。`from_env` は `str.isdigit()` で確かめてから int にし、範囲の外は既定の値。`check` は `type(v) is int` で確かめる（bool と float を断る）。

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_limits.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

`git commit -m "feat: ハーネスの上限を1つの表にまとめる（rudinex/limits.py）"`

---

### Task 2: 制御ループと道具が settings の上限を読む

**Files:**
- Modify: `rudinex/agent.py`（`MAX_STEPS`、`SUB_MAX_STEPS` を消す。`run_agent(max_steps: int | None = None)`、`_delegate`、`say("limit", max_steps=...)`）
- Modify: `rudinex/tools.py`（頭の6つの定数を消す。list_files、search_files、read_file、`_execute`、`run_tool` が `limits.get(env.settings, ...)` を読む。list_files と search_files の説明書から数を消す）
- Test: `tests/test_agent.py`、`tests/test_tools.py`

**Interfaces:**
- Consumes: Task 1 の `limits.get`、`limits.LIMITS`
- Produces: 知らせ `limit` に `max_steps: int` が入る（Task 4 の画面が読む）。

- [ ] **Step 1: Write the failing tests**

test_agent.py：

```python
def test_step_limit_from_settings(tmp_path):
    events = []
    d = deps(tmp_path, events)
    d["settings"]["limits"] = {"max_steps": 2}
    always_tool = lambda s, h, t, m: reply(tool_calls=[{"name": "list_files", "args": {}}])  # noqa: E731
    run_agent("x", [], **d, call=always_tool)
    assert [e[1]["step"] for e in events if e[0] == "step"] == [1, 2]
    assert events[-1] == ("limit", {"agent": "main", "max_steps": 2})

def test_sub_steps_from_settings(tmp_path):
    # 親は1回目に delegate、子はずっと道具を呼ぶ。子は sub_max_steps（2）で止まる
    events = []
    d = deps(tmp_path, events)
    d["settings"]["limits"] = {"sub_max_steps": 2}
    def call(s, hist, tools, model):
        if "delegate" in [t["name"] for t in tools]:
            return reply(tool_calls=[{"name": "delegate", "args": {"task": "調べて"}}]) if len(hist) == 1 else reply(text="親の答え")
        return reply(tool_calls=[{"name": "list_files", "args": {}}])
    run_agent("x", [], **d, call=call)
    assert [e[1]["step"] for e in events if e[0] == "step" and e[1]["agent"] == "sub"] == [1, 2]
    assert ("limit", {"agent": "sub", "max_steps": 2}) in events
```

test_tools.py（`env()` に `limits=None` を足し、`settings={"confirm_write": confirm, "limits": limits or {}}` にする）：

- `test_list_files_limit_from_settings`：ファイル 15 個、`limits={"list_files": 10}` → `"ほかに 5 件"`。
- `test_search_limit_from_settings`：当たる行 20、`{"search_matches": 10}` → `"10 件で止めました"`。
- `test_search_line_chars_from_settings`：300 文字の行、`{"line_chars": 50}` → 結果の行の中身が 50 文字。
- `test_search_file_mb_from_settings`：1.5MB のファイル。既定では見つからず、`{"search_file_mb": 2}` で見つかる。
- `test_read_budget_from_settings`：30 文字 × 100 行、`{"result_chars": 1000}` → `len(out) <= 1000` で `"続きは start_line="`。
- `test_result_chars_from_settings`：`python -c "print('x'*5000)"` を run_command、`{"result_chars": 1000}` → 切り詰めの書き置きがあり、本文が 1000 文字。
- `test_smallest_result_chars_keeps_notes_inside`（Review Focus 3）：`{"result_chars": 1000}` で、長いパス（100 文字）のファイルの list_files、search_files、read_file が、どれも `len(out) <= 1000` で書き置きを含む。
- `test_declarations_have_no_limit_numbers`：list_files と search_files の説明に `\d+ 件` がない。
- 今の `monkeypatch.setattr(tools, "COMMAND_TIMEOUT", 1)` の2つは `limits={"command_seconds": 1}` に書き換える（時間の書き置きが「1 秒たっても」になることも確かめる）。
- `tools.MAX_*` を見ている今のテストは `limits.LIMITS[...].default` に書き換える（search_file_mb は `* 1_000_000`）。

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_agent.py tests/test_tools.py -q`
Expected: 新しいテストが FAIL（上限が settings から読まれない、limit に max_steps がない、説明書に数がある）

- [ ] **Step 3: Implement**

- agent.py：`max_steps = limits.get(settings, "max_steps") if max_steps is None else max_steps`。`_delegate` は `max_steps=limits.get(settings, "sub_max_steps")`。
- tools.py：頭のコメントは「上限は rudinex/limits.py にある（画面の［設定］で変えられる）」に。`SKIP_NAMES` は残す。list_files の説明は「（多いときは途中で止め、残りの数を書く。…）」、search_files は「（多いときは途中で止める）」。

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`
Expected: すべて PASS

- [ ] **Step 5: Commit**

`git commit -m "feat: 制御ループと道具が、設定の上限を読む"`

---

### Task 3: サーバーが上限を読み書きする

**Files:**
- Modify: `rudinex/server.py`（`Session.__init__`、`state()`、`_settings`）
- Modify: `.env.example`（8つをコメントで並べる）
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: Task 1 の `limits.from_env`、`check`、`table`、`LIMITS[name].env`
- Produces: `/state` の `settings.limits: dict[str, int]` と `limits_table: list[dict]`。`/settings` は `{"limits": {name: int}}` を受け付け、`{"ok": true, "settings": {...}}` を返す。

- [ ] **Step 1: Write the failing tests**

srv の fixture に、8つの `.env` の名前の `monkeypatch.delenv(..., raising=False)` を足す（Review Focus 1）。

```python
def test_state_has_limits(srv):
    state = json.loads(request(srv, "GET", "/state").read())
    assert state["settings"]["limits"]["max_steps"] == 10 and len(state["limits_table"]) == 8

def test_settings_limits_saved(srv, tmp_path):
    res = request(srv, "POST", "/settings", {"limits": {"max_steps": 20, "command_seconds": 30}})
    assert res.status == 200 and json.loads(res.read())["settings"]["limits"]["max_steps"] == 20
    assert srv.session.settings["limits"]["sub_max_steps"] == 5
    env = (tmp_path / ".env").read_text()
    assert "RUDINEX_MAX_STEPS=20" in env and "RUDINEX_COMMAND_SECONDS=30" in env and "RUDINEX_SUB_MAX_STEPS" not in env

@pytest.mark.parametrize("body", [{"limits": {"max_steps": 20, "list_files": 0}}, {"limits": {"max_steps": True}}, {"limits": "abc"}, {"limits": {"foo": 1}}])
def test_settings_limits_bad_changes_nothing(srv, tmp_path, body):
    assert request(srv, "POST", "/settings", body).status == 400
    assert srv.session.settings["limits"]["max_steps"] == 10 and not (tmp_path / ".env").exists()

def test_settings_limits_message_names_the_item(srv):
    res = request(srv, "POST", "/settings", {"limits": {"list_files": 0}})
    assert "一覧に出すファイルの数は 10〜5000 件で入れてください" in res.read().decode()

def test_settings_limits_while_running(srv):
    srv.session.running = True
    assert request(srv, "POST", "/settings", {"limits": {"max_steps": 20}}).status == 409

def test_session_reads_limits_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("RUDINEX_MAX_STEPS", "7")
    monkeypatch.setenv("RUDINEX_LIST_FILES", "abc")
    session = server.Session(tmp_path)
    assert session.settings["limits"]["max_steps"] == 7 and session.settings["limits"]["list_files"] == 200
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_server.py -q`
Expected: 新しいテストが FAIL（`KeyError: 'limits'` など）

- [ ] **Step 3: Implement**

`_settings` は、今の「先に全部を確かめる」部分に上限を足す（running なら 409、`limits.check` の ValueError は 400）。変えるところで `session.settings["limits"] = {**今, **new}` と `save_env(env_path, **{LIMITS[n].env: str(v) for n, v in new.items()})`。

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`
Expected: すべて PASS

- [ ] **Step 5: Commit**

`git commit -m "feat: 上限を .env から読み、設定の窓口で確かめてから書く"`

---

### Task 4: 画面（［設定］、部屋の説明、止まったメモ、m-5）

**Files:**
- Modify: `rudinex/web/index.html`
- Test: `dev/check_room.py`

**Interfaces:**
- Consumes: Task 3 の `/state`（`settings.limits`、`limits_table`）と `/settings`、Task 2 の `limit` の `max_steps`
- Produces: 入力欄 `#limit-<name>`（8つ、`#limits` の中）。道具の6つは `details#tool-limits` の中。ボタン `#limits-reset`。部屋の説明のボタン `.open-limits`。

- [ ] **Step 1: Write the failing checks**

- `check_limits_in_settings`：［設定］に `#limits input[type=number]` が8つ、うち6つが `#tool-limits` の中。`#limit-max_steps` に 20 を入れて change → `session.settings["limits"]["max_steps"] == 20`、`#settings-msg` に「次の指示から」、`.env` に `RUDINEX_MAX_STEPS=20`。0 を入れると `#settings-msg` に「1〜100 回で入れてください」、入力欄が "20" に戻る。`#limits-reset` で8つとも既定の値、入力欄が "10"。
- `check_limits_in_room`：`session.settings["limits"]["max_steps"] = 20` にしてから開く。`select('loop')` で説明に「最大 20 回」と「同僚は 5 回」。`.open-limits` を押すと［設定］が開き、`document.activeElement.id === "limit-max_steps"`。`select('tool')` で「道具の結果の長さ：10,000 文字」。
- `check_limit_note`：`emit("limit", max_steps=3)` → 会話に「ステップの上限（3 回）」と「［設定］で変えられます」。
- `check_tool_note_shows_range` に足す：`start_line: 120` だけの read_file → 「index.html の 120 行目から最後まで」。

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --with playwright==1.61.0 python dev/check_room.py limits_in_settings limits_in_room limit_note tool_note_shows_range`
Expected: 4つとも NG

- [ ] **Step 3: Implement**

- `renderState` で `S.limits`、`S.limitsTable` を受け取り、入力欄を作る（`min`/`max`/`step=1` は表から）。`syncSettings` で入力欄を `S.limits` に合わせる。
- 入力欄の change：整数でなければ案内を出して戻す。整数なら `saveSetting({limits: {[name]: v}}, "<画面の名前>を <v> <単位>にしました。次の指示から使います。")`。成功したら `S.limits` を返事の `settings.limits` にし、`renderInspector()`。
- `#limits-reset`：既定の値を8つ送る。案内「上限を最初の値に戻しました。次の指示から使います。」。
- 区切りの最後の hint：「大きくすると、1つの指示の料金が上がります。AI が動いている間は変えられません。」
- PARTS.loop.desc の「最大10回まで」を「上限の回数まで」に。loop の説明に「1つの指示で AI に問い合わせるのは、最大 N 回です（同僚は M 回）。」と `.open-limits`。tool の説明に道具の上限6つ（「<画面の名前>：<数（3桁区切り）> <単位>」）と `.open-limits`。
- `limit` のメモ：「ステップの上限（N 回）に達したので止めました。続けるときは「続けて」と送ってください。上限は［設定］で変えられます。」
- `toolWhat`：end_line がなければ「<path> の <start> 行目から最後まで」。

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --with playwright==1.61.0 python dev/check_room.py > .superpowers/sdd/plan-limits/room.txt 2>&1; grep -c "^OK" ...; grep "^NG" ...`
Expected: 58 個すべて OK（今の 55 + 新しい 3）

- [ ] **Step 5: Commit**

`git commit -m "feat: ［設定］で上限を変え、部屋で今の上限と止まったことを見せる"`

---

### Task 5: 文書と本物の Gemini での確認

**Files:**
- Modify: `README.md`（［設定］の説明、道具の説明の「（100 件まで）」など、「ステップの上限を変える」、「上限の値は rudinex/tools.py の頭」）
- Modify: `docs/design.md`（ステップの上限は定数、の行。道具の表の件数）
- Modify: `docs/design-editors.md`（§5 の「上限は今の 5 回のまま（§8 の2で設定にする）」）

- [ ] **Step 1: 書き換える**

README の道具の数は「（既定は 100 件。［設定］で変えられます）」の形。「ステップの上限を変える」は「［設定］の『エージェントの上限』。上の範囲を超えたいときは `rudinex/limits.py` の表」。

- [ ] **Step 2: 古い記述が残っていないか確かめる**

Run: `grep -rn "MAX_STEPS\|tools.py の頭\|COMMAND_TIMEOUT" README.md docs/design.md docs/design-editors.md rudinex/`
Expected: 何も出ない

- [ ] **Step 3: 本物の Gemini で1回**

dev/out/live/ に gitignore のスクリプトを置き、`max_steps=2` にして「AGENTS.md と README.md と skills の中のファイルを1つずつ読んで要約して」を送る。Expected：step が 1, 2 で `limit`（max_steps=2）。料金は数円。

- [ ] **Step 4: Commit**

`git commit -m "docs: 上限を［設定］で変えられることを書く"`
