"""PDF の読み取り結果。ライブラリに依存しない形にする（実装計画 §2.1）。

PDF ライブラリを差し替えるときは、PdfBackend を満たす実装を作ればよい。
座標はページの左上を原点とし、単位はポイント。
"""

from dataclasses import dataclass, field
from typing import Protocol

BBox = tuple[float, float, float, float]  # x0, y0, x1, y1


@dataclass(frozen=True)
class Line:
    text: str
    bbox: BBox
    vertical: bool = False  # 縦書き（文字が上から下へ並ぶ）


@dataclass(frozen=True)
class Block:
    lines: list[Line]

    @property
    def bbox(self) -> BBox:
        return (
            min(line.bbox[0] for line in self.lines),
            min(line.bbox[1] for line in self.lines),
            max(line.bbox[2] for line in self.lines),
            max(line.bbox[3] for line in self.lines),
        )


@dataclass(frozen=True)
class Table:
    bbox: BBox
    rows: list[list[str | None]]


@dataclass(frozen=True)
class Page:
    width: float
    height: float
    blocks: list[Block]
    tables: list[Table] = field(default_factory=list)
    # 画像が覆っている面積（ページの面積に対する割合、0〜1）
    image_ratio: float = 0.0
    # 図形（線や塗り）の数。文字がアウトラインになったページの判定に使う
    drawings: int = 0
    # 見えない文字（描かない・透明・あとから描いた画像の下にある）の数。空白は数えない。
    # スキャンに文字の層を重ねたページの判定に使う
    hidden_chars: int = 0
    # OCR で読み取った文字か
    ocr: bool = False


@dataclass(frozen=True)
class Extra:
    """本文以外の情報。"""

    label: str  # 「作成者」「注釈（2ページ）」など
    value: str


@dataclass(frozen=True)
class PdfContent:
    pages: list[Page]
    extras: list[Extra] = field(default_factory=list)
    attachments: int = 0  # 添付ファイルの数（中身は検査しない）
    # 非表示のレイヤー（OCG）を、すべて表示にして読んだか
    layers: bool = False


BROKEN = "PDFとして読めません。ファイルが壊れていないか確かめてください"


class PdfReadError(Exception):
    """PDF を読めない。文面は利用者にそのまま見せる（原文を含めない）。"""


class PdfBackend(Protocol):
    def read(self, data: bytes) -> PdfContent: ...


class PageRenderer(Protocol):
    def render(self, data: bytes, index: int, dpi: int) -> bytes:
        """ページを見た目の向きで PNG にする。原点は表示範囲（CropBox）の左上。

        注釈・フォームは描かない。"""
        ...
