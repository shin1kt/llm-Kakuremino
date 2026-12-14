"""Streamlit の画面。`kakuremino ui` から起動する。"""

import sys
from collections.abc import Callable
from pathlib import Path

import streamlit as st

from kakuremino import log
from kakuremino.config import LOCAL_HOSTS, Config, ConfigError, load_config
from kakuremino.ui import components, mask_tab, restore_tab, settings_tab, state

UNEXPECTED = (
    "思わぬエラーが起きました（{name}）。入力した内容は残っています。"
    "もう一度ためすか、ページを読みこみなおしてください。"
)


def _safely(render: Callable[[Config], None], config: Config) -> None:
    """タブを表示する。思わぬエラーは、原文を含みうる詳しい内容を出さずに知らせる。

    st.rerun・st.stop は BaseException なので、ここでは止めない。"""
    try:
        render(config)
    except Exception as e:
        log.event("ui_error")
        st.error(UNEXPECTED.format(name=type(e).__name__))


def main() -> None:
    st.set_page_config(page_title="カクレミノ", page_icon="🌾", layout="wide")
    if st.get_option("server.address") not in LOCAL_HOSTS:
        st.error(
            "ほかのPCから見える状態で起動しています。"
            "`kakuremino ui` コマンドから起動しなおしてください。"
        )
        st.stop()
    try:
        config = load_config(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
    except ConfigError as e:
        st.error(str(e))
        st.stop()
    state.init(config)
    state.purge_once(config)
    config = state.current_config(config)

    st.html(components.CSS)
    left, right = st.columns([2, 1], vertical_alignment="center")
    left.html(
        f'<div class="km-header">{components.LOGO}<div><b>カクレミノ</b>'
        "<small>だいじな情報に、ミノをかぶせて。</small></div></div>"
    )
    with right:
        settings_tab.ollama_badge(config)

    tabs = st.tabs(["マスク", "復元", "辞書・設定", "セッション"])
    with tabs[0]:
        _safely(mask_tab.render, config)
    with tabs[1]:
        _safely(restore_tab.render, config)
    with tabs[2]:
        _safely(settings_tab.render, config)
    with tabs[3]:
        _safely(settings_tab.render_sessions, config)


main()
