# Sakana AI Discord Bot

Sakana AI の `sakana-namazu` を利用する Discord Bot です。OpenAI互換APIをPython SDKから呼び出します。

## Features

- `/ai` — Sakana AIに質問
- `/ai-reset` — 実行したユーザー自身の会話履歴を削除
- `/ai-info` — 使用モデルと履歴設定を表示
- Discordユーザー単位で会話履歴を保存
- 会話履歴はサーバーをまたいで共通
- SQLiteによる履歴の永続化
- APIの利用可能クレジット不足を検知し、無駄な再試行を行わない

## Requirements

- Python 3.10以降
- Discord Bot application
- Sakana AI API key

## Environment variables

ホスティングサービスの設定画面で、次の環境変数を登録してください。

| Variable | Description |
| --- | --- |
| `DISCORD_TOKEN` | Discord Bot token |
| `SAKANA_API_KEY` | Sakana AI API key |

APIキーやBotトークンをソースコードに直接記載しないでください。

## Installation

依存関係をインストールします。

```bash
pip install -r requirements.txt
```

環境変数を設定したうえで、次のファイルを起動してください。

```bash
python bot.py
```

MWSなどのホスティングサービスでは、起動ファイルを `bot.py` に設定してください。

## Data storage

会話履歴は `data/conversations.db` に保存されます。再起動後も履歴を保持するには、ホスティングサービス側でこのファイルが保存される永続ストレージを利用してください。

履歴はDiscordユーザーIDごとに管理され、直近20メッセージ（最大10往復）を保持します。サーバーごとには分離されません。

## API endpoint

- Base URL: `https://api.sakana.ai/v1`
- Model: `sakana-namazu`

クレジット残高不足の場合は、Sakana AIのBilling画面で残高を確認してください。

## Notes

- Botはスラッシュコマンドを使用します。Message Content Intentは必要ありません。
- `/ai` の応答は実行したユーザーにのみ表示されます。
- このリポジトリにAPIキーやDiscordトークンをコミットしないでください。

## License

MIT
