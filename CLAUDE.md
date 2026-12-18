# CLAUDE.md

## このプロジェクト

Rudinex は、LLM（頭脳）とローカルの道具（手足）を最小限のルールで結びつける、教育用の AI コーディングエージェント。第一は学習用で、初学者がコードを読んで仕組みを追えることを優先する。公開リポジトリ。

## 技術

- Python 3.11 以上、uv。依存は `google-genai` と `python-dotenv` だけ。新しい依存は足さない。
- 画面は `rudinex/web/index.html` の1枚（フレームワークなし）。

## フォルダ

- `rudinex/`：本体。入口は `server.py`、AI とのやりとりは `agent.py`、柵は `safety.py`、スキルとサブエージェントは `parts.py`、言語は `lang.py`。
- `rudinex/samples/{ja,en}/`：サンプルのスキルとサブエージェントと AGENTS.md の元。`ja/` は `workspace/` と1バイトも違わない（テストで見る）。
- `workspace/`：Rudinex の AI が作業する場所。`workspace/AGENTS.md` は Rudinex の AI への指示で、Claude Code への指示ではない。
- `docs/`：`design-<名前>.md`（設計）と `plan-<名前>.md`（計画）。
- `tests/`、`dev/`（開発の道具）、`dev/out/`（作業用、git の管理外）。

## 最重要ルール

- 返事は日本語。
- API キーや認証情報をコードに書かない。`.env` の値を表示しない。公開リポジトリなので個人情報を書かない。
- 「寄付」「donate」「同僚」「colleague」と書かない（応援は Stripe の決まりで寄付と呼べない。サブエージェントは同僚と呼ばない）。
- `rudinex/*.py` のコメントと docstring は英語。画面や AI に出す文は `t(ja, en)` で両方書く（`tests/test_lang.py` が見る）。
- 専門用語を避けすぎない。言い換えたせいで、かえって分かりにくくなることがある。ほかの道具や記事でも出会う言葉（例：コンパクト）は、言い換えずにその言葉を使い、初めて出るところで短く説明する。
- `README.md` と `README.ja.md` は同じ中身にそろえる。
- AI に送る文（台本、柵の注意書き、道具の説明書、サンプルの手順）を変えたら、本物の AI で測り直し、結果を設計書に書く。
- `workspace/` のファイルに `git checkout` しない（ユーザーが試している途中のことがある）。
- 作業用のファイルは `dev/out/` に置く。

## 進め方

- 新しい機能は、設計書（ユーザーが承認）→ 計画 → TDD の順。
- `main` に直接コミットする。コミット文は日本語で、`feat:` `fix:` `docs:` `test:` を付ける。
- commit と push は、作業の区切りで確かめずにしてよい（2026-12-18 からユーザーの指示）。force push と履歴の書き換えは聞く。

## テストと確認

- 全部のテスト：`uv run --offline pytest -q`（約5分）
- 画面の確認：`uv run --with playwright==1.61.0 python dev/check_room.py [短い名前]`（`--offline` は使えない）
- 起動し直し：`uv run --offline python dev/serve.py restart`（URL は `dev/out/server.log`）
- macOS には `timeout` コマンドがない。長い処理は Bash ツールの timeout 引数で区切る。

## 参照

- 開発の道具：`dev/README.md`
- 全体の設計：`docs/design.md`（機能ごとの設計は `docs/design-*.md`）
- 個人の決まり（git の管理外）：@CLAUDE.local.md
