"""テキストへのマスクの適用。"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from functools import partial

from kakuremino.config import MaskConfig
from kakuremino.detect.merge import merge
from kakuremino.mask.numbers import magnitude, pick_factor, scale
from kakuremino.mask.tokenizer import Tokenizer
from kakuremino.models import EntityType, MappingEntry, Source, Span
from kakuremino.normalize import nfkc

NUMERIC = {EntityType.AMOUNT, EntityType.NUMBER}
INSTRUCTION = (
    "※本文中の `[PERSON_001]` のような角括弧のトークンは秘匿情報の置き換えです。"
    "トークンは一字一句変えず、そのまま出力に残してください。"
    "翻訳・言い換え・敬称の付加もしないでください。\n\n"
)
FACTOR_ATTEMPTS = 50


@dataclass(frozen=True)
class MaskResult:
    text: str
    mappings: list[MappingEntry]
    scale_factor: Decimal | None = None


def instruction(config: MaskConfig) -> str:
    """クラウドAI向けの注意書き。トークンの見本は、設定した書式に合わせる。"""
    sample = config.token_format.format(type=EntityType.PERSON.value, num=1)
    text = INSTRUCTION.replace("[PERSON_001]", sample)
    return text if sample.startswith("[") else text.replace("角括弧のトークン", "トークン")


def maskable(spans: list[Span], config: MaskConfig) -> list[Span]:
    """数字を「そのまま」にする設定なら、検出した数字を対象から外す。

    数字と重なった語まで外さないよう、重なりを解消する前（review や merge の前）に使う。
    手動で追加されたものは、数字でも必ず残す。
    """
    if config.numbers_mode != "keep":
        return spans
    return [s for s in spans if s.type not in NUMERIC or s.source is Source.MANUAL]


def mask_text(text: str, spans: list[Span], config: MaskConfig) -> MaskResult:
    if config.numbers_mode == "scale":
        # 掛けた後の値が、本文にある別の値とたまたま同じになると復元で取り違える
        for _ in range(FACTOR_ATTEMPTS):
            factor = pick_factor()
            replaced, result = _mask(text, spans, config, partial(scale, factor=factor))
            if not any(value in nfkc(text) for value in replaced) and len(set(replaced)) == len(
                replaced
            ):
                return MaskResult(result.text, result.mappings, factor)
        # うまい係数が見つからないときは、確実に戻せるトークンにする
    if config.numbers_mode == "magnitude":
        return _mask(text, spans, config, magnitude)[1]
    return _mask(text, spans, config, None)[1]


def _mask(
    text: str,
    spans: list[Span],
    config: MaskConfig,
    convert: Callable[[str], str | None] | None,
) -> tuple[list[str], MaskResult]:
    active = merge(maskable([s for s in spans if s.enabled], config), text)

    tokenizer = Tokenizer(config.token_format, text)
    entries: dict[str, MappingEntry] = {}
    converted: list[str] = []
    for s in active:
        key = nfkc(s.text)
        entry = entries.get(key)
        if entry is None:
            value = convert(s.text) if convert and s.type in NUMERIC else None
            if value is not None:
                converted.append(value)
            entries[key] = MappingEntry(
                token=value if value is not None else tokenizer.next(s.type),
                original=s.text,
                type=s.type,
                restorable=value is None or config.numbers_mode != "magnitude",
            )
        elif s.text != entry.original and s.text not in entry.variants:
            entry.variants.append(s.text)

    out = text
    for s in reversed(active):
        out = out[: s.start] + entries[nfkc(s.text)].token + out[s.end :]
    return converted, MaskResult(out, list(entries.values()))
