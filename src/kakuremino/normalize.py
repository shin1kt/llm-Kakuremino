"""NFKC正規化と、元テキストとの位置の対応付け。"""

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass


def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def word_key(text: str) -> str:
    """同じ語とみなすかの判定に使うキー。語をさがすときと同じく、空白の違いは無視する。"""
    return "".join(nfkc(text).split())


@dataclass(frozen=True)
class NormalizedText:
    original: str
    text: str
    # 正規化後の各文字に対応する、元テキスト上の範囲
    starts: list[int]
    ends: list[int]

    def to_original(self, start: int, end: int) -> tuple[int, int]:
        return self.starts[start], self.ends[end - 1]


def _is_continuation(ch: str) -> bool:
    """直前の文字と合成される文字（濁点など）か。"""
    return unicodedata.combining(ch) != 0 or ch in "ﾞﾟ"


def normalize(original: str) -> NormalizedText:
    out: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    i = 0
    while i < len(original):
        j = i + 1
        while j < len(original) and _is_continuation(original[j]):
            j += 1
        piece = nfkc(original[i:j])
        out.append(piece)
        starts.extend([i] * len(piece))
        ends.extend([j] * len(piece))
        i = j
    return NormalizedText(original, "".join(out), starts, ends)


def _left_edge(ch: str) -> str:
    if ch.isascii() and ch.isalpha():
        return r"(?<![A-Za-z])"
    if ch.isdigit():
        return r"(?<!\d)(?<!\d[,.])"
    return ""


def _right_edge(ch: str) -> str:
    if ch.isascii() and ch.isalpha():
        return r"(?![A-Za-z])"
    if ch.isdigit():
        return r"(?!\d)(?![,.]\d)"
    return ""


def word_pattern(word: str) -> re.Pattern[str] | None:
    """正規化済みテキストから word を探すための正規表現。

    途中の空白や改行の有無は無視する。英単語や数値の一部には一致させない
    （"Ann" が "Annual" に、"250" が "1,250" に当たらないように）。
    """
    chars = word_key(word)
    if not any(c.isalnum() for c in chars):
        return None
    sep = "" if chars.isdigit() and not re.search(r"\s", word.strip()) else r"\s*"
    body = sep.join(map(re.escape, chars))
    return re.compile(_left_edge(chars[0]) + body + _right_edge(chars[-1]))


def find_word(norm: NormalizedText, word: str) -> Iterator[tuple[int, int]]:
    """word の全出現位置を、元テキスト上の範囲で返す。"""
    pattern = word_pattern(word)
    if pattern is None:
        return
    for m in pattern.finditer(norm.text):
        yield norm.to_original(*m.span())
