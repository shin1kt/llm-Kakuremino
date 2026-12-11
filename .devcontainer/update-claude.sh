#!/usr/bin/env bash
# オフラインなどで更新に失敗しても、コンテナは使えるようにする
timeout 180 claude update || echo "注意: Claude の更新に失敗しました。現在のバージョンのまま続行します。"
exit 0
