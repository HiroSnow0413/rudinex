# Evaluator（検品） 計画

設計：[design-evaluator.md](design-evaluator.md)（案A）。TDD（テストを先に書き、落ちるのを見てから作る）。

## 形

- `rudinex/evaluator.py`（新しい、小さなファイル）
  - `PATH = ~/.config/rudinex/evaluator.json`。中身は `{"version": 1, "commands": {"<作業フォルダのパス>": "node test.js"}}`。キーは `str(workspace)`（会話のファイルと同じく、手元のプロジェクトは resolve しない）。
  - `command(workspace) -> str`：決めていなければ空。壊れたファイルは `store.set_aside` で取っておき、空とみなす。
  - `save(workspace, command)`：空なら消す。前後の空白は落とす。文字でない、1,000 文字を超える、改行を含むときは `ValueError`（画面にそのまま出す）。
  - `check(env, command) -> (verdict, output)`：`run_tool("run_command", ...)` に、承認の detail に `"evaluator": True` を足した env を渡して実行する（柵、承認、［全て許可］、手元のプロジェクトは毎回聞く、結果の長さ、キーを伏せる、がすべて run_command と同じになる）。verdict は `"passed"`（1行目が「終了コード: 0」か「Exit code: 0」）、`"failed"`、`"not_run"`（拒否された、または聞く前に止まった）。
  - `NOTICE`（日英）：設計の文で始め、コマンドと出力を続ける。
- `limits.py`：`eval_rounds`「検品の回数」既定 3、1〜10、`RUDINEX_EVAL_ROUNDS`。
- `agent.py` の `run_agent`（親だけ）：返事にツールの呼び出しがなく、コマンドが決めてあれば検品する。
  - 知らせ `eval_start {command, round, max_rounds}`、`eval_end {verdict, command, output, round, max_rounds, last}`。
  - 出力は `_guard` を通し、`seen.add("検品の出力", ...)` する。
  - 合格、not_run、上限（`last: True`）なら `done` で終わる。不合格なら `{"role": "user", "evaluator": True, "text": NOTICE}` を履歴に足して続ける。
  - 検品のあとで停止が押されていたら、履歴に足さずに `stopped` で終わる（人の指示が2つ続かないように）。
  - `history_messages`：`evaluator` の項目は種類 `evaluator`、ラベル「検品の結果」。`CONVERSATION_KINDS` に足す（コンパクトできる）。
- `conversation.trim` は `evaluator` を残す。`server._remember` は検品の知らせを「人の言葉」にせず、`seen.add` する。
- `server.py`：`state()` に `"evaluator": {"command", "last"}`。`last` は `eval_end` の知らせを覚えておく（作業フォルダを替えたら消す）。`POST /evaluator {command}` で保存する。
- 画面：検品板を使える部品にする（`locked` の仕組みは、使う部品がなくなるので消す）。説明欄にコマンドの入力と［保存］、最後の結果。検品中は板が光り、合格なら ✓、不合格なら ✗ の吹き出し、直しの紙がロボットの机に飛ぶ。チャットに「検品：合格」「検品：不合格。AI に直してもらいます（1/3 回目）」「検品：不合格のまま、上限に達しました」の行（✓ ✗ の印）。承認の題は「検品のコマンドを実行していい？」。会話を描き直すときも、検品の知らせを人の指示として出さない。内訳の色と説明に「検品の結果」。

## タスク

1. **evaluator.py。** `tests/test_evaluator.py`：決めていない、保存して読む、空で消す、壊れたファイル、変な値を断る、合格（`exit 0`）、不合格（`exit 1`）、拒否、承認の detail に evaluator、［全て許可］で聞かない、時間切れは不合格。
2. **ループ。** `tests/test_agent.py`：コマンドなしは今までどおり（1回で done）、合格で終わる、不合格なら知らせを足して続き、直れば合格、上限で止まる（`last`）、サブエージェントは検品しない、拒否なら検品せずに終わる、停止で履歴に足さない、検品の知らせの種類とラベル。`tests/test_limits.py` の数を 12 に。
3. **会話とサーバー。** `tests/test_conversation.py`：trim が evaluator を残す。`tests/test_server.py`：state に evaluator、POST で保存（トークンが要る、変な値は 400）、last を覚える、フォルダを替えたら消える、検品の知らせを人の言葉として覚えない。
4. **AI に送る文。** `test_prompts_lang.prompt_texts` に NOTICE を足す（英語に日本語がないことも見る）。
5. **画面。** `dev/check_room.py`：灰色の部品がない、説明欄でコマンドを保存、知らせで光る・✓ ✗・チャットの行、承認の題、描き直しで人の指示にしない、英語。
6. **本物の AI で測る。** `dev/out/live/eval_live.py`（git の管理外）。設計の3項目を、gemini-3.8-flash と gpt-6-luna で5回ずつ。合格なら `JA_SHA256` を新しくし、結果を design-evaluator.md に書く。外れたら文を直して測り直す（3回まで）。
7. **README と仕上げ。** README の2つ（部屋の表、使い方、上限、改造してみよう は案B に、コードの表）、design-i18n.md の対応表、roadmap の6番を「済み」に。全部のテストと部屋の確認。コミットして push。
