"""マスク後のテキストに、元の語が残っていないかの検査。"""

from collections.abc import Iterable

from kakuremino.models import MappingEntry
from kakuremino.normalize import find_word, normalize


def find_leaks(masked: str, mappings: list[MappingEntry]) -> list[MappingEntry]:
    """元の語（全角半角や空白の違いを含む）が残っている項目を返す。"""
    # トークンの中の文字（番号など）を、元の語と見間違えないようにする。
    # 前後の文字がつながらないよう、語に含まれない文字で置き換える
    body = masked
    for token in sorted({m.token for m in mappings}, key=len, reverse=True):
        body = body.replace(token, "\x00")
    norm = normalize(body)

    def words(m: MappingEntry) -> Iterable[str]:
        return (m.original, *m.variants)

    return [m for m in mappings if any(any(find_word(norm, w)) for w in words(m))]
