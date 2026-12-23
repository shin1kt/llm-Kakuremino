"""マスク済みPDFの作成（実装計画 §8.3）。PyMuPDF を直接使う。

1. ページの文字を1文字ずつの位置といっしょに読み、対応表の元の語（表記ゆれもふくむ）をさがす。
   語さがしはテキストのマスクと同じ（normalize・find_word）なので、行の切れ目をまたぐ語も見つかる。
2. 見つけた文字の範囲に墨消しの注釈を作り、apply_redactions で下の文字を実際に消す
   （重なった画像のピクセルも白くする）。
3. 白くした場所に、トークンを黒字で書く。長いトークンは字を小さくして収める。
4. スキャンしたページは、OCR の文字の位置を使って画像を白く塗り、画像だけのページに作りなおす
   （元の画像は残さない）。スキャンした画像に文字の層を重ねたページも、同じように作りなおす。
5. 本文以外の情報を消し（sanitize）、消したオブジェクトが残らないように保存する。
6. 保存したPDFを読みなおして、元の語が残っていないか確かめる。残っていれば LeakError。
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import pymupdf

from kakuremino import log
from kakuremino.config import PdfConfig
from kakuremino.formats.base import FormatError, LeakError, MaskedFile
from kakuremino.formats.pdf import extract
from kakuremino.formats.pdf.backend import BROKEN
from kakuremino.formats.pdf.ocr import OCR_DPI, OcrChoice, OcrLine
from kakuremino.formats.pdf.pymupdf_backend import LOCK
from kakuremino.formats.pdf.sanitize import expose_layers, sanitize
from kakuremino.formats.pdf.scan import find_raw_leaks
from kakuremino.models import MappingEntry
from kakuremino.normalize import find_word, normalize
from kakuremino.verify.leak_check import find_leaks

BBox = tuple[float, float, float, float]
# 墨消しの範囲を、文字の箱の上下からこの割合だけ縮める。行どうしの箱が重なっていても、
# となりの行の文字まで消さないようにする
SHRINK = 0.1
# OCR の文字の箱を、このピクセルだけ広げて塗る（字の端が残らないように）
OCR_PAD = 6
JPEG_QUALITY = 80
SCANNED_NOTICE = (
    "{pages}ページはスキャンした画像のため、OCRで見つけた語だけを白く塗りました。"
    "OCRが読みまちがえた語や読み落とした語は、画像に残っています。かならず目で確かめてください。"
)
IMAGE_NOTICE = "{pages}ページには画像があります。画像の中の文字は確かめていません。"
LARGE_IMAGE_NOTICE = (
    "{pages}ページは、画像がページの大半をおおっています。文字は置き換えましたが、画像に写っている"
    "文字は消していません。スキャンした画像に文字の層を重ねたPDFなら、元の語が画像に残って"
    "いることがあります。マスク済みPDFを開いて、必ず確かめてください。"
)
SEARCHABLE_NOTICE = (
    "{pages}ページは、スキャンした画像に文字の層を重ねたPDFのようです。文字の層とOCRで見つけた"
    "語の場所を白く塗り、画像だけのページに作りなおしました。OCRが読みまちがえた語や、"
    "文字の層の位置がずれている語は、画像に残っていることがあります。かならず目で確かめてください。"
)
UNREADABLE_NOTICE = (
    "{pages}ページは文字をほとんど読み取れませんでした。文字が図形になっていると、元の語が"
    "見た目に残ります。かならず目で確かめてください。"
)
SMALL_NOTICE = (
    "トークン{n}件は、元の語の場所に収まらないため、小さな字で書いたか、はみ出しています。"
)
NO_OCR = "スキャンしたページがあり、OCRを使えないため、マスク済みPDFは作れません（{reason}）。"
NO_LOCATION = (
    "スキャンしたページがあり、文字の位置の分からないOCR（ビジョンモデル）で読み取ったため、"
    "マスク済みPDFは作れません。設定の pdf.ocr_engine を tesseract にしてください。"
)
NO_OCR_LAYER = (
    "スキャンした画像に文字の層を重ねたページがあり、OCRを使えないため、マスク済みPDFは"
    "作れません（{reason}）。画像に写った元の語を消せないためです。"
)
NO_LOCATION_LAYER = (
    "スキャンした画像に文字の層を重ねたページがあり、文字の位置の分からないOCR（ビジョンモデル）"
    "では、マスク済みPDFは作れません。設定の pdf.ocr_engine を tesseract にしてください。"
)
CHANGED = (
    "読みこんだときと、いまの読み取り結果がちがうため（OCR の結果が変わったなど）、"
    "マスク済みPDFは作れません。もう一度読みこんでから、やりなおしてください。"
)
LEAK_HINT = "語が行やページ、段組みをまたいでいるおそれがあります。"


@dataclass(frozen=True)
class _Match:
    start: int
    end: int
    token: str


@dataclass(frozen=True)
class _Mark:
    """白く塗ってトークンを書く場所。"""

    boxes: list[BBox]  # 行ごとの範囲
    direction: tuple[int, int]  # 文字の進む向き（回転前の座標で）
    token: str


def _axis(direction: Sequence[float]) -> tuple[int, int]:
    dx, dy = direction[0], direction[1]
    if abs(dx) >= abs(dy):
        return (1 if dx >= 0 else -1, 0)
    return (0, 1 if dy > 0 else -1)


def find_matches(text: str, mappings: list[MappingEntry]) -> list[_Match]:
    """元の語の出現位置。重なるときは長いほうを選ぶ（テキストのマスクと同じ）。"""
    norm = normalize(text)
    found = [
        _Match(start, end, m.token)
        for m in mappings
        for word in dict.fromkeys([m.original, *m.variants])
        for start, end in find_word(norm, word)
    ]
    found.sort(key=lambda m: (-(m.end - m.start), m.start))
    chosen: list[_Match] = []
    for m in found:
        if all(m.end <= c.start or c.end <= m.start for c in chosen):
            chosen.append(m)
    return sorted(chosen, key=lambda m: m.start)


def _groups(boxes: Sequence[BBox | None]) -> Iterator[list[BBox]]:
    """行の切れ目（None）で分けた、文字の箱のまとまり。"""
    group: list[BBox] = []
    for box in boxes:
        if box is None:
            if group:
                yield group
            group = []
        else:
            group.append(box)
    if group:
        yield group


def _union(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _page_chars(page: pymupdf.Page) -> tuple[str, list[BBox | None], list[tuple[int, int]]]:
    """ページの文字（行の切れ目は改行）と、1文字ずつの箱・進む向き。"""
    text: list[str] = []
    boxes: list[BBox | None] = []
    dirs: list[tuple[int, int]] = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            direction = _axis(line["dir"])
            for span in line["spans"]:
                for char in span["chars"]:
                    text.append(char["c"])
                    boxes.append(tuple(char["bbox"]))
                    dirs.append(direction)
            text.append("\n")
            boxes.append(None)
            dirs.append((1, 0))
    return "".join(text), boxes, dirs


def _marks(
    text: str,
    boxes: Sequence[BBox | None],
    dirs: Sequence[tuple[int, int]],
    mappings: list[MappingEntry],
) -> list[_Mark]:
    marks = []
    for m in find_matches(text, mappings):
        lines = [_union(g) for g in _groups(boxes[m.start : m.end])]
        if lines:
            marks.append(_Mark(lines, dirs[m.start], m.token))
    return marks


def _shrink(box: BBox, direction: tuple[int, int]) -> pymupdf.Rect:
    x0, y0, x1, y1 = box
    if direction[1] == 0:  # 横に進む行は、上下を縮める
        d = (y1 - y0) * SHRINK
        return pymupdf.Rect(x0, y0 + d, x1, y1 - d)
    d = (x1 - x0) * SHRINK
    return pymupdf.Rect(x0 + d, y0, x1 - d, y1)


_ROTATE = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}


def draw_token(
    page: pymupdf.Page, box: BBox, direction: tuple[int, int], token: str, min_size: float
) -> bool:
    """box にトークンを書く。収まらずに小さな字で書いたら（はみ出したら）True。"""
    rotate = _ROTATE[direction]
    rect = pymupdf.Rect(box)
    across = rotate in (0, 180)
    length, thick = (rect.width, rect.height) if across else (rect.height, rect.width)
    font = "helv" if token.isascii() else "japan"
    unit = pymupdf.get_text_length(token, fontname=font, fontsize=1) or 1
    fit = min(thick * 0.85, length / unit)
    size = max(fit, min_size)
    # 字の高さの真ん中を、範囲の真ん中にそろえる
    gap = (thick - size) / 2 + size * 0.2
    point = {
        0: (rect.x0, rect.y1 - gap),
        90: (rect.x1 - gap, rect.y1),
        180: (rect.x1, rect.y0 + gap),
        270: (rect.x0 + gap, rect.y0),
    }[rotate]
    page.insert_text(point, token, fontname=font, fontsize=size, rotate=rotate, color=(0, 0, 0))
    return bool(fit < min_size)


def _free_part(box: BBox, direction: tuple[int, int], others: list[BBox]) -> BBox:
    """box のうち、ほかの文字と重ならない部分（文字の進む向きに、手前から）。

    PyMuPDF（MuPDF 1.28）は、文字列の途中から文字を消すと、消した最初の1文字の幅だけ
    うしろの文字を前にずらしてしまう。ずれてきた文字にトークンを重ねないようにする。
    """
    x0, y0, x1, y1 = box
    horizontal = direction[1] == 0
    for o in others:
        ox0, oy0, ox1, oy1 = o
        overlap_x = min(x1, ox1) - max(x0, ox0)
        overlap_y = min(y1, oy1) - max(y0, oy0)
        area = max(1e-6, (ox1 - ox0) * (oy1 - oy0))
        if overlap_x <= 0 or overlap_y <= 0 or overlap_x * overlap_y < area * 0.2:
            continue
        # 同じ行（文字の中心が、行の幅の中にある）の文字だけを見る。となりの行の文字は見ない
        middle = (oy0 + oy1) / 2 if horizontal else (ox0 + ox1) / 2
        lo, hi = (y0, y1) if horizontal else (x0, x1)
        if not lo <= middle <= hi:
            continue
        # 文字の進む向きに、box の始まりより手前から始まる文字（消し残りなど）は見ない
        ahead = {
            (1, 0): ox0 >= x0,
            (-1, 0): ox1 <= x1,
            (0, 1): oy0 >= y0,
            (0, -1): oy1 <= y1,
        }.get(direction, True)
        if not ahead:
            continue
        if direction == (1, 0):
            x1 = max(x0, min(x1, ox0))
        elif direction == (-1, 0):
            x0 = min(x1, max(x0, ox1))
        elif direction == (0, 1):
            y1 = max(y0, min(y1, oy0))
        else:
            y0 = min(y1, max(y0, oy1))
    return (x0, y0, x1, y1)


def _clear_outside(page: pymupdf.Page) -> None:
    """表示範囲（CropBox）の外にある文字を消す。

    表示範囲の外の文字は、PyMuPDF では読み取れないので、元の語かどうか確かめられない。
    見えない場所なので、すべて消す。"""
    # 墨消しの位置は、表示範囲の左上を原点にした、回転する前の座標で書く
    box = pymupdf.Rect(0, 0, page.cropbox.width, page.cropbox.height)
    far = 1e5
    for rect in (
        pymupdf.Rect(-far, -far, far, box.y0),
        pymupdf.Rect(-far, box.y1, far, far),
        pymupdf.Rect(-far, box.y0, box.x0, box.y1),
        pymupdf.Rect(box.x1, box.y0, far, box.y1),
    ):
        page.add_redact_annot(rect, fill=None)
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
        text=pymupdf.PDF_REDACT_TEXT_REMOVE,
    )


def _redact_text_page(page: pymupdf.Page, mappings: list[MappingEntry], min_size: float) -> int:
    """文字のあるページ。小さな字で書いたトークンの数を返す。"""
    _clear_outside(page)
    text, boxes, dirs = _page_chars(page)
    marks = _marks(text, boxes, dirs, mappings)
    if not marks:
        return 0
    for mark in marks:
        for box in mark.boxes:
            # 白で塗らない（ずれてきた文字が隠れるため）。下の文字は消え、画像のピクセルは白くなる
            page.add_redact_annot(_shrink(box, mark.direction), fill=None)
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
        text=pymupdf.PDF_REDACT_TEXT_REMOVE,
    )
    _, after, _ = _page_chars(page)
    remaining = [b for b in after if b is not None]
    small = 0
    for mark in marks:
        # トークンは、いちばん長い行の場所に書く
        box = max(mark.boxes, key=lambda b: max(b[2] - b[0], b[3] - b[1]))
        free = _free_part(box, mark.direction, remaining)
        small += draw_token(page, free, mark.direction, mark.token, min_size)
    return small


@dataclass(frozen=True)
class _Gray:
    """白黒にしたページの画像。ピクセルの値はページごとに1回だけ取り出す。"""

    width: int
    height: int
    samples: bytes

    @classmethod
    def of(cls, pix: pymupdf.Pixmap) -> "_Gray":
        gray = pymupdf.Pixmap(pymupdf.csGRAY, pix)
        return cls(gray.width, gray.height, bytes(gray.samples))

    def ink(self, x: int, y0: int, y1: int, vertical: bool) -> bool:
        """列（縦書きなら行）x の、y0〜y1 の範囲に、字の黒い部分があるか。"""
        if vertical:
            row = x * self.width
            return any(v < 128 for v in self.samples[row + max(0, y0) : row + min(y1, self.width)])
        top, bottom = max(0, y0), min(y1, self.height)
        return any(self.samples[y * self.width + x] < 128 for y in range(top, bottom))


def _snap(
    gray: _Gray, lo: float, hi: float, band: tuple[int, int], vertical: bool, limit: float
) -> tuple[float, float]:
    """範囲の両端を、字の黒い部分が切れるところまで外へ広げる（limit ピクセルまで）。"""
    size = gray.height if vertical else gray.width
    start, end = int(lo), min(int(hi), size - 1)
    while start > 0 and lo - start < limit and gray.ink(start, *band, vertical):
        start -= 1
    while end < size - 1 and end - hi < limit and gray.ink(end, *band, vertical):
        end += 1
    return float(start), float(end)


def _center(box: BBox | None, vertical: bool) -> float | None:
    if box is None:
        return None
    return (box[1] + box[3]) / 2 if vertical else (box[0] + box[2]) / 2


def _scanned_boxes(line: OcrLine, start: int, end: int, gray: _Gray) -> BBox | None:
    """OCR の行のうち start〜end の文字を塗る範囲（ピクセル）。

    Tesseract の文字の位置は数十ピクセルずれることがあるので、となりの文字の中心までを範囲にし、
    さらに字の黒い部分が切れるところまで広げる。元の語が残らないことを優先し、となりの字まで
    塗ることがある。
    """
    chars = [b for b in line.boxes[start:end] if b is not None]
    whole = line.bbox
    if not chars or whole is None:
        return None
    vertical = (whole[3] - whole[1]) > (whole[2] - whole[0]) * 1.5 and len(line.text) > 1
    a, b = (1, 3) if vertical else (0, 2)
    c, d = (0, 2) if vertical else (1, 3)
    prev = next((x for x in reversed(line.boxes[:start]) if x is not None), None)
    after = next((x for x in line.boxes[end:] if x is not None), None)
    lo = _center(prev, vertical)
    hi = _center(after, vertical)
    lo = min(c_[a] for c_ in chars) - OCR_PAD if lo is None else min(lo, min(c_[a] for c_ in chars))
    hi = max(c_[b] for c_ in chars) + OCR_PAD if hi is None else max(hi, max(c_[b] for c_ in chars))
    band = (int(whole[c] - OCR_PAD), int(whole[d] + OCR_PAD))
    lo, hi = _snap(gray, lo, hi, band, vertical, limit=whole[d] - whole[c])
    if vertical:
        return (band[0], lo, band[1], hi)
    return (lo, band[0], hi, band[1])


def _native_boxes(page: pymupdf.Page, mappings: list[MappingEntry]) -> list[_Mark]:
    """スキャンしたページにもともとある文字（見えない文字の層など）の、元の語の場所（ピクセル）。"""
    text, boxes, dirs = _page_chars(page)
    matrix = page.rotation_matrix * pymupdf.Matrix(OCR_DPI / 72, OCR_DPI / 72)
    marks = []
    for mark in _marks(text, boxes, dirs, mappings):
        shown = [tuple(pymupdf.Rect(b) * matrix) for b in mark.boxes]
        marks.append(_Mark(shown, (1, 0), mark.token))
    return marks


def _redact_scanned_page(
    doc: pymupdf.Document,
    index: int,
    lines: list[OcrLine],
    mappings: list[MappingEntry],
    min_size: float,
) -> int:
    """スキャンしたページ。OCR の文字の位置で画像を白く塗り、画像だけのページに作りなおす。

    ページにもともとある文字（見えない文字の層）の元の語の場所も塗る。元の語がなくても
    作りなおす（見えない文字の層などを残さないため）。"""
    page = doc[index]
    # 注釈・フォームは描かない（OCR した画像と同じにする。中身はサニタイズで消す）
    pix = page.get_pixmap(dpi=OCR_DPI, annots=False)
    gray = _Gray.of(pix)
    # 行ごとの文字の、ページ全体の文字の中での位置
    offsets, pos = [], 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln.text) + 1
    text = "\n".join(ln.text for ln in lines)
    marks: list[_Mark] = []
    for m in find_matches(text, mappings):
        boxes: list[BBox] = []
        for ln, offset in zip(lines, offsets, strict=True):
            start, end = max(m.start, offset) - offset, min(m.end, offset + len(ln.text)) - offset
            if start < end and (box := _scanned_boxes(ln, start, end, gray)) is not None:
                boxes.append(box)
        if boxes:
            vertical = all((b[3] - b[1]) > (b[2] - b[0]) * 1.5 for b in boxes)
            marks.append(_Mark(boxes, (0, 1) if vertical else (1, 0), m.token))
    native = _native_boxes(page, mappings)
    for mark in marks + native:
        for x0, y0, x1, y1 in mark.boxes:
            irect = pymupdf.IRect(x0 - OCR_PAD, y0 - OCR_PAD, x1 + OCR_PAD, y1 + OCR_PAD)
            pix.set_rect(irect & pix.irect, (255,) * pix.n)
    # 文字の層の語が、OCR で見つけた同じ語と重なるときは、トークンを1回だけ書く
    marks += [n for n in native if not any(_same_place(n, o) for o in marks)]
    width, height = page.rect.width, page.rect.height
    new = doc.new_page(pno=index, width=width, height=height)
    new.insert_image(new.rect, stream=pix.tobytes("jpeg", jpg_quality=JPEG_QUALITY))
    scale = 72 / OCR_DPI
    small = 0
    for mark in marks:
        x0, y0, x1, y1 = max(mark.boxes, key=lambda b: max(b[2] - b[0], b[3] - b[1]))
        box = (x0 * scale, y0 * scale, x1 * scale, y1 * scale)
        small += draw_token(new, box, mark.direction, mark.token, min_size)
    doc.delete_page(index + 1)
    return small


def _same_place(a: _Mark, b: _Mark) -> bool:
    """同じトークンで、範囲が重なるか。"""
    return a.token == b.token and any(
        x[0] < y[2] and y[0] < x[2] and x[1] < y[3] and y[1] < x[3]
        for x in a.boxes
        for y in b.boxes
    )


def _pages(numbers: list[int]) -> str:
    return "、".join(str(n + 1) for n in numbers)


def mask_bytes(
    data: bytes,
    mappings: list[MappingEntry],
    config: PdfConfig,
    ocr: OcrChoice | None,
    source_text: str | None = None,
) -> MaskedFile:
    """元の語をトークンに置き換えたPDFを作る。元の語が残ったら LeakError。

    source_text は、検出に使った文字（読みこんだときの読み取り結果）。わたされたら、
    いま読み取った結果と同じか確かめる（OCR の結果がちがうと、検出していない語が残るため）。
    """
    # OCR は PyMuPDF の鍵の外で行う（時間がかかるため）。結果はそのまま黒塗りに使う
    read = extract.read_content(data, config, ocr=ocr)
    if read.reason:
        raise FormatError(NO_OCR.format(reason=read.reason))
    scanned = extract.scanned_pages(read.content, config)
    if scanned:
        raise FormatError(NO_OCR.format(reason=ocr.reason if ocr else "OCR を使っていません"))
    if read.ocr_lines and ocr is not None and ocr.engine is not None and not ocr.engine.locates:
        raise FormatError(NO_LOCATION)
    if source_text is not None:
        now = extract.to_document(read.content, config).text
        if _plain_text(now) != _plain_text(source_text):
            raise FormatError(CHANGED)
    # 画像がページの大半をおおう、文字のあるページ（スキャンに文字の層を重ねたPDF）。
    # 検出には文字の層を使い（読み取りの結果は変えない）、ここで OCR して画像の語の場所を知る
    searchable = extract.searchable_pages(read.content, config)
    layer_lines: dict[int, list[OcrLine]] = {}
    if searchable:
        if ocr is None or ocr.engine is None:
            raise FormatError(
                NO_OCR_LAYER.format(reason=ocr.reason if ocr else "OCR を使っていません")
            )
        if not ocr.engine.locates:
            raise FormatError(NO_LOCATION_LAYER)
        layer_lines, reason = extract.ocr_pages(data, searchable, ocr.engine)
        if reason:
            raise FormatError(NO_OCR_LAYER.format(reason=reason))
    unreadable = [
        i
        for i, page in enumerate(read.content.pages)
        if not page.ocr and extract.unreadable(page, config)
    ]
    # PyMuPDF は、別々の文書でも複数のスレッドから同時に使えない
    with LOCK:
        try:
            done = _mask(data, mappings, config, read.ocr_lines, layer_lines)
        except FormatError:
            raise
        except Exception as e:
            raise FormatError(BROKEN) from e
    out, small, images = done.data, done.small, done.images
    if done.leftover:
        raise LeakError(done.leftover, ["PDFの中の文字列"])

    # 保存したPDFを読みなおして、元の語が残っていないか確かめる（§8.3 の8・§9.3）。
    # 文字の層を重ねたページは、文字の層だけを置き換えたものを調べる
    # （文字の層で見つけられなかった語は、画像の同じ場所を塗っていないため）
    check = extract.extract_bytes(done.check or out, config)
    if leaks := find_leaks(check.text, mappings):
        raise LeakError([m.token for m in leaks], hint=LEAK_HINT)
    # 画像がページの大半をおおうが、文字の層を重ねたページとはみなさなかった文字のページ
    # （インライン画像は images に入らないので、画像の割合だけで決める）
    large = [
        i
        for i, page in enumerate(read.content.pages)
        if not page.ocr and i not in searchable and page.image_ratio >= extract.SCAN_IMAGE_RATIO
    ]
    notices = []
    if read.ocr_lines:
        notices.append(SCANNED_NOTICE.format(pages=_pages(sorted(read.ocr_lines))))
    if searchable:
        notices.append(SEARCHABLE_NOTICE.format(pages=_pages(searchable)))
    if large:
        notices.append(LARGE_IMAGE_NOTICE.format(pages=_pages(large)))
    if others := [i for i in images if i not in large]:
        notices.append(IMAGE_NOTICE.format(pages=_pages(others)))
    if unreadable:
        notices.append(UNREADABLE_NOTICE.format(pages=_pages(unreadable)))
    if small:
        notices.append(SMALL_NOTICE.format(n=small))
    log.event(
        "pdf_mask",
        pages=len(read.content.pages),
        scanned=len(read.ocr_lines),
        searchable=len(searchable),
        small=small,
    )
    return MaskedFile(out, notices)


def _plain_text(text: str) -> str:
    return text.replace("\r\n", "\n").strip()


@dataclass(frozen=True)
class _Masked:
    data: bytes
    small: int  # 小さな字で書いたトークンの数
    images: list[int]  # 画像のある、文字のページ
    leftover: list[str]  # 全体のもれチェックで見つかった語のトークン
    # もれチェック用のPDF。文字の層を重ねたページだけ、作りなおさずに文字の層を置き換えたもの
    # （そのようなページがなければ None）
    check: bytes | None


def _mask(
    data: bytes,
    mappings: list[MappingEntry],
    config: PdfConfig,
    ocr_lines: dict[int, list[OcrLine]],
    layer_lines: dict[int, list[OcrLine]],
) -> _Masked:
    with pymupdf.open(stream=data, filetype="pdf") as original:
        if original.needs_pass:
            raise FormatError("パスワードのかかったPDFは読めません。解除してから読みこんでください")
        # 非表示のレイヤーの文字も置き換えられるよう、すべて表示にして読みなおす
        if expose_layers(original):
            data = bytes(original.tobytes())
    with (
        pymupdf.open(stream=data, filetype="pdf") as doc,
        pymupdf.open() as layers,
        pymupdf.open() as check,
    ):
        small = 0
        images = []
        copied: dict[int, int] = {}  # ページの番号 → 写しの番号
        for index in range(doc.page_count):
            if index in layer_lines:
                # 作りなおす前に写しをとり、文字のページと同じように文字の層を置き換える
                layers.insert_pdf(doc, from_page=index, to_page=index)
                copied[index] = layers.page_count - 1
                _redact_text_page(layers[-1], mappings, config.min_font_size)
            lines = ocr_lines.get(index, layer_lines.get(index))
            if lines is not None:
                small += _redact_scanned_page(doc, index, lines, mappings, config.min_font_size)
                continue
            page = doc[index]
            if page.get_images():
                images.append(index)
            small += _redact_text_page(page, mappings, config.min_font_size)
        checked = None
        if copied:
            # ページの順番はそのままにする（ページをまたぐ語を、もれチェックで見つけるため）
            for index in range(doc.page_count):
                source, at = (layers, copied[index]) if index in copied else (doc, index)
                check.insert_pdf(source, from_page=at, to_page=at)
            sanitize(check)
            checked = bytes(check.tobytes(garbage=4, deflate=True))
        sanitize(doc)
        out = bytes(doc.tobytes(garbage=4, deflate=True, clean=True))
    # 文字の読み取りでは見えない場所（構造の情報・ページの外の文字など）も調べる
    with pymupdf.open(stream=out, filetype="pdf") as saved:
        leftover = find_raw_leaks(saved, mappings)
    return _Masked(out, small, images, leftover, checked)
