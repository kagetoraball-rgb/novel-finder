# novel-finder（画面）

小説探しプログラム（作り直し版）の画面。候補一覧・作品ごとの分析結果・評価の入力を行う。
DB（Neon PostgreSQL）へは HTTP SQL API で読み書きする。Python標準ライブラリのみで動く。

## 必要な環境変数

- `DATABASE_URL`：Neonの接続文字列
- `APP_PASSWORD`：設定するとログインが必要になる
- `PORT`：待ち受けポート（Renderが自動で渡す）

## 起動

```
python3 app.py
```
