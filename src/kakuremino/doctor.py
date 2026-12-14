"""動作環境の確認（`kakuremino doctor`）。"""

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from kakuremino.config import Config, OllamaConfig, StoreConfig
from kakuremino.ollama_client import OLLAMA_ERRORS, RemoteHostError, list_models

CHECK_TIMEOUT_SEC = 5
OCR_LANGS = ("jpn", "jpn_vert")


class Status(Enum):
    OK = "OK"
    WARN = "注意"
    NG = "NG"


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str


def check_ollama(
    cfg: OllamaConfig, fetch_models: Callable[[OllamaConfig], list[str]] = list_models
) -> list[Check]:
    try:
        models = fetch_models(cfg)
    except RemoteHostError as e:
        return [Check("Ollama", Status.NG, str(e))]
    except OLLAMA_ERRORS:
        return [
            Check(
                "Ollama", Status.NG, f"{cfg.host} に接続できません。起動しているか確認してください"
            )
        ]

    if cfg.is_local:
        result = [Check("Ollama", Status.OK, cfg.host)]
    else:
        result = [Check("Ollama", Status.WARN, f"{cfg.host}（localhost 以外に接続しています）")]

    # Ollama はタグを省略すると latest とみなす
    wanted = cfg.model if ":" in cfg.model else f"{cfg.model}:latest"
    if wanted in models:
        result.append(Check("モデル", Status.OK, cfg.model))
    else:
        result.append(
            Check("モデル", Status.NG, f"{cfg.model} がありません。ollama pull {cfg.model}")
        )
    return result


def check_tesseract() -> Check:
    """OCR 用。スキャンPDFでしか使わないので、無くても NG にはしない。"""
    exe = shutil.which("tesseract")
    if exe is None:
        return Check("Tesseract", Status.WARN, "見つかりません（スキャンPDFのOCRに必要）")
    try:
        out = subprocess.run(
            [exe, "--list-langs"],
            capture_output=True,
            text=True,
            check=True,
            timeout=CHECK_TIMEOUT_SEC,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return Check("Tesseract", Status.WARN, "実行に失敗しました")
    missing = [lang for lang in OCR_LANGS if lang not in out.splitlines()]
    if missing:
        return Check("Tesseract", Status.WARN, f"言語データがありません: {', '.join(missing)}")
    return Check("Tesseract", Status.OK, ", ".join(OCR_LANGS))


def check_store(cfg: StoreConfig) -> Check:
    """対応表の保存先に書きこめるか。まだないときは、作れる場所か（いちばん近い親で調べる）。"""
    path = cfg.session_dir
    days = f"{cfg.auto_delete_days}日で自動削除" if cfg.auto_delete_days else "自動削除なし"
    try:
        target = path
        while not target.exists() and target != target.parent:
            target = target.parent
        writable = target.is_dir() and os.access(target, os.W_OK | os.X_OK)
        exists = path.exists()
    except OSError:  # 中を見られないフォルダ（Python 3.11 では exists() が例外になる）
        writable = exists = False
    if not writable:
        return Check("対応表の保存先", Status.NG, f"{path} に書きこめません")
    note = "" if exists else "（はじめて保存するときに作ります）"
    return Check("対応表の保存先", Status.OK, f"{path}{note}・{days}")


def run_checks(cfg: Config) -> list[Check]:
    return [*check_ollama(cfg.ollama), check_tesseract(), check_store(cfg.store)]
