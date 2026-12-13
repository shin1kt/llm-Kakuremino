"""マスクしたファイルの、すべての部品の文字を調べるもれチェック。

抽出した文字に対するもれチェック（§9.3）は、読み取る場所しか調べられない。Office ファイルには、
読み取っていない場所（ピボットテーブルのキャッシュなど）にも元の文字の写しが残ることがあるので、
XML の文字と属性の値を、場所によらずすべて調べる。
"""

import html
import re

from kakuremino.formats.office.package import Package
from kakuremino.formats.office.pieces import url_units
from kakuremino.models import MappingEntry
from kakuremino.normalize import find_word, normalize

# 文字として調べる部品（XML のほか、はめこんだ HTML など）
_TEXT_PARTS = (".xml", ".rels", ".vml", ".htm", ".html", ".mht", ".txt")
_TEXT = re.compile(r">([^<]+)<")
_ATTR = re.compile(r'=\s*"([^"]*)"|=\s*\'([^\']*)\'')


def _has_letters(word: str) -> bool:
    """数字・記号だけの語でないか。数字だけの語は、図形の座標などの数値に当たるので調べない。"""
    return any(c.isalpha() for c in word)


def _values(xml: str) -> list[str]:
    values = [m[1] for m in _TEXT.finditer(xml)]
    for m in _ATTR.finditer(xml):
        value = m[1] if m[1] is not None else m[2]
        values.append(value)
        if "%" in value:
            values.append("".join(c for c, _ in url_units(value)))
    return [html.unescape(v) for v in values if v.strip()]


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
        xml = pkg.read(name).decode("utf-8", "replace")
        for token in sorted(set(m.token for m in mappings), key=len, reverse=True):
            xml = xml.replace(token, "\x00")
        norm = normalize("\n".join(_values(xml)))
        tokens = [t for t, w in words if any(find_word(norm, w))]
        if tokens:
            found[name] = list(dict.fromkeys(tokens))
    return found
