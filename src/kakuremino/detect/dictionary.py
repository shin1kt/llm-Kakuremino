"""ユーザー辞書（CSV）の読み書きと検出。"""

import csv
import io
from pathlib import Path

from kakuremino.files import decode_text, write_private
from kakuremino.models import TYPE_LABELS, EntityType, Source, Span
from kakuremino.normalize import NormalizedText, find_word

Dictionary = list[tuple[str, EntityType]]

_TYPES = {t.value: t for t in EntityType} | {label: t for t, label in TYPE_LABELS.items()}
_HEADERS = {"語句", "言葉"}


def _rows(data: bytes) -> list[list[str]]:
    reader = csv.reader(io.StringIO(decode_text(data), newline=""))
    rows = [[cell.strip() for cell in row] for row in reader]
    rows = [row for row in rows if row and row[0]]
    if rows and rows[0][0] in _HEADERS:
        rows = rows[1:]
    return rows


def parse_dictionary(data: bytes) -> Dictionary:
    result: dict[str, EntityType] = {}
    for row in _rows(data):
        name = row[1] if len(row) > 1 else ""
        result[row[0]] = _TYPES.get(name.upper(), _TYPES.get(name, EntityType.CUSTOM))
    return list(result.items())


def parse_excludes(data: bytes) -> list[str]:
    return list(dict.fromkeys(row[0] for row in _rows(data)))


def load_dictionary(path: Path) -> Dictionary:
    return parse_dictionary(path.read_bytes()) if path.exists() else []


def load_excludes(path: Path) -> list[str]:
    return parse_excludes(path.read_bytes()) if path.exists() else []


def _save(path: Path, rows: list[list[str]]) -> None:
    buf = io.StringIO(newline="")
    csv.writer(buf).writerows(rows)
    # Excel で開いても文字化けしないよう BOM を付ける
    write_private(path, buf.getvalue().encode("utf-8-sig"))


def save_dictionary(path: Path, words: Dictionary) -> None:
    _save(path, [["語句", "種別"], *([w, t.value] for w, t in words)])


def save_excludes(path: Path, words: list[str]) -> None:
    _save(path, [["語句"], *([w] for w in words)])


def detect_dictionary(norm: NormalizedText, words: Dictionary) -> list[Span]:
    # 重なったときに長い語句を優先するのは merge が行う
    return [
        Span(start=s, end=e, text=norm.original[s:e], type=type_, source=Source.DICTIONARY)
        for word, type_ in words
        for s, e in find_word(norm, word)
    ]
