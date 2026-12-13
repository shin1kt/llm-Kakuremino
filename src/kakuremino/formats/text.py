"""テキスト（.txt / .md）。"""

from pathlib import Path

from kakuremino.files import DecodeError, decode_text
from kakuremino.formats.base import ExtractedDoc, FormatError


def extract_bytes(data: bytes) -> ExtractedDoc:
    try:
        return ExtractedDoc(decode_text(data))
    except DecodeError as e:
        raise FormatError(str(e)) from e


class TextHandler:
    def extract_text(self, path: Path) -> ExtractedDoc:
        return extract_bytes(path.read_bytes())
