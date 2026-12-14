"""PDF からのテキスト抽出（実装計画 §8.2）。

読み順の推定（段組み・縦書き）、表の Markdown 化、ヘッダー・フッターの整理、
スキャンページの判定を行い、ページ区切りを入れた Markdown にする。
"""

import dataclasses
import math
import re
import statistics
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from kakuremino import log
from kakuremino.config import PdfConfig
from kakuremino.formats.base import ExtractedDoc, FormatError
from kakuremino.formats.pdf.backend import (
    BROKEN,
    BBox,
    Block,
    Line,
    Page,
    PageRenderer,
    PdfBackend,
    PdfContent,
    PdfReadError,
    Table,
)
from kakuremino.formats.pdf.ocr import (
    OCR_DPI,
    OcrChoice,
    OcrEngine,
    OcrError,
    OcrLine,
    read_cached,
)
from kakuremino.normalize import nfkc

if TYPE_CHECKING:
    from kakuremino.formats.pdf.pymupdf_backend import PyMuPdfBackend

# ページの上下このくらいの範囲を、ヘッダー・フッターの候補にする
# PDF を読みこんだときにいつも出す注意。スキャンしたページの見分けや、行の切れ目での
# 語のつなぎ方は経験則なので、読み取りに抜けやまちがいが残ることがある
PDF_CAUTION = (
    "PDFからの文字の読み取りは完全ではありません。とくにスキャンしたPDFは、正しく読み取れ"
    "なかったり、読み取れていないことに気づけなかったりすることがあります。また、行の"
    "切れ目で語がつながったり分かれたりして、かくす言葉を見落とすおそれがあります。"
    "元の資料と見くらべて、人の目でもよく確かめてください。"
)
MARGIN_RATIO = 0.12
# 文字がほとんどないページで、図形がこれ以上あれば、文字がアウトラインになっているとみなす
OUTLINE_DRAWINGS = 20
# 1行ずつの段落が、ページ幅のこの割合以上なら段の幅いっぱいの行とみなす（2段組みの判定）
COLUMN_WIDTH_RATIO = 0.3
# スキャンページとみなす、画像がページを覆う割合
SCAN_IMAGE_RATIO = 0.5
COMMON_HEADING = "<!-- ヘッダー・フッター（複数のページに共通） -->"

_PAGE_NUMBER = re.compile(
    r"(?:[-‐–—]\s*)?(?:p\.?|page|ページ)?\s*\d+\s*(?:/\s*\d+|ページ|頁)?\s*(?:[-‐–—])?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _Item:
    bbox: BBox
    text: str
    # 段落の中に複数の行があるか（2段組みの判定に使う）
    multiline: bool = False

    @property
    def center_x(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2


def page_mark(number: int) -> str:
    return f"<!-- page {number} -->"


def _inside(bbox: BBox, area: BBox) -> bool:
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return area[0] - 1 <= cx <= area[2] + 1 and area[1] - 1 <= cy <= area[3] + 1


# 「@」のあとにドットがないメールアドレス、ホスト名にドットがない URL は、途中で切れている
# 行末の語のうち、うしろに続く英数字・記号の部分。「メール：taro@」の「taro@」のように、
# 空白なしでついたラベルを除いて判定する
_ASCII_TAIL = re.compile(r"[\x21-\x7e]+$")
# どれも語の末尾にあてて使う。前にラベルがついていてもよいが、語の途中からは始めない
_UNFINISHED = re.compile(r"(?:[^\s@]+@[^\s.]*|(?<![\w.\-])https?://[^\s.]*)$")
_NUMBER_HEAD = re.compile(r"(?<![\w.,\-])[\d()+][\d()\-]*-$")  # 「03-1234-」
_AMOUNT_HEAD = re.compile(r"(?<![\w.,])\d{1,3}(?:,\d{3})*,$")  # 「1,000,」
_LOCAL_PART = re.compile(r"[\w.+\-]$")  # メールアドレスの「@」の前


def _is_address(token: str) -> bool:
    return "@" in token or "://" in token or token.lower().startswith("www.")


def is_token_break(before: str, after: str) -> bool:
    """行の切れ目が、メールアドレス・URL・電話番号・金額の途中か。

    途中で切れた語に空白や改行が入ると、正規表現で検出できなくなる。それとわかる形のとき
    だけ途中とみなす。区切り線や「No.」「Ltd.」のあとの行、2行に分けて書いた別々の値
    （電話番号とFAX番号など）は、くっつけると検出できなくなるのでつながない。
    """
    if not (before.strip() and after.strip()) or before[-1].isspace() or after[0].isspace():
        return False
    tail, first = _ASCII_TAIL.search(before.split()[-1]), after.split()[0]
    if tail is None or not first[0].isascii():
        return False
    last = tail.group()
    if not (any(c.isalnum() for c in last) and any(c.isalnum() for c in first)):
        return False
    if _UNFINISHED.search(last):
        return True
    end, head = last[-1], first[0]
    if end == "-" and _NUMBER_HEAD.search(last):
        return head.isdigit()
    if end == "," and _AMOUNT_HEAD.search(last):
        return head.isdigit()
    if end in "./:_~%+=#?&" and _is_address(last):
        return True
    if head == "@":
        return _LOCAL_PART.search(last) is not None
    if head in "./" and _is_address(last):
        return True
    return head == "-" and last.isdigit() and first[1:2].isdigit()


def _joint(before: str, after: str) -> str:
    """セルの中の改行の位置に入れる文字。

    日本語どうしの間は詰める（縦書きのセルは1字ずつ改行されて取り出され、詰めないと
    「山 田 太 郎」になる）。英数字の語の途中も詰め、それ以外は空白にする。
    """
    if not (before[-1].isascii() or after[0].isascii()) or is_token_break(before, after):
        return ""
    return " "


def _join_lines(text: str) -> str:
    lines = [" ".join(ln.split()) for ln in text.splitlines() if ln.strip()]
    out = ""
    for ln in lines:
        out += (_joint(out, ln) if out else "") + ln
    return out


def _cell(value: str | None) -> str:
    # 「|」は表の区切りになるので全角にする。NFKC で「|」にもどるので、検出には影響しない
    return _join_lines(value or "").replace("|", "｜")


def _squeeze(text: str) -> str:
    return "".join(nfkc(text).split())


def _cell_texts(table: Table) -> list[str]:
    return [_squeeze(c) for row in table.rows for c in row if c]


def table_markdown(table: Table) -> str:
    rows = [[_cell(c) for c in row] for row in table.rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = [f"| {' | '.join(r)} |" for r in rows]
    lines.insert(1, f"|{' --- |' * width}")
    return "\n".join(lines)


def _block_item(block: Block) -> _Item:
    lines = block.lines
    if all(line.vertical for line in lines):
        # 縦書きは右の行から読む
        lines = sorted(lines, key=lambda line: -line.bbox[2])
    # 行の切れ目は改行のまま残すが、英数字の語の途中で折り返したところはつなぐ
    text = ""
    for ln in lines:
        if text:
            text += "" if is_token_break(text, ln.text) else "\n"
        text += ln.text
    return _Item(block.bbox, text, multiline=len(lines) > 1)


def _page_items(page: Page) -> list[_Item]:
    """表と、表の外にある本文の段落。表のセルに入った文字は、表のほうにだけ入れる。

    表の枠の中でも、1つのセルに入らなかった文字（枠の中の注記など）は本文に残す。
    """
    tables = [(t.bbox, table_markdown(t), _cell_texts(t)) for t in page.tables]
    tables = [t for t in tables if t[1]]
    items = [_Item(bbox, md, multiline=True) for bbox, md, _ in tables]

    def in_table(line: Line) -> bool:
        # 1つのセルに収まっているときだけ。セルの境目で分かれた語（「山田」「太郎」）は、
        # 本文の行にも残して、つながった形で検出できるようにする
        key = _squeeze(line.text)
        return any(
            _inside(line.bbox, bbox) and any(key in cell for cell in cells)
            for bbox, _, cells in tables
        )

    for block in page.blocks:
        lines = [ln for ln in block.lines if not in_table(ln)]
        if lines:
            items.append(_block_item(Block(lines)))
    return items


def _is_vertical_page(page: Page) -> bool:
    count = Counter(
        line.vertical for block in page.blocks for line in block.lines for _ in line.text.strip()
    )
    return count[True] > count[False]


def _median_width(items: list[_Item]) -> float:
    return statistics.median(i.bbox[2] - i.bbox[0] for i in items)


def _two_columns(left: list[_Item], right: list[_Item], page_width: float) -> bool:
    if not left or not right:
        return False
    if any(i.multiline for i in left) and any(i.multiline for i in right):
        return True
    # 1行ずつの段落でも、左右とも段の幅いっぱいの行が多ければ2段組み
    # （行ごとに段落が分かれて取り出される PDF がある）
    wide = page_width * COLUMN_WIDTH_RATIO
    if _median_width(left) >= wide and _median_width(right) >= wide:
        return True
    # 短い行ばかりで、左右が同じ高さに並ぶなら、表や「項目名　値」の一覧とみなす
    paired = sum(any(r.bbox[1] < x.bbox[3] and x.bbox[1] < r.bbox[3] for x in left) for r in right)
    return paired < len(right) / 2


def reading_order(page: Page, items: list[_Item]) -> list[_Item]:
    """読む順に並べる。

    縦書きのページは右から。横書きは上から読み、ページの中央をまたぐ段落がない範囲は、
    2段組みとみなして左の段を先に読む。
    """
    if _is_vertical_page(page):
        return sorted(items, key=lambda i: (-i.bbox[2], i.bbox[1]))
    mid = page.width / 2
    tol = page.width * 0.02
    ordered: list[_Item] = []
    group: list[_Item] = []

    def flush() -> None:
        left = [i for i in group if i.center_x < mid]
        right = [i for i in group if i.center_x >= mid]
        if _two_columns(left, right, page.width):
            ordered.extend(left + right)
        else:
            ordered.extend(sorted(group, key=lambda i: (i.bbox[1], i.bbox[0])))
        group.clear()

    for item in sorted(items, key=lambda i: (i.bbox[1], i.bbox[0])):
        if item.bbox[0] < mid - tol and item.bbox[2] > mid + tol:
            flush()
            ordered.append(item)
        else:
            group.append(item)
    flush()
    return ordered


def _in_margin(item: _Item, page: Page) -> bool:
    return item.bbox[3] <= page.height * MARGIN_RATIO or item.bbox[1] >= page.height * (
        1 - MARGIN_RATIO
    )


def _page_number_in(number: int) -> re.Pattern[str]:
    """文の中で、ページ番号として書かれた number（「社外秘 2/5」「- 2 -」「p.2」「2ページ」）。"""
    edge = r"[\w,.]"
    return re.compile(
        rf"(?<!{edge})(?:p\.|page\s*)?{number}(?:(?!{edge})|(?=ページ|頁))", re.IGNORECASE
    )


_MarginKey = tuple[int, int, str]


def _margin_keys(item: _Item, number: int) -> tuple[_MarginKey, _MarginKey]:
    """ヘッダー・フッターの比較に使うキー（文字列そのまま、ページ番号を無視したもの）。

    位置は少しずれても同じとみなす。金額や日付の中の数字（「1,000円」「1月1日」）は、
    ページ番号とみなさない。
    """
    pos = round(item.bbox[0] / 10), round(item.bbox[1] / 10)
    text = nfkc(item.text)
    shape = _page_number_in(number).sub("#", text, count=1)
    return (*pos, "".join(text.split())), (*pos, "".join(shape.split()))


def is_page_number(text: str, pages: int) -> bool:
    """ページ番号の形で、数字がページ数をこえないもの（「2024」や金額を消さないため）。"""
    text = nfkc(text).strip()
    if _PAGE_NUMBER.fullmatch(text) is None:
        return False
    first = re.search(r"\d+", text)
    return first is not None and int(first.group()) <= pages


def _chars(items: list[_Item]) -> int:
    return sum(len("".join(i.text.split())) for i in items)


def _scanned(page: Page, items: list[_Item], threshold: int) -> bool:
    return _chars(items) < threshold and page.image_ratio >= SCAN_IMAGE_RATIO


def _searchable(page: Page, items: list[_Item], threshold: int) -> bool:
    """スキャンした画像に文字の層を重ねたページか。

    画像がページの大半をおおい、文字も読み取れて、その半分以上が見えない文字（描かない・
    透明・画像の下にある）のページ。背景に画像をしいた、ふつうの文字のページはふくめない。"""
    chars = _chars(items)
    return (
        page.image_ratio >= SCAN_IMAGE_RATIO
        and chars >= max(threshold, 1)
        and page.hidden_chars * 2 >= chars
    )


def _unreadable(page: Page, items: list[_Item], threshold: int) -> bool:
    """スキャンではないが、文字がほとんどなく、図形や画像があるページ。

    文字をアウトライン（図形）にした PDF などで、文字があるのに読み取れない。
    """
    return _chars(items) < threshold and (page.drawings >= OUTLINE_DRAWINGS or page.image_ratio > 0)


def unreadable(page: Page, config: PdfConfig) -> bool:
    """文字が図形や画像になっていて、読み取れないおそれのあるページか。"""
    return _unreadable(page, _page_items(page), config.scan_text_threshold)


def scanned_pages(content: PdfContent, config: PdfConfig) -> list[int]:
    """スキャンした画像のページ（0から数えた番号）。OCR したページはふくめない。"""
    return [
        i
        for i, page in enumerate(content.pages)
        if not page.ocr and _scanned(page, _page_items(page), config.scan_text_threshold)
    ]


def searchable_pages(content: PdfContent, config: PdfConfig) -> list[int]:
    """スキャンした画像に文字の層を重ねたページ（0から数えた番号）。OCR したページはふくめない。

    画像の割合は、スキャンしたページと同じ基準（SCAN_IMAGE_RATIO）で見る。"""
    return [
        i
        for i, page in enumerate(content.pages)
        if not page.ocr and _searchable(page, _page_items(page), config.scan_text_threshold)
    ]


def ocr_page(page: Page, lines: list[OcrLine]) -> Page:
    """OCR の結果を、ページの文字に加える。位置はピクセルからポイントにする。

    ページにもともとある文字（見えない文字の層など）も残す。画像に写っていないので、
    OCR では読めないため。"""
    scale = 72 / OCR_DPI
    blocks: dict[int, list[Line]] = {}
    for i, line in enumerate(lines):
        if not line.text.strip():
            continue
        box = line.bbox
        # 位置の分からない OCR（ビジョンモデル）の行は、読んだ順に上から並べる
        bbox = (
            (box[0] * scale, box[1] * scale, box[2] * scale, box[3] * scale)
            if box
            else (0.0, float(i), page.width, float(i + 1))
        )
        # 縦に長い行は縦書き（jpn_vert で読んだ行）。右の行から読む順にするため
        vertical = box is not None and (box[3] - box[1]) > (box[2] - box[0]) * 1.5
        text = " ".join(line.text.split())
        blocks.setdefault(line.block, []).append(Line(text, bbox, vertical))
    return dataclasses.replace(
        page, blocks=[*page.blocks, *(Block(ls) for ls in blocks.values())], ocr=True
    )


def to_document(content: PdfContent, config: PdfConfig, ocr_reason: str = "") -> ExtractedDoc:
    pages = [(page, _page_items(page)) for page in content.pages]

    # 複数のページで同じ位置に出る文字列は、ヘッダー・フッターとして1回だけ出す
    keys = [
        {_margin_keys(i, number) for i in items if _in_margin(i, page)}
        for number, (page, items) in enumerate(pages, start=1)
    ]
    seen_exact = Counter(exact for page_keys in keys for exact, _ in page_keys)
    seen_shape = Counter(shape for page_keys in keys for _, shape in page_keys)
    # ページ番号だけがちがうものは、偶然の一致（「Room 3」「Room 4」）を避けるため、
    # 3ページ以上かつ半分以上のページに出るときだけ共通とみなす
    shape_needed = max(3, math.ceil(len(pages) / 2))

    def is_common(item: _Item, number: int) -> bool:
        exact, shape = _margin_keys(item, number)
        return seen_exact[exact] > 1 or (exact != shape and seen_shape[shape] >= shape_needed)

    # 同じヘッダー・フッターは、最初に出たページの文字列で1回だけ出す
    common: dict[_MarginKey, str] = {}
    bodies: list[str] = []
    scanned: list[int] = []
    unreadable: list[int] = []
    ocr_read: list[int] = []
    ocr_empty: list[int] = []
    threshold = config.scan_text_threshold
    for number, (page, items) in enumerate(pages, start=1):
        body: list[_Item] = []
        for item in items:
            if _in_margin(item, page):
                if is_page_number(item.text, len(pages)):
                    continue
                if len(pages) > 1 and is_common(item, number):
                    common.setdefault(_margin_keys(item, number)[1], item.text)
                    continue
            body.append(item)
        mark = page_mark(number)
        if page.ocr:
            (ocr_read if _chars(items) else ocr_empty).append(number)
            mark = f"<!-- page {number}: OCRで読み取った文字 -->"
        elif _scanned(page, items, threshold):
            scanned.append(number)
            mark = f"<!-- page {number}: スキャンした画像のため、文字を読み取れません -->"
        elif _unreadable(page, items, threshold):
            unreadable.append(number)
        bodies.append("\n\n".join([mark, *(i.text for i in reading_order(page, body))]))

    parts = [COMMON_HEADING, *common.values()] if common else []
    notices = [PDF_CAUTION]
    if ocr_read:
        listed = "、".join(map(str, ocr_read))
        notices.append(
            f"{listed}ページはスキャンした画像のため、OCRで読み取りました。OCRには読みまちがいや"
            "読み落としがあります。元の資料と見くらべて、とくに入念に確かめてください。"
        )
    if ocr_empty:
        listed = "、".join(map(str, ocr_empty))
        notices.append(f"{listed}ページは、OCRしても文字を読み取れませんでした。")
    if scanned:
        listed = "、".join(map(str, scanned))
        why = f"（{ocr_reason}）" if ocr_reason else ""
        notices.append(
            f"{listed}ページはスキャンした画像のようです。OCRが必要です。"
            f"OCRを使えないため{why}、このページの文字はさがす対象にも、クラウドAIにわたす"
            "テキストにも入りません。"
        )
    if unreadable:
        listed = "、".join(map(str, unreadable))
        notices.append(
            f"{listed}ページは、文字をほとんど読み取れませんでした。文字が図形や画像に"
            "なっているおそれがあります。元の資料と見くらべて、抜けている文字がないか"
            "確かめてください。"
        )
    elif not scanned and pages and not any(_chars(items) for _, items in pages):
        notices.append("PDFから文字を読み取れませんでした。元の資料と見くらべて確かめてください。")
    if content.layers:
        notices.append(
            "PDFに非表示のレイヤーがありました。すべて表示にして読み取りました。"
            "マスク済みPDFでも、すべてのレイヤーが表示になります。"
        )
    if content.attachments:
        notices.append(
            f"PDFに添付ファイルが{content.attachments}件あります。添付ファイルの中身は"
            "確かめていません。"
        )
    log.event(
        "pdf_extract",
        pages=len(pages),
        scanned=len(scanned),
        tables=sum(len(p.tables) for p, _ in pages),
        extras=len(content.extras),
    )
    return ExtractedDoc(
        body="\n\n".join(parts + bodies) + "\n",
        extras=[f"{e.label}: {e.value}" for e in content.extras],
        notices=notices,
    )


def _default_backend() -> "PyMuPdfBackend":
    from kakuremino.formats.pdf.pymupdf_backend import PyMuPdfBackend

    return PyMuPdfBackend()


@dataclass(frozen=True)
class ReadResult:
    content: PdfContent
    # OCR を使えなかった理由（使えなかったページがなければ空）
    reason: str = ""
    # OCR したページ（0から数えた番号）ごとの結果
    ocr_lines: dict[int, list[OcrLine]] = dataclasses.field(default_factory=dict)


def read_content(
    data: bytes,
    config: PdfConfig,
    backend: PdfBackend | None = None,
    ocr: OcrChoice | None = None,
    renderer: PageRenderer | None = None,
) -> ReadResult:
    """PDF を読み、スキャンしたページを OCR する。

    ocr が None なら OCR しない。renderer を省くと、既定のバックエンドで画像にする。
    """
    default = _default_backend() if backend is None else None
    source: PdfBackend = backend or default  # type: ignore[assignment]
    painter: PageRenderer | None = renderer or default
    try:
        content = source.read(data)
    except PdfReadError as e:
        raise FormatError(str(e)) from e
    if not content.pages:
        raise FormatError("PDFにページがありません")
    scanned = scanned_pages(content, config) if ocr is not None else []
    if not scanned:
        return ReadResult(content)
    if ocr is None or ocr.engine is None or painter is None:
        return ReadResult(content, ocr.reason if ocr else "")
    found, reason = ocr_pages(data, scanned, ocr.engine, painter)
    pages = list(content.pages)
    for i, lines in found.items():
        pages[i] = ocr_page(pages[i], lines)
    return ReadResult(dataclasses.replace(content, pages=pages), reason, found)


def ocr_pages(
    data: bytes, indices: list[int], engine: OcrEngine, renderer: PageRenderer | None = None
) -> tuple[dict[int, list[OcrLine]], str]:
    """ページを画像にして OCR する。OCR できなかったページは結果に入れず、その理由を返す。

    renderer を省くと、既定のバックエンドで画像にする。"""
    painter: PageRenderer = renderer or _default_backend()
    found: dict[int, list[OcrLine]] = {}
    reason = ""
    for i in indices:
        try:
            found[i] = read_cached(engine, painter.render(data, i, OCR_DPI))
        except (OcrError, PdfReadError) as e:
            reason = str(e)
    return found, reason


def extract_bytes(
    data: bytes,
    config: PdfConfig,
    backend: PdfBackend | None = None,
    ocr: OcrChoice | None = None,
    renderer: PageRenderer | None = None,
) -> ExtractedDoc:
    read = read_content(data, config, backend, ocr, renderer)
    try:
        return to_document(read.content, config, read.reason)
    except Exception as e:
        # 座標がおかしいなど、開けても中身が壊れていることがある
        raise FormatError(BROKEN) from e


class PdfHandler:
    def __init__(self, config: PdfConfig | None = None) -> None:
        self.config = config or PdfConfig()

    def extract_text(self, path: Path) -> ExtractedDoc:
        return extract_bytes(path.read_bytes(), self.config)
