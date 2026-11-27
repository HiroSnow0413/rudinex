# dev/（開発用）

`serve.py` は、Rudinex を裏で起動・停止・起動し直しするスクリプトです（macOS と Linux）。コードを変えたあとに起動し直すときに使います。

```bash
uv run python dev/serve.py start     # 起動する（ブラウザも開く）
uv run python dev/serve.py stop      # 止める
uv run python dev/serve.py restart   # 止めてから起動し直す
uv run python dev/serve.py status    # 動いているかと、画面の URL を出す
```

ポートは `.env` の `RUDINEX_PORT`（なければ 8765）を使います。ログは `dev/out/server.log` に出ます。ターミナルで `uv run rudinex` と打って起動したものは、このスクリプトでは止められません。そのターミナルで Ctrl+C を押してください。

`check_room.py` は、部屋の画面を確かめるスクリプトです。Rudinex のサーバーを同じプロセスで立て、偽の知らせを流してブラウザで画面を調べます（本物の AI は呼びません）。

```bash
uv run --with playwright==1.61.0 python dev/check_room.py          # すべての確認
uv run --with playwright==1.61.0 python dev/check_room.py static   # 名前を指定
```

初めて使うときは `uv run --with playwright==1.61.0 playwright install chromium` でブラウザを入れてください。スクリーンショットは `dev/out/` に保存されます（git の管理外）。
