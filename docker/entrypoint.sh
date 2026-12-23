#!/usr/bin/env bash
# アプリは localhost としか通信しない。その制限を変えずに使えるよう、コンテナの中で中継する
#   画面：コンテナの 8502 → 127.0.0.1:8501（アプリ）
#   LLM ：127.0.0.1:11434 → ホストの Ollama
set -euo pipefail

socat TCP4-LISTEN:8502,fork,reuseaddr TCP4:127.0.0.1:8501 &
socat TCP4-LISTEN:11434,bind=127.0.0.1,fork,reuseaddr \
  "TCP4:host.docker.internal:${OLLAMA_PORT:-11434}" &

# doctor などがすぐ接続しても失敗しないよう、待ち受けが始まるのを待つ（2CAA は 11434、0A は LISTEN）
for _ in {1..50}; do
  grep -q ':2CAA 00000000:0000 0A' /proc/net/tcp && break
  sleep 0.1
done

exec "$@"
