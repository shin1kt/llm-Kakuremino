"""スパンの重なりの解消。"""

from kakuremino.models import Source, Span

_PRIORITY = {Source.MANUAL: 3, Source.DICTIONARY: 2, Source.REGEX: 1, Source.LLM: 0}


def _rank(s: Span) -> tuple[int, int]:
    return _PRIORITY[s.source], s.end - s.start


def merge(spans: list[Span], text: str) -> list[Span]:
    """重ならない、位置順のスパンにする。

    内包されるスパンは捨て、部分的に重なるものは和集合にする。
    """
    ordered = sorted(spans, key=lambda s: (s.start, -s.end, -_PRIORITY[s.source]))
    result: list[Span] = []
    for s in ordered:
        if not result or s.start >= result[-1].end:
            result.append(s)
            continue
        prev = result[-1]
        if s.end <= prev.end:
            continue
        winner = max(prev, s, key=_rank)
        result[-1] = winner.model_copy(
            update={"start": prev.start, "end": s.end, "text": text[prev.start : s.end]}
        )
    return result
