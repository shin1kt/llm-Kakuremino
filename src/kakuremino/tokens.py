"""トークンの書式。マスクと復元の両方で使う。"""

import re
from collections.abc import Iterator

from kakuremino.models import EntityType

_HY = r"[-_ 　＿－‐‑‒–—−ー]"
# 型名と番号の崩れ（全角化、区切りの揺れ、Markdownのエスケープ）を許すトークン
FUZZY_TOKEN = re.compile(
    r"\\?[\[［【]\s*"
    r"(?P<type>[A-Za-zＡ-Ｚａ-ｚ]+)"
    rf"\s*(?:\\?{_HY})\s*"
    r"(?P<num>[0-9０-９]{1,9})"
    r"\s*\\?[\]］】]"
)
_TYPE_NAMES = {t.value for t in EntityType}
_FULLWIDTH = str.maketrans({c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)})

TokenId = tuple[str, int]


def token_id(m: re.Match[str]) -> TokenId | None:
    """FUZZY_TOKEN の一致から (種別, 番号) を取り出す。種別が未知なら None。"""
    name = m["type"].translate(_FULLWIDTH).upper()
    return (name, int(m["num"].translate(_FULLWIDTH))) if name in _TYPE_NAMES else None


def find_tokens(text: str) -> Iterator[TokenId]:
    for m in FUZZY_TOKEN.finditer(text):
        if key := token_id(m):
            yield key
