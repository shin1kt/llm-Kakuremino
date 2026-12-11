"""Ollama への接続。このアプリで通信を行うのはここだけ。"""

import httpx
import ollama

from kakuremino.config import OllamaConfig

# 接続できない・モデルが無いなど、Ollama 側の問題で起きる例外
OLLAMA_ERRORS = (
    ConnectionError,
    httpx.HTTPError,
    httpx.InvalidURL,
    ollama.ResponseError,
    ValueError,
)


class RemoteHostError(Exception):
    """localhost 以外が接続先になっていて、許可されていない。"""


def make_client(cfg: OllamaConfig, timeout: float) -> ollama.Client:
    if not cfg.is_local and not cfg.allow_remote:
        raise RemoteHostError(
            f"接続先 {cfg.host} は localhost ではないため、接続しません。"
            "意図した設定なら ollama.allow_remote = true にしてください"
        )
    # 環境変数のプロキシやリダイレクトで、ほかのホストへ通信が出ないようにする
    return ollama.Client(host=cfg.host, timeout=timeout, trust_env=False, follow_redirects=False)


def list_models(cfg: OllamaConfig) -> list[str]:
    """Ollama に入っているモデル名の一覧を返す。"""
    return [m.model for m in make_client(cfg, timeout=5).list().models if m.model]
