# TODO.md を部屋に出す 計画

設計：[design-todo.md](design-todo.md)。TDD（テストを先に書き、落ちるのを見てから作る）。

## 形

- `rudinex/todo.py`（新しい、小さなファイル）：`read(workspace) -> dict`。返すのは `{"exists", "text", "done", "total", "cut"}`。
  - 読むのは作業フォルダの直下の `TODO.md` だけ。`safety.resolve_in_workspace` を通し、リンクで外を指していたら「ない」とみなす。
  - 100 KB を超えたら先頭だけを読み、`cut` を真にする。
  - 数えるのは `- [ ]`、`- [x]`（`*` と大文字の `X` も）の行。
- `server.py`
  - `state()` に `"todo"` を足す。
  - `emit` で `tool_end` が来たら（親でもサブエージェントでも）読み直す。前と違えば、知らせ `todo` を送る。作業フォルダを替えたときも読み直す。
  - `GET /todo`：板を押したときに読み直す（トークンが要る）。
- `brain.py` の BASE_RULES と BASE_RULES_EN に1行足す（文は設計のとおり）。
- plan スキル：`rudinex/samples/ja`、`rudinex/samples/en`、`workspace/` の3つ。手順3と4を直す。
- 画面：絵 `img/room/todo.png`（生成して切り抜く）、`PARTS.todo`、札「TODO 2/3」、変わったら光る、説明欄のチェックリストと［開く］、ないときの作り方。

## タスク

1. **読むところ。** `tests/test_todo.py`：ない、ある（数）、`*` と `X`、100 KB を超える、リンクで外を指す。`todo.py` を作る。
2. **サーバー。** `tests/test_server.py`：`/state` に `todo`、ツールが終わって変わったら知らせ、変わらなければ送らない、`/todo` はトークンが要る、作業フォルダを替えたら読み直す。
3. **AI に送る文。** `tests/test_brain.py` で、日英の BASE_RULES に TODO.md の行があること。plan スキルの3つを直す（ja と workspace は1バイトも違わないことを、今のテストが見る）。
4. **画面。** `dev/check_room.py` に足す：札の数、ないときの薄い板と作り方、知らせで札が変わって光る、押すとチェックリストと［開く］、英語。絵を生成して置く。
5. **本物の AI で測る。** `dev/out/live/todo_live.py`（git の管理外）。設計の4項目を、2つのモデルで5回ずつ。合格なら `JA_SHA256` を新しい値にし、結果を design-todo.md に書く。外れたら文を直して測り直す（3回まで）。
6. **README と仕上げ。** README.ja.md と README.md（部屋の表、plan、使い方）、design-i18n.md の対応表（TODO の板）、roadmap の5番を「済み」に。全部のテストと部屋の確認。
