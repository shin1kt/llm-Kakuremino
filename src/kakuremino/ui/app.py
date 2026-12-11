"""Streamlit の画面。`kakuremino ui` から起動する。"""

import sys
from pathlib import Path

import streamlit as st

from kakuremino.config import LOCAL_HOSTS, ConfigError, load_config
from kakuremino.ui import components, mask_tab, restore_tab, settings_tab, state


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
        mask_tab.render(config)
    with tabs[1]:
        restore_tab.render(config)
    with tabs[2]:
        settings_tab.render(config)
    with tabs[3]:
        settings_tab.render_sessions(config)


main()
