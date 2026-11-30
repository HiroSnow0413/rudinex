# MCP 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans（インライン）。各 Step はチェックボックスで進める。

**Goal:** 外の道具のサーバー（MCP）を、人が見て選んだ道具だけ、毎回の確認つきで、Rudinex の AI に使わせる。

**Architecture:** `mcp.py` が通信（stdio と HTTP、新旧の版）、`mcp_servers.py` が設定・選んだ道具・説明書・呼び出し、`safety.py` が引数の見張り。`Session.mcp` が1つだけ持ち、`run_agent(mcp=, seen=)` と `ToolEnv.mcp` / `ToolEnv.seen` で道具の実行に届く。画面は `/mcp…` の窓口と、知らせ `mcp`、`mcp_changed`。

**Tech Stack:** Python 標準ライブラリ、素の JavaScript。新しい依存は足さない。

**Spec:** docs/design-mcp.md

## Global Constraints

- 返事と文言は日本語。公開リポジトリなので、学校名・個人情報・キーを書かない。
- `main` に直接コミットする。`rm -rf` を、ほかのコマンドとつながない。
- テストは本物の `~/.config/rudinex` に触らない：`tests/conftest.py` と `dev/check_room.py` の `Room` で `mcp_servers.STORE` を一時フォルダに替える。`Session()` を作っただけでは、どのサーバーも動かない。
- 上限：1行と本文 8MB、標準エラー 4,000 文字、サーバー 10 個、AI に渡す道具は合わせて 100 個、説明文 4,000 文字、引数の形 20,000 文字・深さ 8・部品 300、引数の説明 300 文字、`enum` 50 個・1つ 100 文字、`discover` 10 秒、`initialize` 50 秒、`mcp_seconds` 既定 60（5〜600）、一覧の取り直し 5 分〜1 時間。
- 版：新 `2026-07-28`。旧 `2025-11-25`、`2025-06-18`、`2025-03-26`、`2024-11-05`。
- AI に渡す名前：`mcp__<サーバー>__<道具>`、`[A-Za-z0-9_-]` で 64 文字まで。

## Review Focus

設計が言っていない、人が当たりそうな入力。それぞれ、担当の Task にテストを足す。

1. 標準出力に起動の挨拶や空行を書くサーバー → 読み飛ばしてつながる（Task 2）。
2. つないでいる途中で［切る］［外す］を押す → プログラムが残らず、あとから `on` に戻らない（Task 5）。
3. 道具の名前に日本語や空白、同じ名前に丸まる2つの道具 → 別々の名前になり、呼んだ先を取り違えない（Task 5）。
4. 貼った設定が JSON の途中まで、`mcpServers` が2つ、コマンドが空 → 何が足りないかを言う（Task 4）。
5. 結果がとても大きい、空、`content` が配列でない → 落ちずに、AI に読める文を返す（Task 5）。

---

### Task 1：見張りと、今の穴

**Files:** Modify `rudinex/safety.py`、`rudinex/server.py`（`Session.save`）。Test `tests/test_safety.py`、`tests/test_server.py`。

**Produces:**
- `safety.Seen`：`add(label: str, text: str, source: str = "")`、`say(text: str)`、`clear()`、`copied(text: str, source: str = "") -> list[str]`
- `safety.leaves(value) -> list[str]`（入れ子の文字。dict のキーも）
- `safety.refuse_args(args, *, port: int | None) -> str | None`（聞かずに断る理由）
- `safety.arg_danger(args) -> list[str]`（理由を出して聞くもの）

- [ ] テスト：`redact("-----BEGIN PRIVATE KEY-----\n" * 8000)` が 2 秒以内。本物の形の鍵は今までどおり伏せる。
- [ ] テスト：`Seen`
  - 20 文字続けて同じなら `["memo.txt"]`、19 文字なら `[]`。日本語は 10 文字で当たり、9 文字で当たらない。
  - 改行と空白の違いをならす。人の文（`say`）にあるものは数えない。同じ `source` のものは数えず、ほかの `source` は数える。
  - 値を 15 文字ずつに割った配列でも、つないで当たる。`clear()` で消える。200 万文字を超えたら古いものから捨てる。
- [ ] テスト：`refuse_args`：見えない文字、`[伏せたキー]`、`[U+200B]`、`SECRET_VALUES` の値、`~/.config/rudinex/mcp.json`、`http://127.0.0.1:8766/`、`localhost:8766`、`[::1]:8766` は理由。ほかのポートと、ふつうの文は None。入れ子とキーの名前も見る。
- [ ] テスト：`arg_danger`：`.env`、`/Users/x/y`、`../a`、`.git/hooks/pre-commit`、`sk-` の形。`how to use curl` は出さない。
- [ ] テスト：`Session.save` は、書けない文字（`"\ud800"`）でも例外を出さず、`error` を知らせる。
- [ ] 落ちるのを見る → 作る → 通るのを見る → コミット `feat: MCP の引数の見張りと、鍵を伏せる処理・会話の保存の穴をふさぐ`

### Task 2：通信（stdio）と、見本のサーバー

**Files:** Create `rudinex/mcp.py`、`rudinex/mcp_sample.py`、`tests/test_mcp.py`、`tests/mcp_fake.py`（偽のサーバー。引数で振る舞いを変える）。

**Produces:**
- `mcp.McpError(message)`、`mcp.RpcError(code, message, data)`、`mcp.LoginNeeded`、`mcp.TimedOut`、`mcp.Stopped`、`mcp.Closed`（どれも `McpError` の仲間。`RpcError` の文だけはサーバーが書いたもの）
- `mcp.Stdio(command: list[str], env: dict[str, str])`、`.close()`、`.stderr -> str`、`.alive`
- `mcp.Client(transport)`：`connect(stop=None)`、`list_tools(seconds, stop=None) -> tuple[list[dict], float]`（ttl は秒）、`call_tool(name, args, *, seconds, stop=None, schema=None) -> dict`、`close()`、`.era`、`.alive`、`.changed`（読んだら消える）
- `mcp.sample_command() -> list[str]`

- [ ] テスト（`tests/mcp_fake.py` を `sys.executable` で動かす）：新しい版／古い版だけ（`-32601`）／`discover` に答えない古い版／`-32022` で古い版を並べる／`-32021` では `initialize` に落ちない／`supportedVersions` が知らない版だけ、`initialize` が知らない版を返す → 「対応していない版です」。
- [ ] テスト：一覧の続き（`nextCursor`、20 ページで止める）、`ttlMs`。呼ぶ、`isError`、`RpcError`、`input_required`（`requestState` だけなら送り直す。3 回で止める。`inputRequests` なら文で断る）。
- [ ] テスト：起動の挨拶と空行を読み飛ばす、8MB を超える行で切れる、途中で死ぬ（`Closed` に stderr の終わり）、`\ud800` と深い JSON、時間切れと停止で `notifications/cancelled` が届く、サーバーが読まなくても書く側が止まらない、古い版の `ping` に答える、`tools/list_changed` で `.changed`。
- [ ] テスト：渡す環境変数（`GEMINI_API_KEY` が渡らない、PATH が渡る、人が書いたものが渡る）、作業場所が空の一時フォルダで、閉じると消える、閉じると孫まで止まる（標準入力を無視するものも）。
- [ ] テスト：見本は、新旧の両方で `today` と `dice` を出し、呼べる。
- [ ] 落ちるのを見る → 作る → 通るのを見る → コミット `feat: MCP の通信（stdio）と、見本のサーバー`

### Task 3：通信（HTTP）

**Files:** Modify `rudinex/mcp.py`。Test `tests/test_mcp_http.py`（標準ライブラリの HTTP サーバー）。

**Produces:** `mcp.Http(url: str, headers: dict[str, str])`（`Stdio` と同じ形）

- [ ] テスト：JSON／SSE（LF、CRLF、`:` の行、ほかの知らせが先）／Content-Type なし。新しい版のヘッダー、`Mcp-Name` の base64、`x-mcp-header` → `Mcp-Param-…`（`properties` だけをたどる、整数・真偽値・日本語、null は付けない）、決まりに合わない `x-mcp-header` の道具は一覧から外れる。
- [ ] テスト：古い版：`MCP-Protocol-Version`、`Mcp-Session-Id`、`notifications/initialized`、404 で1回だけつなぎ直す、閉じると DELETE。
- [ ] テスト：401／403 は `LoginNeeded` ですぐ終わる、リダイレクトに付いていかない（行き先に1つも届かない）、8MB で切れる、`:` を送り続けられても締め切りで止まる、停止で止まる、貼ったヘッダーが付く、エラーの本文（400 の `-32602`）を読む、つながらないホスト。
- [ ] 落ちるのを見る → 作る → 通るのを見る → コミット `feat: MCP の通信（HTTP）`

### Task 4：貼られたものを読む、確かめる、保存する

**Files:** Create `rudinex/mcp_servers.py`、`tests/test_mcp_servers.py`。Modify `tests/conftest.py`。

**Produces:**
- `mcp_servers.STORE: Path`、`SetupError(message)`
- `parse(text: str, name: str = "", keys: str = "") -> dict`（`{"name", "type", "command", "env"}` か `{"name", "type", "url", "headers"}`）
- `look(config: dict, *, writable: list[Path], port: int | None) -> dict`（`{"name", "type", "words", "program", "host", "url", "keys", "warnings", "sha256"}`。断るものは `SetupError`）
- `place(config) -> str`（一覧に出す場所。秘密は伏せる）、`secrets(config) -> set[str]`
- `load() -> tuple[dict, str | None]`、`save(servers: dict)`

- [ ] テスト：貼り方3種、`{"mcpServers": {…}}`（2つあれば断る）、途中までの JSON、空、引用符が閉じない、`~/` を直す、名前の決まり（JSON の名前が合わなければ、直した候補を入れる）、`名前=値` の読み方（値の中の `=`、空行、`#` の行）。
- [ ] テスト：断るもの（§8 の一覧）と、気をつけること（§8 の一覧）を1つずつ。版の書き方：`pkg@1.2.3`、`@scope/pkg@1.2.3` は出さない、`@scope/pkg`、`pkg@latest` は出す。
- [ ] テスト：秘密：`GITHUB_TOKEN`、`Authorization: Bearer x…`、`--api-key x…`、`--token=x…`、`?apiKey=x…` は伏せる。`NODE_ENV=production` は伏せない。
- [ ] テスト：保存は 600、壊れたファイルは `mcp.broken.json`、書き込みの途中で落ちても前の中身が残る。
- [ ] 落ちるのを見る → 作る → 通るのを見る → コミット `feat: MCP のサーバーの設定を読み、確かめ、保存する`

### Task 5：つなぐ、選ぶ、AI に渡す、呼ぶ

**Files:** Modify `rudinex/mcp_servers.py`。Test `tests/test_mcp_servers.py`。

**Produces:**
- `sha(tool: dict) -> str`、`ai_name(server: str, tool: str, taken: set[str]) -> str`、`clean_schema(schema) -> dict`（だめなら `Unusable`）、`declaration(server, tool, name) -> dict`
- `Servers(emit, *, writable: Callable[[], list[Path]], port: Callable[[], int | None])`
  - `view() -> dict`、`detail() -> list[dict]`、`declarations() -> list[dict]`、`owner(name) -> dict | None`（`{"server", "tool"}`）
  - `add(config, sha256)`、`connect(name)`、`connect_last()`、`disconnect(name)`、`remove(name)`、`choose(name, tools: dict[str, str])`、`refresh(stop=None)`、`close()`
  - `call(name: str, args: dict, *, ask, seen, seconds, stop, chars) -> str`（AI に返す文。注意書きは付けない）、`wrap(name, text) -> str`（前後の注意書き）

- [ ] テスト：説明書（§6 の形のとおり。行を分ける文字の全部、見えない文字、キー）。引数の形（§6 の決まりを1つずつ。`$ref` の輪、1段 10 個×8 段、根が object でない、真偽値だけ）。名前（日本語、64 文字超、重なり、`mcp__` の決まり）。
- [ ] テスト：つなぐ → `on`、選んでいない道具は渡らない。選ぶ（SHA-256 が違えば断る、選べない道具は断る、101 個目は断る）。説明文が変わる → 渡らない、`mcp_changed`。`title` や `icons` だけが変わっても、渡り続ける。
- [ ] テスト：つないでいる途中で切る・外す → プログラムが残らず、`on` に戻らない。止まったら `failed`、渡らない。起動し直すと、どれも動いていない（`last` だけ残る）。`connect_last` は `last` だけ。外すと設定とキーが消える。
- [ ] テスト：呼ぶ：断るものは聞かない（`ask` が呼ばれない）。聞くときの中身（`kind="mcp_call"`、`server`、`tool`、`place`、`args`、`danger`）。拒否。結果の文字（text、resource、resource_link、画像、`structuredContent`、`isError`、空、`content` が配列でない、とても長い）。よくある見えない文字は消える。`RpcError` の文も挟む対象。切った・変わった・外した道具は呼べない。
- [ ] 落ちるのを見る → 作る → 通るのを見る → コミット `feat: MCP の道具を、人が選んだものだけ AI に渡し、毎回聞いて呼ぶ`

### Task 6：エージェントにつなぐ

**Files:** Modify `rudinex/tools.py`、`rudinex/agent.py`、`rudinex/brain.py`、`rudinex/limits.py`。Test `tests/test_agent.py`、`tests/test_tools.py`、`tests/test_brain.py`、`tests/test_limits.py`。

**Produces:** `ToolEnv.mcp: Servers | None`、`ToolEnv.seen: Seen`、`run_agent(…, mcp=None, seen=None)`、`build_system_prompt(…, with_mcp=False)`、`limits.LIMITS["mcp_seconds"]`、内訳の種類 `mcp_tools`（「MCP の道具の説明書」）、`tool_icon` は `mcp__…` なら `plug`

- [ ] テスト：説明書に MCP の道具が並ぶ（親もサブエージェントも。`tools:` で絞れば、選んだものだけ）。台本の1行は、渡すときだけ。内訳が2つに分かれる。`tool_start` と `tool_end` に `mcp`。
- [ ] テスト：結果は、キーを伏せ、上限で切ったあとに挟まれる（長い結果でも、終わりの注意書きが残る）。結果の中の「【柵からの注意】」は替わる。`inspect` が動き、全て許可が外れる。
- [ ] テスト：`seen`：`read_file`、`search_files`、`run_command`、新しい道具、`delegate` の報告、MCP の結果が入り、`list_files` と `use_skill` は入らない。サブエージェントが読んだものを、親が送ると理由が出る。`delegate` の task は人の文に数えない。
- [ ] 落ちるのを見る → 作る → 通るのを見る → コミット `feat: MCP の道具を Agent Loop につなぐ`

### Task 7：窓口と Session

**Files:** Modify `rudinex/server.py`。Test `tests/test_server.py`。

- [ ] テスト：`/mcp/look`、`/mcp/add`、`/mcp/on`、`/mcp/last`、`/mcp/remove`、`/mcp/tools`、`GET /mcp`（合言葉なしは 403、動いている間は 409、説明文とキーの値が `/state` に入らない）。`Session.seen` は、リセットとフォルダの切り替えで消え、縮めても残り、起動で作り直す。`/parts/tools` と `/parts/agents` に MCP の道具。指示の始めに `refresh`。
- [ ] テスト：SIGTERM で、サーバーのプログラムが残らない（`python -m rudinex` を別のプロセスで動かす）。
- [ ] 落ちるのを見る → 作る → 通るのを見る → コミット `feat: MCP の窓口`

### Task 8：部屋の差し込み口

**Files:** Modify `rudinex/web/index.html`、`dev/check_room.py`。Create `rudinex/web/img/room/mcp_off.png`、`mcp_on.png`、`rudinex/web/img/icons/plug.png`。

- [ ] 絵：nano-banana で、今の部屋に合わせて描き、切り抜く（作業用のスクリプトは dev/out/ の中）。
- [ ] 画面の確認（先に書き、落ちるのを見る）：`mcp_socket`（札、絵、はねる、失敗で赤）、`mcp_motion`（道具箱は開かず、差し込み口が光り、プラグと紙が飛ぶ、サブエージェントのときも）、`mcp_panel`（一覧、ボタン、前回のもの、注意）、`mcp_context`（内訳の色と名前）。
- [ ] 作る → 通るのを見る → コミット `feat: 部屋に MCP の差し込み口`

### Task 9：つなぐ、選ぶ、確かめる画面

**Files:** Modify `rudinex/web/index.html`、`dev/check_room.py`。

- [ ] 画面の確認（先に書き、落ちるのを見る）：`mcp_add`（貼る → 確かめる → つなぐ → 選ぶ → 渡る。見本で、本物の流れ）、`mcp_flagged`（⚠ の道具は［全部選ぶ］に入らない、見えない文字は印）、`mcp_approval`（カードと吹き出し、全て許可の間も聞く、［全て許可］がない、理由）、`mcp_changed`（知らせと［中身を見て決める］）、`mcp_fail`（つながらないとき）、`mcp_tools_list`（［ツール］とサブエージェントの一覧）、`token_hidden`（URL から消え、再読み込みしても動く）。
- [ ] 作る → 通るのを見る → コミット `feat: MCP のサーバーをつなぎ、道具を選ぶ画面`

### Task 10：本物で確かめる、文書

- [ ] 本物（§9）。結果を台帳に書く。外れたら直して測り直す。
- [ ] README（「MCP」の節、限界）、docs/design.md。コミット `docs: MCP`
- [ ] 全体のテスト、画面の確認、レビュー（opus）、直し、push。
