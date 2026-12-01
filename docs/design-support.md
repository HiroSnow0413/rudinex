# 設計：Rudinex の応援（Stripe）

2026-12-01。小さな変更なので、短い設計書にする。

## 1. ねらい

Rudinex は無料のまま、開発と保守の費用を、気に入った人に任意で応援してもらう。応援しなくても、使える機能は変わらない。

- **やらないこと**：毎月の応援、見返り（機能、権利、品物）、部屋やチャットでのお願い、Rudinex の中での決済（各自の PC で動くので、Stripe のキーを置けない）。
- **失敗の形**：「寄付」として集めてしまい、Stripe の規約に触れる。応援が、使うための支払いに見える。間違ったリンク（テスト用、別の場所と違うもの）が公開される。

## 2. 守ること

- 受け取るのは株式会社 WONDER CREATE（ユーザーの選択）。リポジトリに書くのは会社名と、会社サイトの[特定商取引法に基づく表記](https://wonder-create.jp/legal/transactions/)へのリンクだけ。住所、電話番号、メールアドレスは書かない。
- **日本の Stripe では、寄付として受け取れない。** 日本の禁止業種に「個人への寄付」があり、「慈善目的の募金団体」は日本では使えない（[禁止・制限業種](https://stripe.com/ja-jp/legal/restricted-businesses)、2026-12-01 に確認）。受け取れるのは、すでに提供した商品やサービスへのチップ（[チップや寄付の要件](https://support.stripe.com/questions/requirements-for-accepting-tips-or-donations?locale=ja-JP)）。だから、すでに公開している Rudinex への「応援」として受ける。
  - 画面、README、Sponsor ボタンに「寄付」「募金」「donate」と書かない。コードの名前も `SUPPORT_URL` などにする。
  - Payment Link の `submit_type` に `donate` を使わない（URL が `donate.stripe.com` になる）。
- 特定商取引法に基づく表記のページがないことも、日本の禁止業種にあたる。リンクを使えるようにする前に、会社サイトのページに Rudinex の欄を足す。
- ChatGPT のプランの規約（SIWC Terms §3.1「No charge」）：使うために払わせない。見返りも付けない。

## 3. 見え方

設定の「全般」のタブ。リンクがあるとき：

```
┌ Rudinex を応援する ─────────────────────────────────┐
│ Rudinex は無料で使えます。応援しなくても、使える      │
│ 機能は変わりません。開発と保守にはお金がかかるので、  │
│ 役に立ったら応援してもらえるとうれしいです。          │
│ [応援する（Stripe）]                                  │
│ 株式会社 WONDER CREATE が Stripe で受け付けます。     │
│ 特定商取引法に基づく表記                              │
└───────────────────────────────────────────────────────┘
```

- リンクが空の間は、押せない［応援する（準備中）］だけを出す（会社の行は出さない。表記のページに Rudinex の欄がまだないため）。
- リンクは2つとも新しいタブで開く（`rel="noopener noreferrer"`）。
- README の「応援」は、同じ文と、同じリンク。会社の行は、公開の日にリンクと一緒に書く（HTML のコメントに用意しておくと、消し残しで後ろの節まで見えなくなる）。
- GitHub の Sponsor ボタンは `.github/FUNDING.yml` の `custom`。空の間は出ない。

リンクを書く場所は3つ（`rudinex/web/index.html` の `SUPPORT_URL`、`README.md` の「応援」、`.github/FUNDING.yml`）。3つが同じか、決めた行のとおりか、本番の Stripe のリンクかを、テスト（`tests/test_support.py`）で確かめる。

## 4. 公開の日の手順

**本番で、自分のカードを使って試さない。** 本物の支払い方法で本番を試すことは、Stripe の規約で禁止されている（[テスト](https://docs.stripe.com/testing)）。支払いは Stripe のサンドボックスで試し、本番は支払わずに見る。

1. 会社サイトの特定商取引法のページに「Rudinex の応援」の欄を足す（文面は公開の前に確認する）。
2. Stripe のサンドボックスに、次の表のとおり Payment Link を作り、テスト用のカードで支払う。「ひとこと」が届くこと、支払いのあとの画面の文を確かめる。

| 設定 | 値 |
|---|---|
| 商品名 | Rudinex の応援 |
| 説明 | すでに無料で公開している Rudinex の、開発と保守への応援です。お支払いの有無で、使える機能は変わりません。 |
| 金額 | お客様が決める（はじめの値 1,000 円、100 円から） |
| 支払い | 1回だけ |
| 入力欄（カスタムフィールド） | テキスト。「ひとこと（作ってほしい機能など）」。「オプションのマークを付ける」（任意になり、画面に「オプション」と出る） |
| ボタンの種類 | 「支払う」（`donate` にしない） |
| Managed Payments | オフ（**初めはオン**。オンだと販売者が Stripe になり、特定商取引法の表記と合わない。あとから変えられない） |
| Stripe プロフィールに追加 | オフ（**初めはオン**。頼んでいない所に載せないため） |

3. 本番に、同じ設定の Payment Link を1本作る。URL は本番の画面から写す。**テスト用の URL から `test_` を取っても、本番の URL にはならない**（同じ番号の、別の本番のリンクが開くことがある）。支払わずに開き、文、金額、特定商取引法の表記へのリンクを見る。
4. リポジトリを公開する。リンクを使えるようにするのは、この日に合わせる（応援は、すでに公開しているものへの支払いとして受けるため）。
5. 次の3か所を、この行のとおりに書き換える（`https://buy.stripe.com/xxxx` は本番のリンク。付けてよいのは `?locale=ja` だけ）。書いたら `uv run pytest tests/test_support.py` で確かめて push する。

`rudinex/web/index.html`（`LAW_URL` の行は今のまま）：

```
let SUPPORT_URL = "https://buy.stripe.com/xxxx";
const LAW_URL = "https://wonder-create.jp/legal/transactions/";
```

`README.md` の「応援」（［応援する（準備中）］の行を、次の2行に替える）：

```
[応援する（Stripe）](https://buy.stripe.com/xxxx)

応援は、株式会社 WONDER CREATE が Stripe で受け付けます（[特定商取引法に基づく表記](https://wonder-create.jp/legal/transactions/)）。
```

`.github/FUNDING.yml`（`custom:` の行を替える）：

```
custom: ["https://buy.stripe.com/xxxx"]
```

6. GitHub のリポジトリの Settings → General → Features で「Sponsorships」を選ぶ。リポジトリのページに Sponsor ボタンが出て、本番のリンクが開くことを見る（支払わない）。
7. Rudinex を起動し直し、設定の［応援する（Stripe）］と「特定商取引法に基づく表記」が開くことを見る（支払わない）。

## 5. ほかの方法と、選ばなかった理由

| 方法 | 選ばなかった理由 |
|---|---|
| 応援グッズ（デジタル品）を売る | 品物の用意と受け渡しが要る |
| GitHub Sponsors | 会社（組織）で受けるには、順番待ちの申し込みが要る。払う人にも GitHub のアカウントが要る。あとから足せる |
| 決済を Rudinex に組み込む | 各自の PC で動くので、Stripe のキーを置けない |

ユーザーは、Payment Link を新しいタブで開く形を選んだ（2026-12-01）。
