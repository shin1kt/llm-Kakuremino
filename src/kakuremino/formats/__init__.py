"""ファイル形式ごとの読み込み。"""

from pathlib import Path
from typing import TYPE_CHECKING

from kakuremino.config import PdfConfig
from kakuremino.formats import text
from kakuremino.formats.base import ExtractedDoc, FormatError, MaskedFile
from kakuremino.models import MappingEntry

if TYPE_CHECKING:
    from kakuremino.formats.pdf.ocr import OcrChoice

TEXT_SUFFIXES = frozenset({".txt", ".md"})
PDF_SUFFIXES = frozenset({".pdf"})
OFFICE_SUFFIXES = frozenset({".docx", ".xlsx", ".pptx"})
SUFFIXES = TEXT_SUFFIXES | PDF_SUFFIXES | OFFICE_SUFFIXES


# マスク済みファイル（入力と同じ形式）を作れる形式
FILE_SUFFIXES = PDF_SUFFIXES | OFFICE_SUFFIXES


def is_office(name: str) -> bool:
    return Path(name).suffix.lower() in OFFICE_SUFFIXES


def can_mask_file(name: str) -> bool:
    return Path(name).suffix.lower() in FILE_SUFFIXES


def mask_file(
    name: str,
    data: bytes,
    mappings: list[MappingEntry],
    pdf: PdfConfig | None = None,
    ocr: "OcrChoice | None" = None,
    source_text: str | None = None,
) -> MaskedFile:
    """入力と同じ形式のマスク済みファイルを作る。作れなければ FormatError（LeakError）。

    source_text は検出に使った文字。PDF では、いまの読み取り結果と同じか確かめる。"""
    suffix = Path(name).suffix.lower()
    if suffix in PDF_SUFFIXES:
        from kakuremino.formats.pdf import redact

        return redact.mask_bytes(data, mappings, pdf or PdfConfig(), ocr, source_text)
    if suffix in OFFICE_SUFFIXES:
        from kakuremino.formats import office

        return office.mask_bytes(name, data, mappings)
    raise FormatError(f"マスク済みファイルを作れるのは {', '.join(sorted(FILE_SUFFIXES))} だけです")


def read_document(
    name: str, data: bytes, pdf: PdfConfig | None = None, ocr: "OcrChoice | None" = None
) -> ExtractedDoc:
    """ファイル名の拡張子で形式を選んで読む。

    ocr を省くと、PDF のスキャンしたページは OCR しない。"""
    suffix = Path(name).suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return text.extract_bytes(data)
    if suffix in PDF_SUFFIXES:
        # PyMuPDF はライセンスに注意が要るので、使うときだけ読み込む（実装計画 §2.1）
        from kakuremino.formats.pdf import extract

        return extract.extract_bytes(data, pdf or PdfConfig(), ocr=ocr)
    if suffix in OFFICE_SUFFIXES:
        from kakuremino.formats import office

        return office.extract_bytes(name, data)
    raise FormatError(f"読めるのは {', '.join(sorted(SUFFIXES))} だけです")
