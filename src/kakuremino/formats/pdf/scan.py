"""PDF の中の文字列を、場所によらずすべて調べるもれチェック。PyMuPDF を直接使う。

テキストの読み取り（get_text）では見えない場所（構造の情報の代替テキスト、ページの外の文字、
マーク付きの内容の ActualText など）にも、元の語が残ることがある。PDF のオブジェクトと、
ページの内容（コンテンツストリーム）の中の文字列を取り出して調べる。
フォントや画像のストリームは、文字列ではないので調べない。
"""

import contextlib
import re
from collections.abc import Iterator

import pymupdf

from kakuremino.models import MappingEntry
from kakuremino.normalize import find_word, normalize

# 数字だけの語は、偶然の一致を避けるため、5けた以上のものだけ調べる（Office と同じ）
_MIN_DIGITS = 5
_SEPARATOR = "\x00"
_WHITESPACE = re.compile(rb"\s")


def _literal(data: bytes, start: int) -> tuple[bytes, int]:
    """data[start] の「(」から始まる文字列。（中身, 閉じかっこの次の位置）。"""
    out = bytearray()
    depth, i = 1, start + 1
    while i < len(data):
        c = data[i]
        if c == 0x5C:  # バックスラッシュ
            i += 1
            if i >= len(data):
                break
            e = data[i]
            if 0x30 <= e <= 0x37:  # 8進数
                digits = data[i : i + 3]
                n = 0
                while n < len(digits) and 0x30 <= digits[n] <= 0x37:
                    n += 1
                out.append(int(digits[:n], 8) & 0xFF)
                i += n
                continue
            out += {0x6E: b"\n", 0x72: b"\r", 0x74: b"\t", 0x62: b"\b", 0x66: b"\f"}.get(
                e, bytes([e]) if e not in (0x0A, 0x0D) else b""
            )
        elif c == 0x28:
            depth += 1
            out.append(c)
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return bytes(out), i + 1
            out.append(c)
        else:
            out.append(c)
        i += 1
    return bytes(out), i


# コンテンツストリームのインライン画像（BI … ID <バイナリ> EI）
_INLINE_IMAGE = re.compile(rb"(?<![^\s\]>)])BI\s.*?\sID\s", re.S)
_INLINE_END = re.compile(rb"\sEI(?=[\s/\[(<]|$)")


def _skip_inline_images(data: bytes) -> bytes:
    """インライン画像のバイナリを除く。バイナリの中の「<」「(」を文字列とみなさないため。"""
    out = bytearray()
    i = 0
    while (start := _INLINE_IMAGE.search(data, i)) is not None:
        end = _INLINE_END.search(data, start.end())
        if end is None:
            out += data[i : start.start()]
            return bytes(out)
        out += data[i : start.start()] + b" "
        i = end.end()
    out += data[i:]
    return bytes(out)


def strings(data: bytes, content: bool = False) -> Iterator[tuple[int, int, bytes]]:
    """PDF の文字列（リテラル・16進数）。（始まり, 終わり, 中身）。

    content が True なら、コンテンツストリームとしてインライン画像を除いてから読む。"""
    if content:
        data = _skip_inline_images(data)
    i = 0
    while i < len(data):
        c = data[i]
        if c == 0x28:
            value, end = _literal(data, i)
            yield i, end, value
            i = end
        elif c == 0x3C and data[i + 1 : i + 2] != b"<":
            end = data.find(b">", i)
            if end < 0:
                return
            hexed = _WHITESPACE.sub(b"", data[i + 1 : end])
            if len(hexed) % 2:
                hexed += b"0"
            try:
                value = bytes.fromhex(hexed.decode("ascii"))
            except ValueError:
                value = None
            if value is not None:
                yield i, end + 1, value
            i = end + 1
        elif c == 0x3C:
            i += 2
        else:
            i += 1


def _decoded(raw: bytes) -> list[str]:
    """文字列の読み方の候補（UTF-16・UTF-8・1バイトずつ）。"""
    found = []
    if raw.startswith(b"\xfe\xff"):
        found.append(raw[2:].decode("utf-16-be", "ignore"))
    else:
        found.append(raw.decode("latin-1"))
        with contextlib.suppress(UnicodeDecodeError):
            found.append(raw.decode("utf-8"))
        # Unicode の番号をそのまま文字の番号にしたフォント（Identity-H）の文字列
        if len(raw) % 2 == 0:
            found.append(raw.decode("utf-16-be", "ignore"))
    return found


def _text_streams(doc: pymupdf.Document) -> set[int]:
    """文字列を調べるストリーム（ページの内容と、フォームの XObject）。"""
    xrefs = {x for page in doc.pages() for x in page.get_contents()}
    for xref in range(1, doc.xref_length()):
        if doc.xref_is_stream(xref) and doc.xref_get_key(xref, "Subtype")[1] == "/Form":
            xrefs.add(xref)
    return xrefs


# フォントの情報の値（/Registry (Adobe) /Ordering (Japan1) など）。利用者の書いた文字は入らない
_FONT_KEY = re.compile(rb"/(?:Registry|Ordering|FontFamily|CharSet|Panose)\s*$")


def all_strings(doc: pymupdf.Document) -> Iterator[bytes]:
    streams = _text_streams(doc)
    for xref in range(1, doc.xref_length()):
        try:
            obj = doc.xref_object(xref, compressed=True)
        except Exception:  # 壊れた・空のオブジェクト
            continue
        raw = obj.encode("latin-1", "replace")
        for start, _, value in strings(raw):
            if not _FONT_KEY.search(raw[max(0, start - 20) : start]):
                yield value
        if xref in streams:
            for _, _, value in strings(doc.xref_stream(xref) or b"", content=True):
                yield value


def find_raw_leaks(doc: pymupdf.Document, mappings: list[MappingEntry]) -> list[str]:
    """PDF の中の文字列に残っている元の語の、トークン。"""
    words = [
        (m.token, w)
        for m in mappings
        for w in dict.fromkeys([m.original, *m.variants])
        if any(c.isalpha() for c in w) or sum(c.isdigit() for c in w) >= _MIN_DIGITS
    ]
    if not words:
        return []
    texts = [t for raw in all_strings(doc) for t in _decoded(raw)]
    text = _SEPARATOR.join(texts)
    for token in sorted({m.token for m in mappings}, key=len, reverse=True):
        text = text.replace(token, _SEPARATOR)
    norm = normalize(text)
    return list(dict.fromkeys(t for t, w in words if any(find_word(norm, w))))


def strip_keys(data: bytes, keys: tuple[bytes, ...]) -> bytes:
    """コンテンツストリームのマーク付きの内容から、文字の入るキー（/ActualText など）を消す。"""
    out = bytearray()
    i = 0
    pattern = re.compile(rb"/(" + rb"|".join(keys) + rb")(?=[\s(<])\s*")
    while (m := pattern.search(data, i)) is not None:
        start = m.end()
        out += data[i : m.start()]
        found = next(strings(data[start:]), None)
        if found is None or found[0] != 0:
            out += data[m.start() : start]
            i = start
            continue
        i = start + found[1]
    out += data[i:]
    return bytes(out)
