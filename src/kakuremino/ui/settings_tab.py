"""辞書・設定タブとセッションタブ。"""

import math
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import streamlit as st

from kakuremino.config import Config, OllamaConfig
from kakuremino.detect.dictionary import (
    load_dictionary,
    load_excludes,
    parse_dictionary,
    save_dictionary,
    save_excludes,
)
from kakuremino.files import DecodeError
from kakuremino.models import TYPE_LABELS, EntityType
from kakuremino.ollama_client import OLLAMA_ERRORS, RemoteHostError, list_models
from kakuremino.store.session import SessionError, expires_at
from kakuremino.ui import components, state
from kakuremino.ui.restore_tab import session_label

PROMPT_DIR = Path("~/.kakuremino/prompts")
_LABEL_TO_TYPE = {label: t for t, label in TYPE_LABELS.items()}


@st.cache_data(ttl=15, show_spinner=False)
def _models(host: str, allow_remote: bool) -> list[str] | None:
    """モデルの一覧。接続できなければ None。"""
    try:
        return list_models(OllamaConfig(host=host, allow_remote=allow_remote))
    except (RemoteHostError, *OLLAMA_ERRORS):
        return None


def _current_models(config: Config) -> list[str] | None:
    return _models(config.ollama.host, config.ollama.allow_remote)


def _has_model(config: Config, models: list[str]) -> bool:
    name = config.ollama.model
    return (name if ":" in name else f"{name}:latest") in models


def ollama_badge(config: Config) -> None:
    models = _current_models(config)
    place = "ローカル" if config.ollama.is_local else "ローカル以外"
    if models is None:
        st.badge("Ollama につながりません", icon=":material/error:", color="red")
    elif not _has_model(config, models):
        st.badge("モデルがありません。えらびなおしてください", color="orange")
    else:
        st.badge(
            f"Ollama 接続中 · {config.ollama.model} · {place}",
            color="green" if config.ollama.is_local else "orange",
        )


def _sync_model(key: str) -> None:
    st.session_state.set_model = st.session_state[key]


def model_select(config: Config, key: str) -> None:
    """モデルの選択。複数の場所に置くので、値は set_model にまとめる。"""
    current = st.session_state.set_model
    options = list(dict.fromkeys([current, *(_current_models(config) or [])]))
    st.session_state[key] = current
    st.selectbox("モデル", options, key=key, on_change=_sync_model, args=(key,))


def render(config: Config) -> None:
    main, side = st.columns([3, 2], gap="medium")
    with main:
        with components.card("settings12"):
            _dictionary(config)
        with components.card("settings13"):
            _excludes(config)
    with side:
        st.caption(
            "ここでの設定は、画面を閉じるまで有効です。"
            "ずっと使う設定は ~/.kakuremino/config.toml に書いてください。"
        )
        with components.card("settings14"):
            _ollama(config)
        with components.card("settings15"):
            st.markdown("**さがす種類**")
            columns = st.columns(2)
            for i, t in enumerate(EntityType):
                columns[i % 2].checkbox(
                    "すべての数字" if t is EntityType.NUMBER else TYPE_LABELS[t],
                    key=f"set_type_{t.value}",
                )
        with components.card("settings16"):
            st.markdown("**トークンの形**")
            st.text_input("書式", key="set_format")
            if st.session_state.format_error:
                st.error(st.session_state.format_error)
            sample = config.mask.token_format.format(type="PERSON", num=1)
            st.caption("見本")
            st.text(sample)
            if not sample.startswith("[") or not sample.endswith("]"):
                st.caption("角括弧以外の形にすると、AIが書き方をくずしたときに戻せません。")


def _dictionary(config: Config) -> None:
    path = config.detect.dictionary_csv
    st.markdown("#### いつもかくす言葉（辞書）")
    st.caption("顧客名や社内のコードネームなど、AIが知らない言葉を登録しておくと必ずかくします。")
    try:
        words = load_dictionary(path)
    except (OSError, DecodeError):
        st.error(f"辞書を読めません: {path}")
        return
    version = st.session_state.setdefault("dict_version", 0)
    # 空の表だと列が作られないので、空行を1つ入れる
    initial: list[dict[str, str | None]] = [{"言葉": w, "種類": TYPE_LABELS[t]} for w, t in words]
    rows = st.data_editor(
        initial or [{"言葉": None, "種類": None}],
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        key=f"dict_editor_{version}",
        column_config={
            "言葉": st.column_config.TextColumn(width="large"),
            "種類": st.column_config.SelectboxColumn(options=list(_LABEL_TO_TYPE)),
        },
    )
    if st.button("辞書を保存", type="primary"):
        entries = {
            str(r["言葉"]).strip(): _LABEL_TO_TYPE.get(r["種類"], EntityType.CUSTOM)
            for r in rows
            if r.get("言葉") and str(r["言葉"]).strip()
        }
        _saved("dict_version", lambda: save_dictionary(path, list(entries.items())))
    upload = st.file_uploader("CSVを読みこむ（語句,種別）", type=["csv"], key=f"dict_csv_{version}")
    if upload and st.button("CSVの言葉を辞書に足す"):
        try:
            merged = dict(words) | dict(parse_dictionary(upload.getvalue()))
        except DecodeError as e:
            st.error(str(e))
            return
        _saved("dict_version", lambda: save_dictionary(path, list(merged.items())))


def _excludes(config: Config) -> None:
    path = config.detect.exclude_csv
    st.markdown("#### かくさない言葉")
    st.caption("自社名など、あえて残したい言葉。1行に1つずつ書いてください。")
    try:
        words = load_excludes(path)
    except (OSError, DecodeError):
        st.error(f"除外リストを読めません: {path}")
        return
    version = st.session_state.setdefault("exclude_version", 0)
    text = st.text_area(
        "かくさない言葉",
        "\n".join(words),
        key=f"exclude_{version}",
        label_visibility="collapsed",
    )
    if st.button("かくさない言葉を保存"):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        _saved("exclude_version", lambda: save_excludes(path, list(dict.fromkeys(lines))))


def _saved(version_key: str, action: Callable[[], None]) -> None:
    try:
        action()
    except OSError:
        st.error("保存できませんでした。")
        return
    # 保存した側の入力欄だけを作りなおして、保存した内容を読みこませる
    st.session_state[version_key] += 1
    st.toast("保存しました")
    st.rerun()


def _ollama(config: Config) -> None:
    st.markdown("**ローカルLLM（Ollama）**")
    st.text_input("接続先", key="set_host")
    if not config.ollama.is_local:
        st.error(
            "接続先がこのPCの外です。原文がネットワークに流れるため、"
            "設定ファイルで ollama.allow_remote = true にしないかぎり接続しません。"
            if not config.ollama.allow_remote
            else "接続先がこのPCの外です。原文がネットワークに流れます。"
        )
    model_select(config, key="set_model_settings")
    prompts = [str(p) for p in sorted(PROMPT_DIR.expanduser().glob("*.txt"))]
    st.selectbox(
        "プロンプト",
        list(dict.fromkeys(["", st.session_state.set_prompt, *prompts])),
        format_func=lambda p: Path(p).name if p else "標準",
        key="set_prompt",
        help=f"{PROMPT_DIR} に .txt を置くと、ここでえらべます。",
    )
    st.number_input("一度に読む文字数", min_value=200, max_value=20000, step=100, key="set_chunk")
    if st.button("つながるか試す"):
        _models.clear()
        models = _current_models(config)
        if models is None:
            st.error("つながりません。Ollama が起動しているか確かめてください。")
        else:
            st.success(f"つながりました（モデル{len(models)}個）")


def render_sessions(config: Config) -> None:
    st.markdown("#### しまってある対応表（セッション）")
    st.caption("このPCの中に暗号化して保存されています。消すと元にもどせなくなります。")
    days = config.store.auto_delete_days
    if days:
        st.caption(
            f"作ってから{days}日たった対応表は、画面を開いたときに自動で削除します"
            "（設定ファイルの store.auto_delete_days で変えられます）。"
        )
    else:
        st.caption(
            "自動では削除しません。古い対応表を自動で消すには、"
            "設定ファイルの store.auto_delete_days に日数を入れてください。"
        )
    purged = st.session_state.get("purged", 0)
    if purged > 0:
        st.info(f"{days}日より前の対応表を{purged}件、自動で削除しました。")
    elif purged < 0:
        st.warning("古い対応表を自動で削除できませんでした。")
    store = state.store(config)
    try:
        infos = store.list()
    except OSError:
        st.error(f"保存先のフォルダを読めません: {config.store.session_dir}")
        return
    if not infos:
        st.caption("まだありません。")
    now = datetime.now().astimezone()
    for info in infos:
        left, right = st.columns([5, 1], vertical_alignment="center")
        label = session_label(info)
        if days:
            # 残りの日数は切り上げる（残り19日と1時間なら「あと20日」）
            seconds = (expires_at(info, days) - now).total_seconds()
            left_days = max(0, math.ceil(seconds / 86400))
            label += f" · あと{left_days}日で自動削除"
        left.text(label)
        with right.popover("削除"):
            st.write("この対応表では元に戻せなくなります。")
            if st.button("削除する", type="primary", key=f"delete_{info.session_id}"):
                try:
                    store.delete(info.session_id)
                    state.sessions().pop(info.session_id, None)
                except (OSError, SessionError):
                    st.error("削除できませんでした。")
                else:
                    st.rerun()
