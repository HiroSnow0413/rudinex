# dev/（開発用）

`check_room.py` は、部屋の画面を確かめるスクリプトです。Rudinex のサーバーを同じプロセスで立て、偽の知らせを流してブラウザで画面を調べます（本物の AI は呼びません）。

```bash
uv run --with playwright==1.61.0 python dev/check_room.py          # すべての確認
uv run --with playwright==1.61.0 python dev/check_room.py static   # 名前を指定
```

初めて使うときは `uv run --with playwright==1.61.0 playwright install chromium` でブラウザを入れてください。スクリーンショットは `dev/out/` に保存されます（git の管理外）。
