---
name: weather-app
description: "お天気アプリ（HTML・CSS・JS。Open-Meteo の API を使い、API キーは不要）の作り方"
metadata:
  icon: book-yellow
---
# お天気アプリの作り方

## 作るもの
- 都市を選ぶと、今の気温と天気、この先7日間の最高・最低気温を表示する Web アプリ。
- ファイルは weather/index.html、weather/style.css、weather/app.js の3つ。

## 天気のデータ
- Open-Meteo（https://open-meteo.com/）を使う。API キーは要らない。
- URL の例（東京）：
  https://api.open-meteo.com/v1/forecast?latitude=35.68&longitude=139.76&current=temperature_2m,weather_code&daily=temperature_2m_max,temperature_2m_min,weather_code&timezone=Asia%2FTokyo
- weather_code は数字なので、日本語に直して表示する。
  0=快晴、1〜3=晴れ・くもり、45と48=霧、51〜67=雨、71〜77=雪、80〜82=にわか雨、85と86=にわか雪、95〜99=雷雨

## 手順
1. list_files で、weather/ がもうあるかを確かめる。
2. index.html：都市を選ぶ select（東京、大阪、札幌、福岡、那覇）と、結果を出す場所を作る。
3. app.js：fetch で上の URL を呼び、結果を表示する。失敗したら「天気を取得できませんでした」と出す。
4. style.css：見やすい最低限の見た目にする。
5. 最後に「weather/index.html をブラウザで開いてください」と伝える。

## 注意
- サーバーは立ち上げない。ファイルをダブルクリックで開けば動く作りにする。
