# 英語対応（その5：サンプルのスキルとエージェント）の設計

[design-i18n-4.md](design-i18n-4.md) では、`workspace/` のサンプルを日本語のままにした。使ってみると、English の画面でも本棚とエージェントの説明と手順が日本語で出る。サンプルを言語で切り替える。

## 決めたこと（ユーザー、2026-12-04）

- ［設定］で言語を変えたら、サンプルのスキル4つ（`plan`、`todo-app`、`weather-app`、`commit-message`）とエージェント `checker` を、その言語の元のものに書き換える。
- ユーザーが書き換えていたら、元に戻すかを確かめる。
- 最初は説明（`description`）だけを切り替えた。目視の確認で、スキルの本文とエージェントの指示も切り替わってほしいと分かったので、本文と指示も切り替える。

## 作る人が決めたこと【こちらの判断】

- **元のもの。** 5つのファイルを `rudinex/samples/ja/` と `rudinex/samples/en/` に、`workspace/` と同じ並びで置く。`ja/` は `workspace/` のファイルと1バイトも違わないこと（テストで見る）。読むのは、ふだんの `load_skills` / `load_agents`。
- **書き換え方。** 説明と本文（指示）を変える。保存は今の `save_skill` / `save_agent` を通す（名前、アイコン、道具、モデルは今の値のまま）。日本語 → English → 日本語と戻すと、ファイルは git の中身と同じになる。
- **調べ方。** 言語を変えるたびに、5つを1つずつ見る。説明と本文の組で比べる。
  - ファイルがない（消した）、リンクになっている（ここでは保存できない）、またはもう新しい言語のもの → 何もしない。
  - どちらかの言語の元のまま → 黙って新しい言語のものに書き換える。
  - それ以外（説明か本文のどちらかを書き換えた） → 書き換えてあるとみなし、書き換えない。名前を返す。アイコン、道具、モデルだけを変えたものは、書き換えたとみなさない。
- **確かめ方。** 書き換えてあるものが1つでもあれば、画面に確認を1回出す（「サンプルを元に戻しますか？ 次のサンプルは書き換えてあるので、そのままにしました：plan、checker」、［戻す］［そのまま］）。［戻す］で、確認に出したものだけを新しい言語のものにする（確認のあとに別のタブで書き換えたものは戻さない）。［そのまま］なら何もしない。
- **AGENTS.md は日本語のまま。** 頼まれたのはスキルとエージェントなので。（その6で、AGENTS.md も言語に合わせることにした。[design-i18n-6.md](design-i18n-6.md)）
- **AI が選ぶスキルと、手順どおりに動くか。** 英語の説明と手順で本物の AI を呼んで確かめる（下）。

## 英語の説明

| 名前 | English |
|---|---|
| plan | Use before starting to build a new app or feature. Also use when asked to "plan". Do not use for apps that have a how-to skill (in the list) or for a fix in one place. |
| todo-app | How to build a ToDo app (HTML, CSS and JS, saved in the browser's localStorage) |
| weather-app | How to build a weather app (HTML, CSS and JS, uses the Open-Meteo API, no API key needed) |
| commit-message | Write git commit messages in a fixed format. Use when committing or thinking of a commit message. |
| checker | Reads the files of the app you made and points out mistakes and unclear parts. Does not change files. Hand it the check after building. |

本文と指示の英語は `rudinex/samples/en/` のとおり。日本語を言い換えずに訳した。ただし commit-message の手順4だけは、測ったあとで「見せたらそこで止まる。`git add` と `git commit` は『よい』と言われてから」とはっきり書いた（下）。

## 変えないもの

- 日本語のときのサンプル（git の中身のまま）。
- ユーザーが作ったスキルとエージェント、AGENTS.md。

## 気を付けること

- サンプルは git で管理しているので、English にするとファイルが変わり、`git pull` でぶつかることがある（ユーザーが書き換えたときと同じ）。README の「English」の段落に一文足す。

## 失敗とみなすこと

- 書き換えてあるサンプルを、確かめずに上書きする。
- 日本語に戻したのに、ファイルが git の中身と違う。

## 本物の AI で確かめたこと（2026-12-04）

English のサンプルにして gemini-3.8-flash を呼んだ（台本は `dev/out/i18n5/pick.py` と `dev/out/i18n5/steps.py`、git の管理外）。書き込みやコマンドの確認が出たところで止めた（`git status` / `git diff` / `git log` だけは通した）。

| 頼んだこと | 結果 |
|---|---|
| Make a ToDo app.（説明だけ English のとき） | todo-app を読み込んだ（3回中3回） |
| Make a simple memo app where I can write and save notes.（説明だけ English のとき） | plan を読み込んだ（3回中3回） |
| Make a simple memo app where I can write and save notes. | plan を読み込み、書く形どおりの計画を見せて止まった（3回中3回） |
| Make a reading log app. Make a plan first. → up to you | 計画を見せて止まり、「up to you」で質問を足さずに reading-log/index.html を書きにいった（3回中3回） |
| Make a ToDo app. | todo-app を読み込み、todo/index.html を書きにいった（3回中3回） |
| Make a weather app. | weather-app を読み込み、weather/index.html を書きにいった（3回中3回） |
| Have checker check the app in app/.（app.js がない） | checker に任せ、app.js がないことを報告した（3回中3回） |
| Commit this change.（直す前の手順4） | メッセージを見せて止まったのは8回中6回。1回はメッセージを見せる前に `git add` を頼み、1回はファイルを読み続けて上限で止まった。commit はしていない。日本語の手順では3回中3回、見せて止まった |
| Commit this change.（直した手順4） | メッセージを見せて止まった（9回中9回、`git add` も commit も頼まなかった） |

## 起動したとき（2026-12-05 に足した）

- その4までに English を選んでいた人は、言語を一度変えるまでサンプルが日本語のままだった。起動したときにも、保存してある言語（`RUDINEX_LANG`）にサンプルを合わせる。言語がまだ決まっていないときは何もしない（画面が言語を決めて保存するときに切り替わる）。
- 起動したときは確認を出さない。書き換えてあるものはそのまま残す（［設定］で言語を変えれば、いつもどおり確認が出る）。

## 一緒に直したもの

- 言語を変えても、会話がないときのチャットの案内の文（「作りたいものを、下の欄に書いて送ってください。…」）が前の言語のままだった。案内の文は画面の文なので、言語を変えたら作り直す（会話の行は今までどおり残す）。
