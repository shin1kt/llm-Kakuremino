"""PyMuPDF（本文・メタデータなど）と pdfplumber（表）による読み取り。"""

import io

import pdfplumber
import pymupdf

from kakuremino.formats.pdf.backend import (
    BBox,
    Block,
    Extra,
    Line,
    Page,
    PdfContent,
    PdfReadError,
    Table,
)

METADATA_LABELS = {
    "title": "タイトル",
    "author": "作成者",
    "subject": "件名",
    "keywords": "キーワード",
    "creator": "作成ソフト",
}


def _area(b: BBox) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _clip(b: BBox, page: BBox) -> BBox:
    return (max(b[0], page[0]), max(b[1], page[1]), min(b[2], page[2]), min(b[3], page[3]))


def _image_ratio(page: pymupdf.Page) -> float:
    rect = tuple(page.rect)
    total = _area(rect)
    if not total:
        return 0.0
    # 画像が重なっていると多めに数えるが、スキャンページの判定には十分
    areas = [_area(_clip(tuple(info["bbox"]), rect)) for info in page.get_image_info()]
    return min(1.0, sum(areas) / total)


def _blocks(page: pymupdf.Page) -> list[Block]:
    blocks: list[Block] = []
    for raw in page.get_text("dict", sort=False)["blocks"]:
        if raw.get("type") != 0:
            continue
        lines: list[Line] = []
        for raw_line in raw["lines"]:
            text = "".join(span["text"] for span in raw_line["spans"])
            if not text.strip():
                continue
            dx, dy = raw_line["dir"]
            lines.append(Line(text, tuple(raw_line["bbox"]), vertical=abs(dy) > abs(dx)))
        if lines:
            blocks.append(Block(lines))
    return blocks


def _tables(page: pdfplumber.page.Page) -> list[Table]:
    tables = []
    for t in page.find_tables():
        x0, top, x1, bottom = t.bbox
        tables.append(Table((float(x0), float(top), float(x1), float(bottom)), t.extract()))
    return tables


def _extras(doc: pymupdf.Document) -> list[Extra]:
    extras = [
        Extra(label, value.strip())
        for key, label in METADATA_LABELS.items()
        if (value := (doc.metadata or {}).get(key) or "").strip()
    ]
    for _level, title, page_no, *_ in doc.get_toc():
        if title.strip():
            extras.append(Extra(f"しおり（{page_no}ページ）", title.strip()))
    for page in doc.pages():
        no = page.number + 1
        for annot in page.annots():
            info = annot.info
            for key, label in (("title", "注釈の作成者"), ("subject", "注釈の件名")):
                if (value := info.get(key, "").strip()) and not value.startswith("fitz-"):
                    extras.append(Extra(f"{label}（{no}ページ）", value))
            if content := info.get("content", "").strip():
                extras.append(Extra(f"注釈（{no}ページ）", content))
        for widget in page.widgets():
            value = widget.field_value
            if isinstance(value, str) and value.strip() and value != "Off":
                extras.append(Extra(f"フォームの値（{no}ページ）", value.strip()))
    return extras


class PyMuPdfBackend:
    def read(self, data: bytes) -> PdfContent:
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except (pymupdf.FileDataError, RuntimeError, ValueError) as e:
            raise PdfReadError(
                "PDFとして読めません。ファイルが壊れていないか確かめてください"
            ) from e
        with doc:
            if doc.needs_pass:
                raise PdfReadError(
                    "パスワードのかかったPDFは読めません。解除してから読みこんでください"
                )
            try:
                with pdfplumber.open(io.BytesIO(data)) as plumber:
                    tables = [_tables(p) for p in plumber.pages]
            except Exception:  # 表が取れなくても、本文は表の中の文字も含めて読める
                tables = [[] for _ in range(doc.page_count)]
            pages = [
                Page(
                    width=page.rect.width,
                    height=page.rect.height,
                    blocks=_blocks(page),
                    tables=tables[page.number] if page.number < len(tables) else [],
                    image_ratio=_image_ratio(page),
                )
                for page in doc.pages()
            ]
            return PdfContent(pages, _extras(doc), attachments=doc.embfile_count())
