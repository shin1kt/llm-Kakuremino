"""ファイル形式ごとの読み込み。"""

from pathlib import Path

from kakuremino.config import PdfConfig
from kakuremino.formats import text
from kakuremino.formats.base import ExtractedDoc, FormatError

TEXT_SUFFIXES = frozenset({".txt", ".md"})
PDF_SUFFIXES = frozenset({".pdf"})
OFFICE_SUFFIXES = frozenset({".docx", ".xlsx", ".pptx"})
SUFFIXES = TEXT_SUFFIXES | PDF_SUFFIXES | OFFICE_SUFFIXES


def is_office(name: str) -> bool:
    return Path(name).suffix.lower() in OFFICE_SUFFIXES


def read_document(name: str, data: bytes, pdf: PdfConfig | None = None) -> ExtractedDoc:
    """ファイル名の拡張子で形式を選んで読む。"""
    suffix = Path(name).suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return text.extract_bytes(data)
    if suffix in PDF_SUFFIXES:
        # PyMuPDF はライセンスに注意が要るので、使うときだけ読み込む（実装計画 §2.1）
        from kakuremino.formats.pdf import extract

        return extract.extract_bytes(data, pdf or PdfConfig())
    if suffix in OFFICE_SUFFIXES:
        from kakuremino.formats import office

        return office.extract_bytes(name, data)
    raise FormatError(f"読めるのは {', '.join(sorted(SUFFIXES))} だけです")
