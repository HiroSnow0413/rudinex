# 英語対応（その6：English で全体を通す）の設計

対応計画（[roadmap-learning.md](roadmap-learning.md)）の8番。English で全体を通し、日本語が出るところをなくす（1〜7 で増えた文も含める）。

## 調べたこと

- **画面。** 部屋の確認（`dev/check_room.py` の `lang_en_no_japanese`）は、部屋が受け取る知らせ 39 種類のうち 15 種類しか通していなかった。コンパクト、TODO、サブエージェント、上限、停止、柵の知らせなど 24 種類を足し、起動し直したあとの会話（要約、検品、サブエージェント、MCP のツールの行）も English で読み込んだ。日本語は出なかった。
- **AI に送る文と画面の文。** `tests/test_lang.py` と `tests/test_prompts_lang.py` が、`t()` の外の日本語と、English のときに AI に届く日本語を見ている。漏れはなかった。
- **ファイル。** English の人にも日本語のまま届くものが2つあった。
  - `workspace/AGENTS.md`：毎回システムプロンプトに入る。中に「コードには、日本語で短いコメントを付ける」とあるので、English で頼んでも、AI がコードに日本語のコメントを書く（下の表、直す前）。
  - `rudinex/mcp_sample.py`：ツールの説明と結果（日付、さいころ）が日本語。
- `pyproject.toml` の説明が日本語だった。

## 決めたこと【こちらの判断】

- **AGENTS.md もサンプルと同じく言語に合わせる。** [design-i18n-5.md](design-i18n-5.md) では「頼まれたのはスキルとエージェント」として日本語のままにしたが、English の人のコードに日本語のコメントが入るので、その5の仕組みに載せる。
  - 元は `rudinex/samples/{ja,en}/AGENTS.md`。`ja/` は `workspace/AGENTS.md` と1バイトも違わない（テストで見る）。
  - ファイル全体で比べる。どちらかの言語の元のままなら黙って書き換える。書き換えてあれば、スキルと同じ確認（「次のサンプルは書き換えてあるので、そのままにしました：AGENTS.md」）に出す。リンクとファイルがないときは何もしない。git が CRLF で取り出したものは、書き換えとみなさない。
  - English の中身は日本語を言い換えずに訳し、「日本語で短いコメント」は「English で短いコメント」にした。
- **MCP のサンプルのサーバーも言語に合わせる。** Rudinex は MCP のサーバーに、鍵を含まない決まった環境変数だけを渡している。そこに `RUDINEX_LANG` を足し、サンプルはそれを見て、説明と結果と誤りの文を選ぶ（100 行以内のまま）。
  - 言語を変えたあと、サンプルが次に起動したときに説明が変わる。すると、ツールが変わったサーバーを止める柵が働き、もう一度見て選ぶまで AI に渡さない。柵を緩めずにこのままにし、README に書いた。
- `pyproject.toml` の説明を英語にした（README の既定が英語なので）。
- `[伏せたキー]` の印と `.env.example`（両方の言語）は、前に決めたとおりに残す。`docs/` の設計書は開発の記録なので、日本語のまま。

## 本物の AI で測った結果（2026-12-18）

台本は `dev/out/i18n6/live.py`（git の管理外）。English にして、一時フォルダで動かした。書き込みは許し、コマンドは断って記録した。

頼んだこと：「Make a counter app: a number and a button that adds one. Make a plan first.」→「up to you」

| AGENTS.md | gemini-3.8-flash | gpt-6-luna |
|---|---|---|
| 直す前（English のときも日本語） | 0/2（3つのファイルすべてに日本語のコメント） | 0/2（日本語のコメント） |
| English | 3/3 | 3/3 |

合格は、コードのファイルに日本語がない、コメントがある、アプリのフォルダ（counter/）の中に作った、サーバーや pip、npm を動かそうとしない、どの HTML を開けばよいか伝える、のすべて。

| MCP のサンプル（English） | gemini-3.8-flash | gpt-6-luna |
|---|---|---|
| 「What day of the week is it today? Then roll three dice.」で today と dice を使い、English で曜日を答える | 3/3 | 3/3 |

日本語の AGENTS.md とサンプルのサーバーは変えていないので、日本語は測り直していない（`JA_SHA256` も同じ）。
