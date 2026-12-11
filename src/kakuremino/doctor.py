"""動作環境の確認（`kakuremino doctor`）。"""

import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

import httpx
import ollama

from kakuremino.config import Config, OllamaConfig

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


def list_models(cfg: OllamaConfig) -> list[str]:
    """Ollama に入っているモデル名の一覧を返す。"""
    # 環境変数のプロキシやリダイレクトで、localhost 以外へ通信が出ないようにする
    client = ollama.Client(
        host=cfg.host, timeout=CHECK_TIMEOUT_SEC, trust_env=False, follow_redirects=False
    )
    return [m.model for m in client.list().models if m.model]


def check_ollama(
    cfg: OllamaConfig, fetch_models: Callable[[OllamaConfig], list[str]] = list_models
) -> list[Check]:
    if not cfg.is_local and not cfg.allow_remote:
        return [
            Check(
                "Ollama",
                Status.NG,
                f"接続先 {cfg.host} は localhost ではないため、接続しません。"
                "意図した設定なら ollama.allow_remote = true にしてください",
            )
        ]

    try:
        models = fetch_models(cfg)
    except (ConnectionError, httpx.HTTPError, ollama.ResponseError, ValueError):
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


def run_checks(cfg: Config) -> list[Check]:
    return [*check_ollama(cfg.ollama), check_tesseract()]
