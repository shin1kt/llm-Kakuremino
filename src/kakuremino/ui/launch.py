"""Streamlit の起動。"""

import sys
from pathlib import Path

# 外部への通信や公開につながる設定は、ここで必ず上書きする
OPTIONS = {
    "server.address": "127.0.0.1",
    "server.headless": "true",
    "server.fileWatcherType": "none",
    "browser.gatherUsageStats": "false",
    "client.toolbarMode": "minimal",
    # エラー画面に原文が出ないようにする
    "client.showErrorDetails": "none",
    "theme.base": "light",
    "theme.primaryColor": "#2F6B4F",
    "theme.backgroundColor": "#F6F4EE",
    "theme.secondaryBackgroundColor": "#FFFFFF",
    "theme.textColor": "#2A2824",
    "theme.borderColor": "#E4DFD3",
    "theme.baseRadius": "14px",
    "theme.font": "'Zen Maru Gothic', 'Hiragino Maru Gothic ProN', 'BIZ UDPGothic', "
    "'Noto Sans CJK JP', sans-serif",
}


def command(config: Path | None, port: int) -> list[str]:
    app = Path(__file__).with_name("app.py")
    cmd = [sys.executable, "-m", "streamlit", "run", str(app), f"--server.port={port}"]
    cmd += [f"--{key}={value}" for key, value in OPTIONS.items()]
    if config:
        cmd += ["--", str(config.resolve())]
    return cmd
