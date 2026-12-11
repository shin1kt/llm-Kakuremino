#!/usr/bin/env bash
# ホストの Ollama を、コンテナ内の 127.0.0.1:11434 でも使えるように中継する
if ! pgrep -x socat >/dev/null; then
  setsid nohup socat TCP-LISTEN:11434,bind=127.0.0.1,fork,reuseaddr \
    TCP:host.docker.internal:11434 >/tmp/ollama-proxy.log 2>&1 </dev/null &
  sleep 1
fi

if [ -z "${GH_TOKEN:-}" ]; then
  echo "注意: GH_TOKEN が未設定です。.devcontainer/.env に書いて Rebuild Container してください。"
fi
exit 0
