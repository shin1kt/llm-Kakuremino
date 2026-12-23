"""PyMuPDF（本文・メタデータなど）と pdfplumber（表）による読み取り。

座標は、ページごとに「文字が正立して読める向き」（読む向き）にそろえ、CropBox の左上を原点にする。
ふつうは回転（/Rotate）を反映した見た目の向きだが、回転のせいで文字が横倒しに見える
ページ（回転前の向きで正立している）は、回転前の向きで読む。
PyMuPDF の get_text は回転前・CropBox 基準の座標を、pdfplumber は回転後・MediaBox 基準の
座標を返すので、どちらもここで変換する。
"""

import dataclasses
import io
import threading
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pdfplumber
import pymupdf

from kakuremino.formats.pdf.backend import (
    BROKEN,
    BBox,
    Block,
    Extra,
    Line,
    Page,
    PdfContent,
    PdfReadError,
    Table,
)
from kakuremino.formats.pdf.sanitize import expose_layers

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


def _turn(direction: tuple[float, float], rotation: int) -> tuple[float, float]:
    """向きのベクトルを、ページを rotation 度回したときの見た目の向きにする。"""
    dx, dy = direction
    return {0: (dx, dy), 90: (-dy, dx), 180: (-dx, -dy), 270: (dy, -dx)}[rotation % 360]


def _axis(direction: tuple[float, float]) -> tuple[int, int]:
    dx, dy = direction
    if abs(dx) >= abs(dy):
        return (1 if dx > 0 else -1, 0)
    return (0, 1 if dy > 0 else -1)


@dataclass(frozen=True)
class _Frame:
    """読む向き。回転前の座標から、読む向きの座標への変換。"""

    rotation: int
    matrix: pymupdf.Matrix
    width: float
    height: float

    @classmethod
    def of(cls, page: pymupdf.Page, rotation: int) -> "_Frame":
        w, h = page.cropbox.width, page.cropbox.height
        matrix, size = {
            0: ((1, 0, 0, 1, 0, 0), (w, h)),
            90: ((0, 1, -1, 0, h, 0), (h, w)),
            180: ((-1, 0, 0, -1, w, h), (w, h)),
            270: ((0, -1, 1, 0, 0, w), (h, w)),
        }[rotation]
        return cls(rotation, pymupdf.Matrix(*matrix), *size)

    def bbox(self, bbox: BBox) -> BBox:
        r = pymupdf.Rect(bbox) * self.matrix
        return (r.x0, r.y0, r.x1, r.y1)


def _choose_rotation(page: pymupdf.Page, raw_lines: list[dict[str, Any]]) -> int:
    """文字が正立して読める向き。決められなければ、見た目の向き（/Rotate）。"""
    rotation = int(page.rotation) % 360
    count: Counter[tuple[int, int]] = Counter()
    for line in raw_lines:
        count[_axis(line["dir"])] += sum(len(span["text"].strip()) for span in line["spans"])
    if not count:
        return rotation
    main = count.most_common(1)[0][0]
    seen = _axis(_turn(main, rotation))
    # 見た目で横書き（左→右）なら、そのまま。上→下は、回転していないページなら縦書きとみなす
    # （回転したページでの上→下は、回転前に横書きだった文字が横倒しになったもの）
    if seen == (1, 0) or (seen == (0, 1) and rotation == 0):
        return rotation
    return next(r for r in (0, 90, 180, 270) if _axis(_turn(main, r)) == (1, 0))


def _raw_lines(page: pymupdf.Page) -> list[list[dict[str, Any]]]:
    """テキストのブロックごとの行。"""
    return [
        raw["lines"] for raw in page.get_text("dict", sort=False)["blocks"] if raw.get("type") == 0
    ]


def _image_ratio(page: pymupdf.Page, frame: _Frame) -> float:
    rect = (0.0, 0.0, frame.width, frame.height)
    total = _area(rect)
    if not total:
        return 0.0
    # 画像が重なっていると多めに数えるが、スキャンページの判定には十分
    areas = [_area(_clip(frame.bbox(tuple(info["bbox"])), rect)) for info in page.get_image_info()]
    return min(1.0, sum(areas) / total)


# これより透明な文字は、見えない文字とみなす
HIDDEN_OPACITY = 0.05


def _box_key(box: Sequence[float]) -> tuple[float, ...]:
    return tuple(round(v, 1) for v in box)


def _hidden_chars(page: pymupdf.Page) -> int:
    """見えない文字（描かない・透明・あとから描いた不透明な画像の下にある）の数。

    空白は数えない。数えられないときは0（スキャンに文字の層を重ねたページの判定にだけ使う）。"""
    try:
        # 透明な部分のある画像（すかしなど）の下の文字は、見えているので数えない
        opaque = {_box_key(i["bbox"]) for i in page.get_image_info() if not i["has-mask"]}
        # get_bboxlog の順番は、get_texttrace の seqno と同じ（描いた順）
        images = [
            (i, pymupdf.Rect(box))
            for i, (kind, box) in enumerate(page.get_bboxlog())
            if kind == "fill-image" and _box_key(box) in opaque
        ]
        count = 0
        for span in page.get_texttrace():
            x0, y0, x1, y1 = span["bbox"]
            center = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
            if (
                span["type"] == 3
                or span["opacity"] < HIDDEN_OPACITY
                or any(i > span["seqno"] and center in rect for i, rect in images)
            ):
                count += sum(1 for c in span["chars"] if c[0] > 0 and not chr(c[0]).isspace())
        return count
    except Exception:
        return 0


def _blocks(raw_blocks: list[list[dict[str, Any]]], frame: _Frame) -> list[Block]:
    blocks: list[Block] = []
    for raw_lines in raw_blocks:
        lines: list[Line] = []
        for raw_line in raw_lines:
            text = "".join(span["text"] for span in raw_line["spans"])
            if not text.strip():
                continue
            dx, dy = _turn(raw_line["dir"], frame.rotation)
            lines.append(Line(text, frame.bbox(tuple(raw_line["bbox"])), abs(dy) > abs(dx)))
        if lines:
            blocks.append(Block(lines))
    return blocks


def _unrotate(
    x: float, y: float, rotation: int, width: float, height: float
) -> tuple[float, float]:
    """回転後の座標を、回転前の座標にもどす。width, height は回転前の大きさ。"""
    if rotation == 90:
        return y, height - x
    if rotation == 180:
        return width - x, height - y
    if rotation == 270:
        return width - y, x
    return x, y


def _from_plumber(
    bbox: BBox, plumber: pdfplumber.page.Page, page: pymupdf.Page, frame: _Frame
) -> BBox:
    """pdfplumber の座標（frame の向きに回転・MediaBox 基準）を、読む向きの座標にする。

    pdfplumber の座標には MediaBox の原点のずれが足されている。PyMuPDF の cropbox は、
    x が PDF の座標、y が MediaBox の上端からの距離。
    """
    width, height = float(plumber.width), float(plumber.height)
    if frame.rotation in (90, 270):
        width, height = height, width
    ox, oy = float(plumber.mediabox[0]), float(plumber.mediabox[1])
    corners = [
        _unrotate(x - ox, y - oy, frame.rotation, width, height)
        for x in bbox[0::2]
        for y in bbox[1::2]
    ]
    crop_x = page.cropbox.x0 - page.mediabox.x0
    crop_y = page.cropbox.y0
    xs = [x - crop_x for x, _ in corners]
    ys = [y - crop_y for _, y in corners]
    return frame.bbox((min(xs), min(ys), max(xs), max(ys)))


def _tables(plumber: pdfplumber.page.Page, page: pymupdf.Page, frame: _Frame) -> list[Table]:
    tables = []
    # 横倒しの文字（正立していない文字）は表に入れない。逆順に取り出されて検出できないため。
    # その文字は PyMuPDF が正しい順で読み、本文に残る
    upright = plumber.filter(lambda o: o.get("object_type") != "char" or o.get("upright", True))
    for t in upright.find_tables():
        x0, top, x1, bottom = (float(v) for v in t.bbox)
        bbox = _from_plumber((x0, top, x1, bottom), plumber, page, frame)
        tables.append(Table(bbox, t.extract()))
    return tables


def _turned(data: bytes, rotations: list[int]) -> bytes:
    """pdfplumber に渡すコピー。表を正立した向きで読めるよう、各ページの回転を読む向きにする。"""
    # 壊れた PDF を pdfplumber が別の形に読まないよう、PyMuPDF が読んだとおりに書き出して渡す
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for page, rotation in zip(doc.pages(), rotations, strict=True):
            page.set_rotation(rotation)
        return bytes(doc.tobytes())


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


# PyMuPDF は、別々の文書でも複数のスレッドから同時に使えない（画面は利用者ごとにスレッドが分かれる）
LOCK = threading.Lock()


def _png(page: pymupdf.Page, dpi: int) -> bytes:
    # 注釈・フォームは描かない（中身は本文以外の情報として読み、マスク済みPDFでは消すため）
    return bytes(page.get_pixmap(dpi=dpi, annots=False).tobytes("png"))


class PyMuPdfBackend:
    def read(self, data: bytes) -> PdfContent:
        with LOCK:
            return self._open_and_read(data)

    def render(self, data: bytes, index: int, dpi: int) -> bytes:
        with LOCK:
            try:
                with pymupdf.open(stream=data, filetype="pdf") as doc:
                    if expose_layers(doc):
                        with pymupdf.open(stream=doc.tobytes(), filetype="pdf") as shown:
                            return _png(shown[index], dpi)
                    return _png(doc[index], dpi)
            except Exception as e:
                raise PdfReadError(BROKEN) from e

    def _open_and_read(self, data: bytes) -> PdfContent:
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as e:
            raise PdfReadError(BROKEN) from e
        with doc:
            if doc.needs_pass:
                raise PdfReadError(
                    "パスワードのかかったPDFは読めません。解除してから読みこんでください"
                )
            try:
                # 非表示のレイヤーの文字も読めるよう、すべて表示にして読みなおす
                if expose_layers(doc):
                    data = bytes(doc.tobytes())
                    with pymupdf.open(stream=data, filetype="pdf") as shown:
                        return dataclasses.replace(self._read(shown, data), layers=True)
                return self._read(doc, data)
            except Exception as e:
                # 開けても、中身の一部が壊れていることがある
                raise PdfReadError(BROKEN) from e

    def _read(self, doc: pymupdf.Document, data: bytes) -> PdfContent:
        pages = list(doc.pages())
        raw = [_raw_lines(page) for page in pages]
        frames = [
            _Frame.of(page, _choose_rotation(page, [ln for block in blocks for ln in block]))
            for page, blocks in zip(pages, raw, strict=True)
        ]
        tables: list[list[Table]] = [[] for _ in pages]
        try:
            turned = _turned(data, [f.rotation for f in frames])
            with pdfplumber.open(io.BytesIO(turned)) as plumber:
                # ページの数がちがうときは、どのページの表か分からないので使わない
                if len(plumber.pages) == len(pages):
                    for i, pl_page in enumerate(plumber.pages):
                        tables[i] = _tables(pl_page, pages[i], frames[i])
        except Exception:  # 表が取れなくても、本文は表の中の文字も含めて読める
            tables = [[] for _ in pages]
        return PdfContent(
            [
                Page(
                    width=frame.width,
                    height=frame.height,
                    blocks=_blocks(blocks, frame),
                    tables=page_tables,
                    image_ratio=_image_ratio(page, frame),
                    drawings=len(page.get_cdrawings()),
                    hidden_chars=_hidden_chars(page),
                )
                for page, blocks, frame, page_tables in zip(pages, raw, frames, tables, strict=True)
            ],
            _extras(doc),
            attachments=doc.embfile_count(),
        )
