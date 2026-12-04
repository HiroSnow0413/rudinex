# 英語対応（その5：サンプルの説明）の計画

**Spec:** [design-i18n-5.md](design-i18n-5.md)。main に直接コミットする。TDD。

## 気を付けて見るところ

- ユーザーが説明だけを書き換え、本文はそのまま → 確認を出す（黙って上書きしない）。
- サンプルを消した、名前を変えた → 何もしない（エラーにしない）。
- 日本語 → English → 日本語 → ファイルが git の中身と1バイトも違わない。
- 外から `description: >` の形で書いた、中身は元の説明と同じ → 元の説明のままとみなす（読んだ値で比べる）。
- 同じ言語をもう一度選ぶ → 何も書き換えない、確認も出さない。

## Task 1：元の説明の表と、切り替える関数（`rudinex/parts.py`、`tests/test_parts.py`）

- `SAMPLES: dict[tuple[str, str], tuple[str, str]]`：`("skills", "plan") → (日本語, English)` の形で5つ。English は設計書の表のとおり。
- `switch_samples(root: Path, lang: str, reset: list[str] = ()) -> list[str]`：書き換えてあって、書き換えなかった名前を返す。`reset` に挙げた名前だけは、書き換えてあっても元の説明にする。保存は `save_skill` / `save_agent`（今の本文、アイコン、道具、モデルのまま、`create=False`）。
- テスト（先に書いて RED を見る）：
  - `test_samples_japanese_matches_workspace`：表の日本語が `workspace/` のファイルの説明と同じ。
  - `test_switch_samples_round_trip`：`workspace/` を一時フォルダに写し、`en` → 説明が English、本文は同じ。`ja` に戻すとファイルが元と同じバイト。
  - `test_switch_samples_keeps_edited`：説明を書き換えた plan は `en` で返り値に入り、ファイルは変わらない。`reset=["plan"]` で English になり、挙げていない checker は戻さない。リンクになったサンプルは返さない。
  - `test_switch_samples_missing_and_same`：消したサンプルは飛ばす。同じ言語なら何も返さず書き換えない。

## Task 2：［設定］の保存でつなぐ（`rudinex/server.py`、`tests/test_server.py`）

- `/settings` で `lang` を受けたら、保存のあとに `switch_samples(session.root, lang)` を呼び、返事に `"edited": [...]` を足す。`{"reset_samples": ["plan", …]}`（名前のリスト。それ以外は 400）は `switch_samples(session.root, session.settings["lang"], reset=名前)`。どちらも書き換えたら `parts_changed`（skills と agents）を出す。
- テスト：`test_settings_lang_switches_samples`、`test_settings_reset_samples`。

## Task 3：画面の確認（`rudinex/web/index.html`、`dev/check_room.py`）

- `<dialog id="samples-dialog">`：「次の説明は書き換えてあります：…。元の説明に戻しますか？」、［戻す］［そのまま］。英語は `data-en`、名前の列は JS で入れる。
- `saveSetting` の言語の枝で、返事の `edited` が空でなければ開く。［戻す］で、確認に出した名前を `api("/settings", { reset_samples: [...] })` で送る。
- 確認：`check_lang_samples_dialog`（書き換えた plan があると開き、［戻す］で English になる）。

## Task 4：README と本物の AI

- `README.md` / `README.ja.md`：サンプルの説明は言語で切り替わること、書き換えてあれば確かめること、git の中身が変わること。本棚の画像の説明文を直し、`docs/images/en/skills-shelf.png` を撮り直す。
- English で本物の AI（gemini-3.8-flash）を呼び、ToDo アプリを頼むと `todo-app`、新しいアプリを頼むと `plan` を選ぶか確かめる（各3回）。結果を設計書に書く。

## Task 5：仕上げ

- 全部のテスト、部屋の確認。コミット。push はユーザーに確かめてから。

## Task 6：本文と指示も切り替える（目視のあとに追加）

- `rudinex/samples/ja/`（`workspace/` と同じバイト）と `rudinex/samples/en/` に5つのファイルを置く。`SAMPLES` はこのフォルダ。`switch_samples` は説明と本文の組で比べ、両方を書き換える。
- テスト：`test_switch_samples_keeps_edited` に「本文だけ書き換えた todo-app も確認に出る」を足す。`test_switch_samples_round_trip` で本文も English になることを見る。`check_lang_samples_dialog` は本文も見る。
- 確認の文言を「サンプルを元に戻しますか？」にし、［戻す］で説明と手順を戻すと書く。
- 本物の AI で、English の手順どおりに動くかを測る（`dev/out/i18n5/steps.py`）。README の「日本語のまま」を直し、English の画像（本棚、編集画面、部屋、資料の束）を撮り直す。
