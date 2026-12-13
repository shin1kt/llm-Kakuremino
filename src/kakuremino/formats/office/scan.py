"""マスクしたファイルの、すべての部品の文字を調べるもれチェック。

抽出した文字に対するもれチェック（§9.3）は、読み取る場所しか調べられない。Office ファイルには、
読み取っていない場所（ピボットテーブルのキャッシュなど）にも元の文字の写しが残ることがあるので、
XML の文字と属性の値を、場所によらずすべて調べる。
"""

import html
import re

from lxml import etree

from kakuremino.formats.base import FormatError
from kakuremino.formats.office.package import Package, parse_xml
from kakuremino.formats.office.pieces import url_units
from kakuremino.models import MappingEntry
from kakuremino.normalize import find_word, normalize

# 文字として調べる部品（XML のほか、はめこんだ HTML など）
_TEXT_PARTS = (".xml", ".rels", ".vml", ".htm", ".html", ".mht", ".txt")
_TEXT = re.compile(r">([^<]+)<")
_HIDDEN = re.compile(r"<!--(.*?)-->|<!\[CDATA\[(.*?)\]\]>", re.S)
# Excel の制御文字のエスケープ（改行は「_x000a_」）
_X_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")
# 値どうしをつなぐ文字。語の途中の空白とみなされないので、別々の値にまたがって語ができない
_SEPARATOR = "\x00"
# 段落の ID や GUID の入る属性。16進数の値が「ABC」のような語に当たるので調べない
_ID_ATTRS = ("paraId", "textId", "durableId", "itemID", "guid", "uid", "id", "uniqueId")
# 16進数の ID を値に入れる要素（<w:rsid w:val="00ABC123"/> など）
_HEX_VALUE = re.compile(r"[0-9A-Fa-f]{8}")
# フォント名の属性（スタイルの部品にある「Calibri」などに当たらないように）
_FONT_ATTRS = ("ascii", "hAnsi", "eastAsia", "cs", "typeface", "panose")
# 位置や番号を表す要素の数値と、共有文字列の番号。数字だけの語に当たるので除く
_NUMERIC_ELEMENTS = re.compile(
    r"<((?:\w+:)?(?:colOff|rowOff|posOffset|col|row|idx|ptCount|order))(?:\s[^>]*)?>"
    r"\s*-?\d+\s*</\1>"
    r"|(<c\b[^>]*\bt=\"s\"[^>]*>)\s*<v>\d+</v>"
)
_GUID = re.compile(r"\{?[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}?")
# 名前空間や部品の種類を表す属性。「Microsoft」のような語に当たるので調べない
_SCHEMA_ATTRS = ("Ignorable", "PartName", "ContentType", "Type", "Requires", "uri", "ProgID")
_SCHEMA_VALUE = re.compile(r"https?://(schemas\.|purl\.org/|www\.w3\.org/)|urn:schemas-")
# Office が自動で書く部品（テーマ・フォント・スタイル・アプリの情報）。利用者の書いた文字は入らない
_SKIP_PARTS = re.compile(
    r"^docProps/app\.xml$|^\[Content_Types\]\.xml$"
    r"|(^|/)(theme/theme\d*|fontTable|webSettings|calcChain)\.xml$"
)
# 数字だけの語を調べる属性（文字の入る属性）。座標や大きさの数値に当たらないように限る
_TEXT_ATTRS = ("Target", "descr", "title", "tooltip", "display", "alt", "string", "v", "n")
# 数字だけの語は、偶然の一致を避けるため、5けた以上のもの（電話番号・金額・ID など）だけ調べる
_MIN_DIGITS = 5
# 文字をつないで調べる要素（段落と、Excel の文字列）
_PARAGRAPHS = ("p", "si", "is")
_ATTR = re.compile(r'([\w:.-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')


def _has_letters(word: str) -> bool:
    return any(c.isalpha() for c in word)


def _skip_attr(name: str, value: str) -> bool:
    local = name.rsplit(":", 1)[-1]
    return (
        name.startswith("xmlns")
        or local in _SCHEMA_ATTRS
        or local in _ID_ATTRS
        or local in _FONT_ATTRS
        or local.startswith("rsid")
        or (local == "val" and bool(_HEX_VALUE.fullmatch(value.strip())))
        or bool(_GUID.fullmatch(value.strip()))
        or bool(_SCHEMA_VALUE.match(value.strip()))
    )


def _local(el: etree._Element) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _paragraphs(data: bytes) -> list[str]:
    """段落ごとの文字（w:t・a:t をつないだもの）。語が複数の run に分かれていても見つけるため。"""
    try:
        root = parse_xml(data)
    except FormatError:
        return []
    out = []
    for p in root.iter():
        if _local(p) not in _PARAGRAPHS:
            continue
        texts = []
        for t in p.iter():
            if _local(t) != "t":
                continue
            owner = t.getparent()
            while owner is not None and _local(owner) not in _PARAGRAPHS:
                owner = owner.getparent()
            if owner is p:
                texts.append(t.text or "")
        if len(texts) > 1:
            out.append("".join(texts))
    return out


def _expand(values: list[str]) -> list[str]:
    out = []
    for value in (html.unescape(v) for v in values if v.strip()):
        out.append(value)
        if "_x" in value:
            out.append(_X_ESCAPE.sub(lambda m: chr(int(m[1], 16)), value))
    return out


def _values(xml: str) -> tuple[list[str], list[str]]:
    """（文字の値, 数字を調べない属性の値）。文字の値は、XML の文字・コメント・CDATA と、
    文字の入る属性の値。"""
    texts = [m[1] if m[1] is not None else m[2] for m in _HIDDEN.finditer(xml)]
    xml = _NUMERIC_ELEMENTS.sub(lambda m: m[2] or "><", xml)
    texts += [m[1] for m in _TEXT.finditer(_HIDDEN.sub("><", xml))]
    others: list[str] = []
    for m in _ATTR.finditer(_HIDDEN.sub("><", xml)):
        name, value = m[1], m[2] if m[2] is not None else m[3]
        if _skip_attr(name, value):
            continue
        values = [value]
        if "%" in value:
            values.append("".join(c for c, _ in url_units(value)))
        (texts if name.rsplit(":", 1)[-1] in _TEXT_ATTRS else others).extend(values)
    return _expand(texts), _expand(others)


def _found(text: str, words: list[tuple[str, str]], tokens: list[str]) -> list[str]:
    for token in tokens:
        text = text.replace(token, "\x00")
    norm = normalize(text)
    return [t for t, w in words if any(find_word(norm, w))]


def find_raw_leaks(pkg: Package, mappings: list[MappingEntry]) -> dict[str, list[str]]:
    """部品ごとに、残っている元の語のトークン。"""
    every = [(m.token, w) for m in mappings for w in dict.fromkeys([m.original, *m.variants])]
    words = [(t, w) for t, w in every if _has_letters(w)]
    digits = [
        (t, w)
        for t, w in every
        if not _has_letters(w) and sum(c.isdigit() for c in w) >= _MIN_DIGITS
    ]
    tokens = sorted(set(m.token for m in mappings), key=len, reverse=True)
    found: dict[str, list[str]] = {}
    for name in pkg.names:
        if not name.lower().endswith(_TEXT_PARTS) or _SKIP_PARTS.search(name):
            continue
        data = pkg.read(name)
        texts, others = _values(data.decode("utf-8", "replace"))
        if name.lower().endswith(".xml"):
            texts += _paragraphs(data)
        hits = _found(_SEPARATOR.join(texts), words + digits, tokens)
        hits += _found(_SEPARATOR.join(others), words, tokens)
        if hits:
            found[name] = list(dict.fromkeys(hits))
    return found
