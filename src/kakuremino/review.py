"""検出結果のレビュー（語ごとの ON/OFF）。画面と CLI の両方で使う。"""

from dataclasses import dataclass

from kakuremino.detect.merge import merge
from kakuremino.models import EntityType, Source, Span
from kakuremino.normalize import word_key


@dataclass
class Candidate:
    key: str  # 同じ語かどうかの判定に使う（normalize.word_key）
    text: str
    type: EntityType
    source: Source
    count: int
    enabled: bool


@dataclass(frozen=True)
class Review:
    # 重なりのない、位置順のスパン。OFF にした語は enabled=False で入る
    spans: list[Span]
    # 見つけた語の一覧。ほかの語と重なっていて本文に出せない OFF の語も含む
    candidates: list[Candidate]

    @property
    def enabled_count(self) -> int:
        return sum(c.enabled for c in self.candidates)


def review(text: str, spans: list[Span], disabled: set[str]) -> Review:
    """語ごとの ON/OFF を検出結果に反映する。

    長い語を OFF にしたときは、その中に隠れていた短い語が現れる。
    """
    on = merge([s for s in spans if word_key(s.text) not in disabled], text)
    # 重なりをまとめてできた語が OFF になっていることもある
    on = [s for s in on if word_key(s.text) not in disabled]
    off = [
        s.model_copy(update={"enabled": False})
        for s in merge(spans, text) + spans
        if word_key(s.text) in disabled
    ]

    shown = list(on)
    for s in off:
        if all(s.end <= r.start or r.end <= s.start for r in shown):
            shown.append(s)
    shown.sort(key=lambda s: s.start)

    found: dict[str, Candidate] = {}
    positions: set[tuple[str, int]] = set()
    for s in sorted([*on, *off], key=lambda s: s.start):
        key = word_key(s.text)
        if (key, s.start) in positions:
            continue
        positions.add((key, s.start))
        if key in found:
            found[key].count += 1
        else:
            found[key] = Candidate(key, s.text, s.type, s.source, 1, s.enabled)
    return Review(shown, list(found.values()))
