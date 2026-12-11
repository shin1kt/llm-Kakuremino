"""復元タブ。"""

from datetime import datetime

import streamlit as st

from kakuremino import workflow
from kakuremino.config import Config
from kakuremino.files import DecodeError, decode_text
from kakuremino.restore.report import RestoreReport
from kakuremino.restore.restorer import restore_text
from kakuremino.store.crypto import WrongPasswordError
from kakuremino.store.session import SessionError, SessionInfo
from kakuremino.ui import components, state


def session_label(info: SessionInfo) -> str:
    when = info.created_at.astimezone().strftime("%Y/%m/%d %H:%M:%S")
    return f"{info.memo or '（メモなし）'} · {when} · {info.count}件 · {info.session_id[:4]}"


def _load_upload() -> None:
    upload = st.session_state.reply_upload
    if upload is None:
        return
    try:
        st.session_state.reply_text = decode_text(upload.getvalue())
    except DecodeError as e:
        st.session_state.reply_error = str(e)


def render(config: Config) -> None:
    st.markdown("#### ミノを脱がせる")
    st.caption(
        "クラウドAIの返事をはりつけると、トークンを元の言葉にもどします。ここではAIは使いません。"
    )
    side, main = st.columns([1, 2], gap="medium")
    with side, components.card("restore8"):
        _choose_session(config)
    with main:
        with components.card("restore9"):
            st.markdown("**AIの返事**")
            st.file_uploader(
                "ファイルからよむ（.txt / .md）",
                type=["txt", "md"],
                key="reply_upload",
                on_change=_load_upload,
            )
            if error := st.session_state.pop("reply_error", None):
                st.error(error)
            text = st.text_area("または、はりつける", height=220, key="reply_text")
            session = state.restore().session
            ready = session is not None and bool(text.strip())
            if st.button("ミノを脱がせる", type="primary", disabled=not ready) and session:
                state.restore().report = restore_text(
                    text, session.mappings, workflow.scale_factor(session)
                )
            if session is None:
                st.caption("先に、左で対応表をひらいてください。")
        if report := state.restore().report:
            _render_report(report)


def _choose_session(config: Config) -> None:
    st.markdown("**どの対応表で戻す？**")
    rs, memory = state.restore(), state.sessions()
    infos = {i.session_id: i for i in state.store(config).list()}
    unsaved = [key for key in reversed(memory) if key not in infos]
    options = [*unsaved, *infos]
    if not options:
        st.caption("対応表がまだありません。「マスク」で作ってください。")
        rs.session, rs.report, rs.opened = None, None, ""
        return

    def label(key: str) -> str:
        if key in infos:
            return session_label(infos[key])
        session = memory[key]
        when = datetime.fromisoformat(session.created_at).strftime("%H:%M:%S")
        return f"未保存 · {when} · {len(session.mappings)}件 · {key[:4]}"

    if st.session_state.get("chosen_session") not in options:
        st.session_state.pop("chosen_session", None)
    chosen = st.radio(
        "対応表", options, format_func=label, label_visibility="collapsed", key="chosen_session"
    )
    if chosen != rs.opened:
        rs.session, rs.report, rs.opened = None, None, chosen
    if chosen in memory:
        rs.session = memory[chosen]
    elif rs.session is None:
        with st.form("open_form", clear_on_submit=True, border=False):
            password = st.text_input("合言葉", type="password")
            submitted = st.form_submit_button("対応表をひらく", width="stretch")
        if submitted:
            try:
                rs.session = state.store(config).load(chosen, password)
                st.rerun()
            except (SessionError, WrongPasswordError) as e:
                st.error(str(e))
    if rs.session:
        st.success("対応表をひらきました")


def _render_report(report: RestoreReport) -> None:
    with components.card("restore10"):
        st.markdown("**元にもどした結果**")
        components.restored_text(report.segments)
        with st.expander("コピーする"):
            st.code(report.text, language=None, wrap_lines=True)
        st.download_button(
            "テキスト（.md）で保存",
            report.text.encode(),
            file_name="restored.md",
            mime="text/markdown",
            on_click="ignore",
        )
    with components.card("restore11"):
        st.markdown("**もどしたレポート**")
        st.success(f"{report.restored}か所を元にもどしました")
        if report.fuzzy:
            st.caption(f"ゆれた書き方 {len(report.fuzzy)}件をふくみます：")
            st.text("、".join(dict.fromkeys(report.fuzzy)))
        if report.unknown:
            st.error(
                f"要確認：対応表にないトークンが{len(report.unknown)}件あります。"
                "AIが作ったものか、別の資料のものです。手で書きかえてください。"
            )
            st.text("、".join(report.unknown))
        if report.irreversible:
            st.warning("「桁だけ残す」で隠した数字は、元に戻せません。")
            st.text("、".join(report.irreversible))
        if report.estimates:
            st.warning(
                "対応表にない金額があります。AIが計算した値なら、係数で割り戻すと次のとおりです"
                "（参考値。自動では置きかえていません）。"
            )
            st.dataframe(
                [{"AIの返事": a, "割り戻した値": b} for a, b in report.estimates],
                hide_index=True,
            )
        if report.unused:
            st.info(
                f"使われなかったトークン {len(report.unused)}件。"
                "返事に出てこなかっただけなので、問題ありません。"
            )
            st.text("、".join(report.unused))
