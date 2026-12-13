"""書式の単位（run）に分かれた文字列の置き換え。

Word や PowerPoint の段落は、太字・色などの書式ごとに run に分かれていて、1つの語が
複数の run にまたがることが多い。段落の run の文字を連結して置き換える位置を求め、
かかった run を書きかえる（最初の run に置き換えた文字を入れ、残りの run からは削る）。
"""

import difflib
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from urllib.parse import quote

from lxml import etree

from kakuremino.models import MappingEntry
from kakuremino.normalize import normalize, word_pattern

XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
# 置き換えた文字をエスケープするときに、そのまま残す文字（URL の区切り）
_URL_SAFE = ":/?#[]@!$&'()*+,;=~-._"
_ESCAPES = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
X_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")

Edit = tuple[int, int, str]


@dataclass
class Segments:
    """1つの要素の文字を、書きかえる部分と書きかえない部分（Excel のヘッダーの書式コード
    など）に分けたもの。"""

    element: etree._Element
    parts: list[str]

    def set(self, index: int, value: str) -> None:
        self.parts[index] = value
        self.element.text = "".join(self.parts)


@dataclass
class Slot:
    """段落の中の文字の入れ物。fixed はタブや改行など、書きかえない文字。"""

    element: etree._Element
    attr: str | None = None
    fixed: str | None = None
    # 前後の空白を残すため、書きかえたときに xml:space="preserve" をつける（Word の w:t）
    preserve: bool = False
    # 要素の文字の一部だけを受けもつとき
    segments: Segments | None = None
    index: int = 0
    # URL のように %エスケープした値。もどした文字で語をさがし、書くときにエスケープしなおす
    url: bool = False
    # Excel の「_x000a_」のような制御文字のエスケープ
    x_escaped: bool = False

    @property
    def text(self) -> str:
        if self.fixed is not None:
            return self.fixed
        if self.segments is not None:
            return self.segments.parts[self.index]
        if self.attr is not None:
            value = self.element.get(self.attr) or ""
            if self.x_escaped:
                return X_ESCAPE.sub(lambda m: chr(int(m[1], 16)), value)
            return "".join(c for c, _ in url_units(value)) if self.url else value
        return self.element.text or ""

    @text.setter
    def text(self, value: str) -> None:
        assert self.fixed is None
        if self.segments is not None:
            self.segments.set(self.index, value)
        elif self.attr is not None:
            old = self.element.get(self.attr) or ""
            if self.x_escaped:
                value = re.sub(r"[\x00-\x1f]", lambda m: f"_x{ord(m[0]):04x}_", value)
            self.element.set(self.attr, _requote(old, value) if self.url else value)
        else:
            self.element.text = value
            if self.preserve:
                self.element.set(XML_SPACE, "preserve")


def url_units(raw: str) -> list[tuple[str, str]]:
    """%エスケープした文字列を、(もどした1文字, 元の書き方) に分ける。

    UTF-8 としてもどせないエスケープは、もどさずにそのまま1文字ずつ扱う。
    """
    units: list[tuple[str, str]] = []
    pos = 0
    for m in _ESCAPES.finditer(raw):
        units += [(c, c) for c in raw[pos : m.start()]]
        try:
            text = bytes.fromhex(m[0].replace("%", "")).decode("utf-8")
        except UnicodeDecodeError:
            units += [(c, c) for c in m[0]]
        else:
            k = m.start()
            for ch in text:
                n = len(ch.encode()) * 3
                units.append((ch, raw[k : k + n]))
                k += n
        pos = m.end()
    units += [(c, c) for c in raw[pos:]]
    return units


def _requote(raw: str, new: str) -> str:
    """変わった部分だけをエスケープする。変わっていない部分は元の書き方（%2F など）を残す。"""
    units = url_units(raw)
    old = "".join(c for c, _ in units)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            out += [r for _, r in units[i1:i2]]
        else:
            out.append(quote(new[j1:j2], safe=_URL_SAFE))
    return "".join(out)


def text_piece(element: etree._Element, attr: str | None = None) -> "Piece":
    """要素の文字（または属性の値）をまるごと1つの部分にする。"""
    return Piece([Slot(element, attr)])


def coded_piece(element: etree._Element, code: re.Pattern[str]) -> "Piece":
    """書式コードの入った文字。コードは書きかえず、残りの文字を書きかえの対象にする。"""
    raw = element.text or ""
    parts: list[str] = []
    fixed: list[bool] = []
    pos = 0
    for m in code.finditer(raw):
        parts += [raw[pos : m.start()], m[0]]
        fixed += [False, True]
        pos = m.end()
    parts.append(raw[pos:])
    fixed.append(False)
    holder = Segments(element, parts)
    return Piece(
        [
            Slot(element, fixed=parts[i]) if fixed[i] else Slot(element, segments=holder, index=i)
            for i in range(len(parts))
        ]
    )


def literal_piece(element: etree._Element) -> "Piece":
    """数式。「"」で囲んだ文字列の中だけを書きかえの対象にする（参照や数字は書きかえない）。"""
    raw = element.text or ""
    parts: list[str] = []
    editable: list[bool] = []
    pos = 0
    for m in LITERAL.finditer(raw):
        parts += [raw[pos : m.start() + 1], m[1], '"']
        editable += [False, True, False]
        pos = m.end()
    parts.append(raw[pos:])
    editable.append(False)
    holder = Segments(element, parts)
    return Piece(
        [
            Slot(element, segments=holder, index=i)
            if editable[i]
            else Slot(element, fixed=parts[i])
            for i in range(len(parts))
        ]
    )


LITERAL = re.compile(r'"((?:[^"]|"")*)"')


def piece_changed(piece: "Piece") -> bool:
    """apply で書きかえられたか。"""
    return piece.changed


@dataclass
class Piece:
    """ひとつながりの文字（段落・セル・属性の値など）。"""

    slots: list[Slot] = field(default_factory=list)
    changed: bool = False

    @property
    def text(self) -> str:
        return "".join(s.text for s in self.slots)

    def apply(self, edits: Iterable[Edit]) -> None:
        """重ならない置き換え（連結した文字の上の位置）を、run ごとに書きもどす。"""
        before = [s.text for s in self.slots]
        texts = list(before)
        starts: list[int] = []
        pos = 0
        for t in texts:
            starts.append(pos)
            pos += len(t)
        # 後ろから置き換えると、前の位置がずれない
        for start, end, new in sorted(edits, reverse=True):
            editable = [
                i
                for i, t in enumerate(texts)
                if starts[i] < end and start < starts[i] + len(t) and self.slots[i].fixed is None
            ]
            if not editable:
                continue
            first = editable[0]
            for i in reversed(editable):
                lo = max(start - starts[i], 0)
                hi = min(end - starts[i], len(texts[i]))
                texts[i] = texts[i][:lo] + (new if i == first else "") + texts[i][hi:]
        for slot, old, new_text in zip(self.slots, before, texts, strict=True):
            if old != new_text:
                slot.text = new_text
                self.changed = True


def choose(found: Iterable[Edit]) -> list[Edit]:
    """重なる置き換えは、先に始まるもの、同じなら長いものを選ぶ。"""
    chosen: list[Edit] = []
    for edit in sorted(found, key=lambda e: (e[0], -(e[1] - e[0]))):
        if not chosen or edit[0] >= chosen[-1][1]:
            chosen.append(edit)
    return chosen


class Masker:
    """対応表の元の語（表記ゆれを含む）を、トークンに置き換える。"""

    def __init__(self, mappings: Iterable[MappingEntry]) -> None:
        self._patterns: list[tuple[re.Pattern[str], str]] = []
        for m in mappings:
            for word in dict.fromkeys([m.original, *m.variants]):
                if pattern := word_pattern(word):
                    self._patterns.append((pattern, m.token))

    def edits(self, text: str) -> list[Edit]:
        if not text.strip():
            return []
        norm = normalize(text)
        found: list[Edit] = []
        for pattern, token in self._patterns:
            for m in pattern.finditer(norm.text):
                found.append((*norm.to_original(*m.span()), token))
        return choose(found)


def apply_all(pieces: Iterable[Piece], edits: Callable[[str], list[Edit]]) -> list[Piece]:
    """各部分に置き換えを当てる。書きかえた部分を返す。"""
    changed = []
    for piece in pieces:
        if found := edits(piece.text):
            piece.apply(found)
            changed.append(piece)
    return changed
