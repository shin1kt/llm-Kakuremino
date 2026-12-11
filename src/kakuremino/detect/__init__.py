"""検出。辞書・正規表現・ローカルLLMの3層を統合する。"""

import time
from dataclasses import dataclass, field

from kakuremino import log
from kakuremino.config import Config
from kakuremino.detect.dictionary import Dictionary, detect_dictionary
from kakuremino.detect.llm import Chat, Progress, detect_llm
from kakuremino.detect.regex_rules import detect_regex
from kakuremino.models import EntityType, Source, Span
from kakuremino.normalize import find_word, nfkc, normalize, word_key


@dataclass
class Detection:
    # 重なりを解消する前のスパン（レビューで一部を OFF にしたときに備え、すべて残す）
    spans: list[Span]
    warnings: list[str] = field(default_factory=list)


def find_everywhere(text: str, words: dict[str, tuple[EntityType, Source]]) -> list[Span]:
    """それぞれの語の、文書全体での全出現をスパンにする。"""
    norm = normalize(text)
    return [
        Span(start=s, end=e, text=text[s:e], type=type_, source=source)
        for word, (type_, source) in words.items()
        for s, e in find_word(norm, word)
    ]


def detect_all(
    text: str,
    config: Config,
    dictionary: Dictionary | None = None,
    excludes: list[str] | None = None,
    *,
    use_llm: bool = True,
    progress: Progress | None = None,
    chat: Chat | None = None,
) -> Detection:
    started = time.monotonic()
    types = set(config.detect.types)
    norm = normalize(text)
    warnings: list[str] = []

    spans = detect_dictionary(norm, dictionary or [])
    spans += detect_regex(norm, types)
    if use_llm:
        llm = detect_llm(text, config, types, progress, chat)
        spans += llm.spans
        if llm.unavailable:
            warnings.append(
                f"LLMでさがせませんでした：{llm.unavailable}。"
                "辞書と正規表現だけの結果なので、人名や会社名などが見落とされています。"
            )
        elif llm.failed_chunks:
            warnings.append(
                f"{llm.chunks}区画のうち{llm.failed_chunks}区画で、LLMの検出に失敗しました。"
                "その範囲は見落としが多いおそれがあります。"
            )

    # 1か所でしか見つからなくても、同じ語はすべて対象にする
    seen = {(s.start, s.end, s.source) for s in spans}
    words: dict[str, tuple[EntityType, Source]] = {}
    for s in spans:
        words.setdefault(nfkc(s.text), (s.type, s.source))
    spans += [s for s in find_everywhere(text, words) if (s.start, s.end, s.source) not in seen]

    excluded = {word_key(w) for w in excludes or []}
    spans = [s for s in spans if word_key(s.text) not in excluded]

    log.event("detect", chars=len(text), spans=len(spans), sec=round(time.monotonic() - started, 2))
    return Detection(spans, warnings)
