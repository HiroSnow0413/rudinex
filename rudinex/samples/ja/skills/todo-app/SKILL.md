---
name: todo-app
description: "ToDo アプリ（HTML・CSS・JS。ブラウザの localStorage に保存）の作り方"
metadata:
  icon: book-green
---
# ToDo アプリの作り方

## 作るもの
- やることを追加・完了・削除できる Web アプリ。ページを閉じても中身が残る（localStorage に保存）。
- ファイルは todo/index.html、todo/style.css、todo/app.js の3つ。

## 手順
1. list_files で、todo/ がもうあるかを確かめる。
2. index.html：入力欄、追加ボタン、一覧（ul）を作る。
3. app.js
   - データは { id, text, done } の配列で持ち、変えるたびに localStorage.setItem("todos", JSON.stringify(配列)) で保存する。
   - 開いたときに localStorage.getItem("todos") から読み戻す。
   - 一覧を描き直す処理は、render() という関数1つにまとめる。
   - 画面に文字を入れるときは textContent を使う（innerHTML は使わない）。
4. style.css：完了したものには取り消し線を引く。
5. 最後に「todo/index.html をブラウザで開いてください」と伝える。
