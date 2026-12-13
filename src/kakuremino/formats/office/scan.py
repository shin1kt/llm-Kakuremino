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
# 段落の ID（w:rsidR="00ABC123"）や GUID のような16進数の値。「ABC」のような語に当たるので調べない
_HEX_ID = re.compile(r"\{?[0-9A-Fa-f]+(?:-[0-9A-Fa-f]+)*\}?")
# 文字をつないで調べる要素（段落と、Excel の文字列）
_PARAGRAPHS = ("p", "si", "is")
_ATTR = re.compile(r'=\s*"([^"]*)"|=\s*\'([^\']*)\'')


def _has_letters(word: str) -> bool:
    """数字・記号だけの語でないか。数字だけの語は、図形の座標などの数値に当たるので調べない。"""
    return any(c.isalpha() for c in word)


def _hex_id(value: str) -> bool:
    return len(value) >= 8 and any(c.isdigit() for c in value) and bool(_HEX_ID.fullmatch(value))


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


def _values(xml: str) -> list[str]:
    # XML のコメントと CDATA の中も調べる
    values = [m[1] if m[1] is not None else m[2] for m in _HIDDEN.finditer(xml)]
    values += [m[1] for m in _TEXT.finditer(_HIDDEN.sub("><", xml))]
    for m in _ATTR.finditer(xml):
        value = m[1] if m[1] is not None else m[2]
        values.append(value)
        if "%" in value:
            values.append("".join(c for c, _ in url_units(value)))
    out = []
    for value in (html.unescape(v) for v in values if v.strip()):
        if _hex_id(value.strip()):
            continue
        out.append(value)
        if "_x" in value:
            out.append(_X_ESCAPE.sub(lambda m: chr(int(m[1], 16)), value))
    return out


def find_raw_leaks(pkg: Package, mappings: list[MappingEntry]) -> dict[str, list[str]]:
    """部品ごとに、残っている元の語のトークン。"""
    words = [
        (m.token, w)
        for m in mappings
        for w in dict.fromkeys([m.original, *m.variants])
        if _has_letters(w)
    ]
    found: dict[str, list[str]] = {}
    for name in pkg.names:
        if not name.lower().endswith(_TEXT_PARTS):
            continue
        data = pkg.read(name)
        xml = data.decode("utf-8", "replace")
        values = _values(xml) + (_paragraphs(data) if name.lower().endswith(".xml") else [])
        text = _SEPARATOR.join(values)
        for token in sorted(set(m.token for m in mappings), key=len, reverse=True):
            text = text.replace(token, "\x00")
        norm = normalize(text)
        tokens = [t for t, w in words if any(find_word(norm, w))]
        if tokens:
            found[name] = list(dict.fromkeys(tokens))
    return found
