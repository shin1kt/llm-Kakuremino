"""画面の状態（st.session_state）の管理。"""

from dataclasses import dataclass, field
from typing import Any, Literal

import streamlit as st
from pydantic import ValidationError

from kakuremino.config import Config
from kakuremino.formats.base import MaskedFile
from kakuremino.mask.masker import MaskResult
from kakuremino.models import EntityType, Session, Span
from kakuremino.restore.report import RestoreReport
from kakuremino.store.session import SessionStore


@dataclass
class FileJob:
    """マスク済みファイルを作るファイル1つ（PDF・Office）。"""

    name: str
    data: bytes
    # まとめた中での番号（1から）
    number: int
    # このファイルから読んだ文章（PDF では、マスクのときの読み取り結果と見くらべる）
    text: str
    # 保存するときの名前（元のファイル名は使わない）
    out_name: str = ""
    masked: MaskedFile | None = None
    error: str = ""


@dataclass
class MaskState:
    stage: Literal["input", "review", "result"] = "input"
    text: str = ""
    # 画面に出す資料の名前（ファイルが複数なら「3つのファイル（…）」）
    file_name: str = ""
    # 対応表に記録する、元のファイル名
    sources: list[str] = field(default_factory=list)
    spans: list[Span] = field(default_factory=list)
    disabled: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)
    # ファイルから読んだときの注意（OCR が必要なページなど）
    notices: list[str] = field(default_factory=list)
    # 本文以外の情報（PDF のメタデータなど）が始まる位置
    extras_start: int | None = None
    # マスク済みファイルを作るファイル（PDF・Office）
    files: list[FileJob] = field(default_factory=list)
    # 文章を書きかえたため、マスク済みファイルを作らなかった
    file_skipped: bool = False
    # マスクしない範囲（複数のファイルをまとめたときの見出しの「## ファイル1：」）
    locked: list[tuple[int, int]] = field(default_factory=list)
    result: MaskResult | None = None
    # 「ミノをかぶせる」のたびに作り、保存するまではここにだけある
    session: Session | None = None
    saved: bool = False


@dataclass
class RestoreState:
    session: Session | None = None
    # どの選択肢で開いたか。選び直したら session を捨てる
    opened: str = ""
    report: RestoreReport | None = None
    # Office ファイルを復元したときの (ファイル名, 中身)
    restored_file: tuple[str, bytes] | None = None


def mask() -> MaskState:
    value = st.session_state.mask_state
    assert isinstance(value, MaskState)
    return value


def restore() -> RestoreState:
    value = st.session_state.restore_state
    assert isinstance(value, RestoreState)
    return value


def sessions() -> dict[str, Session]:
    """この画面でマスクした対応表。保存し忘れても、画面を閉じるまでは復元に使える。"""
    value = st.session_state.sessions
    assert isinstance(value, dict)
    return value


def store(config: Config) -> SessionStore:
    return SessionStore(config.store.session_dir)


def purge_once(config: Config) -> None:
    """画面を開いたときに1回だけ、設定の日数より古い対応表を消す。消した数を覚えておく。"""
    if "purged" in st.session_state:
        return
    try:
        st.session_state.purged = store(config).purge(config.store.auto_delete_days)
    except Exception:  # 消せなくても、画面は使えるようにする
        st.session_state.purged = -1


def init(config: Config) -> None:
    defaults: dict[str, Any] = {
        "mask_state": MaskState(),
        "restore_state": RestoreState(),
        "sessions": {},
        "set_host": config.ollama.host,
        "set_model": config.ollama.model,
        "set_prompt": config.detect.prompt_file,
        "set_chunk": config.detect.chunk_chars,
        "set_format": config.mask.token_format,
        "set_numbers": config.mask.numbers_mode,
        "set_header": config.mask.add_instruction_header,
        **{f"set_type_{t.value}": t in config.detect.types for t in EntityType},
    }
    for key, value in defaults.items():
        # 代入しなおすと、画面に出ていない間もウィジェットの値が消えない
        st.session_state[key] = st.session_state.get(key, value)


def current_config(base: Config) -> Config:
    """画面で変えた設定を反映する。正しくない値があれば、その項目だけ元のままにする。"""
    s = st.session_state
    changes: dict[str, dict[str, Any]] = {
        "ollama": {"host": s.set_host, "model": s.set_model},
        "detect": {
            "prompt_file": s.set_prompt,
            "types": [t for t in EntityType if s[f"set_type_{t.value}"]],
            "chunk_chars": s.set_chunk,
            "chunk_overlap": min(base.detect.chunk_overlap, s.set_chunk // 2),
        },
        "mask": {"numbers_mode": s.set_numbers, "add_instruction_header": s.set_header},
    }
    data = base.model_dump()
    for section, values in changes.items():
        data[section] |= values
    config = Config.model_validate(data)
    data["mask"]["token_format"] = s.set_format
    try:
        config = Config.model_validate(data)
    except ValidationError:
        s.format_error = "トークンの形には {type} と {num} の両方を入れてください（空白は不可）"
    else:
        s.format_error = ""
    return config
