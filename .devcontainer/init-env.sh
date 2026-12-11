#!/bin/sh
# ホスト側で実行される。.env が無ければ雛形から作る（既存の .env は上書きしない）
cd "$(dirname "$0")" || exit 1
if [ ! -f .env ]; then
  (umask 077 && cp .env.example .env && chmod 600 .env)
  echo ".devcontainer/.env を作成しました。GH_TOKEN を記入してください。"
fi
