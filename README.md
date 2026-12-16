# mokkoの旅マップ

ブログ「Viaggio～旅～」と YouTube「mokkoの旅チャンネル」で紹介した場所を、ひとつの地図にまとめたサイトです。
GitHub Pages（無料）で公開し、GitHub Actions（無料）で **毎日 9:00 に新しい記事・動画を確認して自動で追加** します。AI は使いません。

## はじめての公開手順（1回だけ）

1. **GitHub のアカウントを作る**  
   https://github.com/signup から無料で作れます。
2. **リポジトリ（保存場所）を作る**  
   右上の「＋」→「New repository」  
   - Repository name：`mokko-travel-map`（好きな名前でも可。URL の一部になります）  
   - **Public** を選ぶ（無料で公開するには Public が必要です）  
   - そのまま「Create repository」
3. **ファイルを入れる**  
   作ったページの「uploading an existing file」を押し、このフォルダの中身（`docs`、`scripts`、`.github`、`README.md`）をまとめてドラッグして「Commit changes」。  
   ※ `.github` は Mac では隠しフォルダです。Finder で **command + shift + .（ピリオド）** を押すと表示されます。
4. **公開の設定**  
   リポジトリの「Settings」→ 左の「Pages」→「Source」を **GitHub Actions** にする。
5. **初回の更新を動かす**  
   「Actions」タブ →「旅マップを更新」→「Run workflow」。数分で緑のチェックになります。
6. **サイトを見る**  
   `https://（あなたのユーザー名）.github.io/mokko-travel-map/`

## 自動更新のしくみ

`scripts/update.py` が次の順で動きます。

1. ブログの RSS で一番新しい記事番号を調べ、地図にまだない記事を順に読む
2. YouTube チャンネルの新着（最新15本。ショートを含む）を読む
3. 位置を決める（国土地理院の住所検索・無料）
   - 記事に住所が書いてあれば → その住所（正確）
   - タイトルの（ ）の地名、例「ラーメン王来軒　（阿蘇）」→ 町の中心付近
   - 「旅しよう日本 ○日目」→ 同じ日の場所にまとめる
   - 同じ名前で近い場所がすでにあれば → そこに記事・動画を追加
4. 電話・営業時間・定休日・料金・訪問日は、記事の終わりの書き方から読み取る
5. `docs/places.json` を書き換えて、サイトを公開し直す

**場所が分からなかった記事・動画** は地図には入れず、`scripts/review.json` に残します。
たまに見て、必要なら手で直すか、Claude にまとめて頼んでください。

## よくある操作

- **今すぐ更新したい**：「Actions」→「旅マップを更新」→「Run workflow」
- **曜日・時刻を変えたい**：`.github/workflows/update.yml` の `cron` を変更（UTC 表記。日本時間 −9 時間）
- **場所の情報を直したい**：`docs/places.json` を GitHub 上で編集して保存すると、数分でサイトに反映されます

## 注意

- 2か月間リポジトリに変更がないと、GitHub が自動更新を止めることがあります。メールが届いたら「Actions」で再開してください（新しい記事があれば毎回変更が入るので、普段は止まりません）。
- 自動追加の紹介文は、記事の書き出しをそのまま使っています。
