"""ローカルLLM（Ollama）による検出。

LLM には秘匿すべき語句を挙げさせるだけで、位置はこちらで探す。
"""

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import httpx
import ollama
from pydantic import BaseModel, ConfigDict, ValidationError

from kakuremino.config import Config
from kakuremino.models import EntityType, Source, Span
from kakuremino.normalize import find_word, normalize
from kakuremino.ollama_client import RemoteHostError, make_client

LLM_TYPES = (
    EntityType.PERSON,
    EntityType.ORG,
    EntityType.ADDRESS,
    EntityType.PROJECT,
    EntityType.ID,
    EntityType.AMOUNT,
    EntityType.DATE,
    EntityType.CUSTOM,
)
MAX_ATTEMPTS = 3
_HONORIFIC = re.compile(r"(?<=.)\s*(?:様|さま|さん|氏|殿|先生)$")

Progress = Callable[[int, int], None]
# (システムプロンプト, 本文, JSONスキーマ, 何回目か) → LLM の返答
Chat = Callable[[str, str, dict[str, Any], int], str]


class _Entity(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    text: str
    type: str


class _Response(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    entities: list[_Entity]


class LLMUnavailableError(Exception):
    """LLM がまったく使えない（接続できない、モデルが無いなど）。"""


@dataclass
class LLMResult:
    spans: list[Span] = field(default_factory=list)
    chunks: int = 0
    failed_chunks: int = 0
    unavailable: str | None = None


def load_prompt(prompt_file: str) -> str:
    if prompt_file:
        return Path(prompt_file).expanduser().read_text(encoding="utf-8")
    builtin = resources.files("kakuremino") / "prompts" / "extract_ja.txt"
    return builtin.read_text(encoding="utf-8")


def split_chunks(text: str, size: int, overlap: int) -> list[tuple[int, int]]:
    """段落や文の切れ目を優先して区切った、チャンクの範囲を返す。"""
    if not text.strip():
        return []
    chunks = []
    start = 0
    while True:
        end = min(start + size, len(text))
        if end < len(text):
            # 進みが遅くならないよう、後ろ半分にある切れ目だけを使う
            floor = start + max(overlap + 1, size // 2)
            for sep in ("\n\n", "\n", "。"):
                pos = text.rfind(sep, floor, end)
                if pos != -1:
                    end = pos + len(sep)
                    break
        chunks.append((start, end))
        if end >= len(text):
            return chunks
        start = end - overlap


def ollama_chat(config: Config) -> Chat:
    cfg = config.ollama
    client = make_client(cfg, timeout=cfg.timeout_sec)

    def chat(system: str, text: str, schema: dict[str, Any], attempt: int) -> str:
        try:
            response = client.chat(
                model=cfg.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": f"<文書>\n{text}\n</文書>"},
                ],
                format=schema,
                think=cfg.think,
                options={
                    # 温度0の再試行は同じ結果になるので、2回目からは少し揺らす
                    "temperature": 0 if attempt == 0 else 0.3,
                    "num_ctx": max(8192, config.detect.chunk_chars * 4),
                    # 同じ語を出し続けて終わらなくなるのを防ぐ
                    "num_predict": 4096,
                },
            )
        except httpx.TimeoutException:
            raise
        except ollama.ResponseError as e:
            # 5xx はこのチャンクだけの問題かもしれないので、再試行にまわす
            if e.status_code >= 500:
                raise
            raise LLMUnavailableError(f"モデル {cfg.model} を使えません") from None
        except (ConnectionError, httpx.HTTPError, httpx.InvalidURL):
            raise LLMUnavailableError(f"Ollama（{cfg.host}）に接続できません") from None
        return response.message.content or ""

    return chat


def _schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "entities": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "type": {"type": "string", "enum": [t.value for t in LLM_TYPES]},
                    },
                    "required": ["text", "type"],
                },
            }
        },
        "required": ["entities"],
    }


def _extract(chat: Chat, system: str, chunk: str, types: list[EntityType]) -> list[Span] | None:
    """1チャンク分の検出。うまくいかなければ None。位置はチャンク内のもの。"""
    # 対象外の種別も選べるようにしておく。選べないと、別の種別として返してくることがある
    schema = _schema()
    for attempt in range(MAX_ATTEMPTS):
        try:
            response = _Response.model_validate_json(chat(system, chunk, schema, attempt))
            break
        except (ValidationError, httpx.TimeoutException, ollama.ResponseError):
            continue
    else:
        return None

    allowed = {t.value: t for t in types}
    norm = normalize(chunk)
    spans = []
    for entity in response.entities:
        type_ = allowed.get(entity.type)
        if type_ is None:
            continue
        word = entity.text.strip()
        if type_ is EntityType.PERSON:
            word = _HONORIFIC.sub("", word)
        # 本文に無い語（ハルシネーション）は、ここで見つからずに落ちる
        spans += [
            Span(start=s, end=e, text=chunk[s:e], type=type_, source=Source.LLM)
            for s, e in find_word(norm, word)
        ]
    return spans


def detect_llm(
    text: str,
    config: Config,
    types: set[EntityType],
    progress: Progress | None = None,
    chat: Chat | None = None,
) -> LLMResult:
    result = LLMResult()
    targets = [t for t in LLM_TYPES if t in types]
    if not targets:
        return result
    ranges = split_chunks(text, config.detect.chunk_chars, config.detect.chunk_overlap)
    result.chunks = len(ranges)
    if not ranges:
        return result

    try:
        system = load_prompt(config.detect.prompt_file)
        run = chat or ollama_chat(config)
    except (OSError, UnicodeDecodeError):
        result.unavailable = "プロンプトファイルを読めません"
    except (RemoteHostError, ValueError) as e:
        result.unavailable = str(e)
    if result.unavailable:
        result.failed_chunks = len(ranges)
        return result

    with ThreadPoolExecutor(max_workers=config.ollama.concurrency) as pool:
        futures = {pool.submit(_extract, run, system, text[s:e], targets): s for s, e in ranges}
        # 進捗の通知は、呼び出し元と同じスレッドから行う（Streamlit の制約）
        for done, future in enumerate(as_completed(futures), start=1):
            offset = futures[future]
            try:
                spans = future.result()
            except LLMUnavailableError as e:
                result.unavailable = str(e)
                result.failed_chunks = len(ranges)
                pool.shutdown(cancel_futures=True)
                break
            if spans is None:
                result.failed_chunks += 1
            else:
                result.spans += [
                    sp.model_copy(update={"start": sp.start + offset, "end": sp.end + offset})
                    for sp in spans
                ]
            if progress:
                progress(done, len(ranges))
    return result
