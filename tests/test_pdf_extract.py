import time
from concurrent.futures import ThreadPoolExecutor

import pymupdf
import pytest

from kakuremino.config import Config, PdfConfig
from kakuremino.detect import detect_all
from kakuremino.formats import read_document
from kakuremino.formats.base import EXTRAS_HEADING, ExtractedDoc, FormatError
from kakuremino.formats.pdf import extract
from kakuremino.formats.pdf.backend import Block, Line, Page, PdfContent, Table
from kakuremino.mask.masker import mask_text
from kakuremino.models import EntityType
from kakuremino.normalize import find_word, normalize
from kakuremino.review import review
from kakuremino.verify.leak_check import find_leaks
from tests.fixtures import make_fixtures as fx
from tests.test_detect import FakeChat, reply


def read(data: bytes) -> ExtractedDoc:
    return read_document("x.pdf", data)


def in_order(text: str, *parts: str) -> bool:
    positions = [text.find(p) for p in parts]
    return -1 not in positions and positions == sorted(positions)


# --- 読み順（完了条件）


def test_one_column_keeps_order() -> None:
    doc = read(fx.one_column())
    assert doc.body.startswith("<!-- page 1 -->")
    assert in_order(doc.body, *fx.ONE_COLUMN)


def test_two_columns_read_left_column_first() -> None:
    body = read(fx.two_columns()).body
    assert in_order(body, "タイトル", *fx.LEFT_COLUMN, *fx.RIGHT_COLUMN)


def test_table_becomes_markdown_without_duplicates() -> None:
    body = read(fx.with_table()).body
    table = "| 氏名 | 金額 |\n| --- | --- |\n| 山田太郎 | 1,000円 |\n| 佐藤花子 | 2,000円 |"
    assert in_order(body, "表の前の文章", table, "表の後の文章")
    assert body.count("山田太郎") == 1


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("crop", [None, (40, 50, 500, 700)])
@pytest.mark.parametrize("mediabox", [None, "[36 36 631 878]", "[-20 10 575 852]"])
def test_table_on_rotated_or_cropped_page(
    rotation: int, crop: tuple[float, float, float, float] | None, mediabox: str | None
) -> None:
    body = read(fx.rotated_table(rotation, crop, mediabox)).body
    assert "| 山田太郎 | 1,000円 |" in body
    assert body.count("山田太郎") == 1
    assert "表の前の文章" in body
    assert "表の後の文章" in body


def test_landscape_slides_use_rotated_page_size() -> None:
    body = read(fx.landscape_slides()).body
    # 下のほうの本文は、フッターとみなされずに各ページに残る
    assert body.count("下のほうの本文") == 2
    assert in_order(
        body, "<!-- page 1 -->", "スライド1のタイトル", "下のほうの本文", "<!-- page 2 -->"
    )
    assert "1" not in body.splitlines()
    assert extract.COMMON_HEADING not in body


def test_vertical_text_reads_right_to_left() -> None:
    assert in_order(read(fx.vertical()).body, *fx.VERTICAL)


def test_header_appears_once_and_page_numbers_are_removed() -> None:
    body = read(fx.multi_page()).body
    assert body.count(fx.HEADER) == 1
    assert in_order(body, extract.COMMON_HEADING, fx.HEADER, "<!-- page 1 -->", "<!-- page 3 -->")
    assert "- 2 -" not in body


# --- 本文以外の情報（完了条件：メタデータの人名が検出される）


def test_extras_are_extracted() -> None:
    doc = read(fx.with_extras())
    extras = "\n".join(doc.extras)
    for name in ("鈴木一郎", "高橋次郎", "伊藤三郎", "渡辺四郎", "中村五郎"):
        assert name in extras
    assert "添付ファイルが1件" in doc.notices[-1]
    assert doc.extras_start is not None
    assert doc.text[doc.extras_start :].startswith(EXTRAS_HEADING)


def test_person_in_metadata_is_detected_and_masked() -> None:
    doc = read(fx.with_extras())
    chat = FakeChat(reply((fx.META_AUTHOR, "PERSON")))
    spans = detect_all(doc.text, Config(), chat=chat).spans
    assert any(s.text == fx.META_AUTHOR and s.type is EntityType.PERSON for s in spans)

    masked = mask_text(doc.text, review(doc.text, spans, set()).spans, Config().mask)
    assert fx.META_AUTHOR not in masked.text
    assert not find_leaks(masked.text, masked.mappings)


# --- スキャンページ（完了条件：「OCRが必要です」と出す）


def test_scanned_page_needs_ocr() -> None:
    doc = read(fx.scanned())
    assert "1ページ目は文字のあるページです。" in doc.body
    assert doc.notices[0] == extract.PDF_CAUTION
    assert len(doc.notices) == 2
    assert doc.notices[1].startswith("2ページはスキャンした画像のようです。OCRが必要です。")
    assert "<!-- page 2: スキャンした画像" in doc.body


def test_scan_threshold_is_configurable() -> None:
    doc = read_document("x.pdf", fx.scanned(), PdfConfig(scan_text_threshold=0))
    assert doc.notices == [extract.PDF_CAUTION]


# --- 読めない PDF


def test_broken_pdf_is_reported() -> None:
    with pytest.raises(FormatError, match="PDFとして読めません"):
        read(b"%PDF-1.7 broken")


def test_encrypted_pdf_is_reported() -> None:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    with pytest.raises(FormatError, match="パスワード"):
        read(data)


def test_damaged_content_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("damaged")

    monkeypatch.setattr(pymupdf.Page, "get_text", broken)
    with pytest.raises(FormatError, match="PDFとして読めません"):
        read(fx.one_column())


def test_unknown_suffix_is_rejected() -> None:
    with pytest.raises(FormatError):
        read_document("x.exe", b"")


# --- 読み順の判定（合成したレイアウト）


def line(text: str, x0: float, y0: float, x1: float, y1: float) -> Line:
    return Line(text, (x0, y0, x1, y1))


def page_of(*blocks: Block, tables: list[Table] | None = None) -> Page:
    return Page(width=600, height=800, blocks=list(blocks), tables=tables or [])


def body_of(page: Page) -> str:
    return extract.to_document(PdfContent([page]), PdfConfig()).body


def test_label_value_rows_are_not_treated_as_columns() -> None:
    rows = [("氏名", "山田"), ("住所", "東京"), ("電話", "03")]
    blocks = [
        Block([line(text, x, 200 + i * 20, x + 100, 212 + i * 20)])
        for i, row in enumerate(rows)
        for text, x in zip(row, (60, 360), strict=True)
    ]
    assert in_order(body_of(page_of(*blocks)), "氏名", "山田", "住所", "東京", "電話", "03")


def test_full_width_block_separates_column_groups() -> None:
    def para(text: str, x: float, y: float) -> Block:
        return Block([line(text, x, y, x + 200, y + 12), line("続き", x, y + 14, x + 200, y + 26)])

    page = page_of(
        para("上左", 60, 200),
        para("上右", 340, 200),
        Block([line("全幅の見出し", 60, 300, 540, 312)]),
        para("下左", 60, 400),
        para("下右", 340, 400),
    )
    assert in_order(body_of(page), "上左", "上右", "全幅の見出し", "下左", "下右")


def test_table_cells_are_escaped() -> None:
    table = Table((0, 0, 100, 100), [["ABC|01", None], ["改\n行", "x"]])
    md = extract.table_markdown(table)
    assert md == "| ABC｜01 |  |\n| --- | --- |\n| 改行 | x |"
    # 全角にした「|」も、辞書の語として見つかる
    assert list(find_word(normalize(md), "ABC|01"))


@pytest.mark.parametrize(
    ("cell", "joined"),
    [
        ("sato@exam\nple.com", "sato@example.com"),
        ("03-1234-\n5678", "03-1234-5678"),
        ("https://example.com/\npath", "https://example.com/path"),
        ("http://exam\nple.com", "http://example.com"),
        ("1,000,\n000円", "1,000,000円"),
        ("03-1234-5678\n03-9876-5432", "03-1234-5678 03-9876-5432"),
        ("taro@example.com\nhanako@example.com", "taro@example.com hanako@example.com"),
        ("100\n200", "100 200"),
        ("Tokyo\nOffice", "Tokyo Office"),
        ("東京\nOffice", "東京 Office"),
        ("株式会社テ\nスト", "株式会社テスト"),
        ("メール：taro@\nexample.co.jp", "メール：taro@example.co.jp"),
        ("TEL:03-1234-\n5678", "TEL:03-1234-5678"),
    ],
)
def test_wrapped_cell_lines_are_joined(cell: str, joined: str) -> None:
    assert extract.table_markdown(Table((0, 0, 1, 1), [[cell]])) == f"| {joined} |\n| --- |"


@pytest.mark.parametrize("text", ["3", "- 3 -", "3 / 10", "p.3", "Page 3", "3ページ", "３"])
def test_page_numbers(text: str) -> None:
    assert extract.is_page_number(text, 10)


@pytest.mark.parametrize("text", ["第3章", "2026年", "03-1234", "合計3", "2024", "1000001", "11"])
def test_not_page_numbers(text: str) -> None:
    assert not extract.is_page_number(text, 10)


def test_page_number_on_single_page_is_removed_but_other_footer_kept() -> None:
    page = page_of(
        Block([line("本文", 60, 300, 200, 312)]),
        Block([line("1", 290, 780, 300, 792)]),
        Block([line("株式会社テスト", 60, 780, 200, 792)]),
    )
    body = body_of(page)
    assert "株式会社テスト" in body
    assert "1" not in body.splitlines()


def test_text_inside_table_frame_but_not_in_cells_is_kept() -> None:
    table = Table((50, 100, 400, 300), [["氏名", "金額"], ["山田太郎", "1,000円"]])
    page = page_of(
        Block([line("山田太郎", 60, 150, 120, 162)]),
        Block([line("担当: 佐藤花子", 60, 280, 200, 292)]),
        tables=[table],
    )
    body = body_of(page)
    assert body.count("山田太郎") == 1
    assert "担当: 佐藤花子" in body


def test_two_columns_with_one_line_per_block() -> None:
    rows = 6
    blocks = [
        Block([line(f"{side}{i}行目の文章です", x, 200 + i * 16, x + 240, 212 + i * 16)])
        for side, x in (("左", 50), ("右", 320))
        for i in range(rows)
    ]
    body = body_of(page_of(*blocks))
    assert in_order(
        body, *(f"左{i}行目" for i in range(rows)), *(f"右{i}行目" for i in range(rows))
    )


def test_vertical_cell_is_joined_without_spaces() -> None:
    table = Table(
        (0, 0, 100, 100), [["氏\n名", "山\n田\n太\n郎"], ["Tokyo\nOffice", "東京\nOffice"]]
    )
    md = extract.table_markdown(table)
    assert "| 氏名 | 山田太郎 |" in md
    assert "| Tokyo Office | 東京 Office |" in md


def test_margin_lines_differing_in_numbers_stay_on_their_pages() -> None:
    def page(total: str, number: int) -> Page:
        return page_of(
            Block([line("本文", 60, 300, 200, 312)]),
            Block([line(total, 60, 760, 200, 772)]),
            Block([line(f"社外秘 {number}/3", 400, 780, 540, 792)]),
        )

    totals = ["合計 150,000円", "合計 98,000円", "合計 7,000円"]
    pages = [page(total, n) for n, total in enumerate(totals, start=1)]
    body = extract.to_document(PdfContent(pages), PdfConfig()).body
    assert in_order(body, "<!-- page 1 -->", totals[0], "<!-- page 2 -->", totals[1], totals[2])
    # ページ番号だけがちがうフッターは、共通のものとして1回だけ出す
    assert body.count("社外秘") == 1
    assert in_order(body, extract.COMMON_HEADING, "社外秘 1/3", "<!-- page 1 -->")


def test_page_number_like_difference_on_two_pages_is_kept() -> None:
    def page(text: str) -> Page:
        return page_of(
            Block([line("本文", 60, 300, 200, 312)]), Block([line(text, 60, 760, 200, 772)])
        )

    body = extract.to_document(
        PdfContent([page("本文"), page("本文"), page("担当 Room 3"), page("担当 Room 4")]),
        PdfConfig(),
    ).body
    assert in_order(body, "<!-- page 3 -->", "担当 Room 3", "<!-- page 4 -->", "担当 Room 4")


def test_numbers_in_margin_larger_than_page_count_are_kept() -> None:
    page = page_of(
        Block([line("本文", 60, 300, 200, 312)]),
        Block([line("2024", 60, 780, 100, 792)]),
        Block([line("1", 290, 780, 300, 792)]),
    )
    lines = body_of(page).splitlines()
    assert "2024" in lines
    assert "1" not in lines


def test_page_without_readable_text_is_reported() -> None:
    outlined = Page(width=600, height=800, blocks=[], drawings=500)
    blank = Page(width=600, height=800, blocks=[])
    text = Page(width=600, height=800, blocks=[Block([line("あ" * 30, 60, 300, 400, 312)])])
    doc = extract.to_document(PdfContent([text, outlined, blank]), PdfConfig())
    assert doc.notices == [
        extract.PDF_CAUTION,
        "2ページは、文字をほとんど読み取れませんでした。文字が図形や画像になっている"
        "おそれがあります。元の資料と見くらべて、抜けている文字がないか確かめてください。",
    ]
    empty = extract.to_document(PdfContent([blank]), PdfConfig())
    assert empty.notices == [
        extract.PDF_CAUTION,
        "PDFから文字を読み取れませんでした。元の資料と見くらべて確かめてください。",
    ]


def test_sideways_table_on_upright_page_is_not_reversed() -> None:
    body = read(fx.sideways_table()).body
    assert "郎太田山" not in body.replace(" ", "")
    assert "山田太郎" in body


def test_reading_is_serialized() -> None:
    from kakuremino.formats.pdf import pymupdf_backend

    with ThreadPoolExecutor(1) as pool:
        assert pymupdf_backend._LOCK.acquire(blocking=False)
        try:
            future = pool.submit(read, fx.one_column())
            time.sleep(0.2)
            assert not future.done()
        finally:
            pymupdf_backend._LOCK.release()
        assert "山田太郎" in future.result(timeout=5).body


def test_broken_coordinates_are_reported() -> None:
    inf = float("inf")
    page = page_of(Block([line("本文", inf, inf, inf, inf)]))

    class Backend:
        def read(self, data: bytes) -> PdfContent:
            return PdfContent([page])

    with pytest.raises(FormatError, match="PDFとして読めません"):
        extract.extract_bytes(b"", PdfConfig(), Backend())


@pytest.mark.parametrize(
    ("first", "second"),
    [("合計 1,000円", "合計 2,000円"), ("2024年1月1日", "2024年2月1日"), ("No.1", "No.2")],
)
def test_numbers_that_are_not_page_numbers_keep_footers_apart(first: str, second: str) -> None:
    def page(text: str) -> Page:
        return page_of(
            Block([line("本文", 60, 300, 200, 312)]), Block([line(text, 60, 760, 200, 772)])
        )

    body = extract.to_document(PdfContent([page(first), page(second)]), PdfConfig()).body
    assert extract.COMMON_HEADING not in body
    assert in_order(body, "<!-- page 1 -->", first, "<!-- page 2 -->", second)


@pytest.mark.parametrize(
    "template", ["社外秘 {} / 3", "- {} -", "p.{}", "Page {}", "{}ページ 社外秘"]
)
def test_page_numbers_inside_footer_are_ignored(template: str) -> None:
    pages = [
        page_of(
            Block([line("本文", 60, 300, 200, 312)]),
            Block([line(f"株式会社テスト {template.format(n)}", 60, 760, 300, 772)]),
        )
        for n in (1, 2, 3)
    ]
    body = extract.to_document(PdfContent(pages), PdfConfig()).body
    assert body.count("株式会社テスト") == 1


def test_wrapped_email_in_paragraph_is_joined() -> None:
    block = Block(
        [
            line("連絡先は sato@exam", 60, 300, 300, 312),
            line("ple.com まで", 60, 314, 300, 326),
            line("TEL 03-1234-", 60, 328, 300, 340),
            line("5678 です。", 60, 342, 300, 354),
            line("お願いします。", 60, 356, 300, 368),
        ]
    )
    body = body_of(page_of(block))
    assert "sato@example.com まで" in body
    assert "TEL 03-1234-5678 です。\nお願いします。" in body


def test_word_split_across_cells_stays_in_body() -> None:
    table = Table((50, 100, 400, 300), [["氏名", "山田", "太郎"]])
    page = page_of(Block([line("山田太郎", 60, 150, 200, 162)]), tables=[table])
    body = body_of(page)
    assert "| 氏名 | 山田 | 太郎 |" in body
    assert "\n山田太郎" in body


def test_pdf_without_pages_is_reported() -> None:
    class Backend:
        def read(self, data: bytes) -> PdfContent:
            return PdfContent([])

    with pytest.raises(FormatError, match="ページがありません"):
        extract.extract_bytes(b"", PdfConfig(), Backend())


@pytest.mark.parametrize(
    ("before", "after", "joined"),
    [
        ("sato@exam", "ple.com", True),
        ("sato@example.", "com", True),
        ("sato", "@example.com", True),
        ("https://example.com/", "path", True),
        ("https://exam", "ple.com", True),
        ("www.example.", "com", True),
        ("TEL 03-1234-", "5678", True),
        ("1,000,", "000円", True),
        ("0312", "-345678", True),
        ("メール：taro@", "example.co.jp", True),
        ("Mail:taro", "@example.co.jp", True),
        ("TEL:03-1234-", "5678", True),
        ("電話03-1234-", "5678", True),
        ("URL：https://exa", "mple.com", True),
        ("URL:https://exa", "mple.com", True),
        ("金額1,000,", "000円", True),
        ("内線0312", "-345678", True),
        ("ABC-123-", "456", False),
        ("v1.2,", "345", False),
        ("見出し：", "03-1234-5678", False),
        ("--------------------", "03-1234-5678", False),
        ("No.", "09012345678", False),
        ("Co., Ltd.", "Next", False),
        ("03-1234-5678", "03-9876-5432", False),
        ("taro@example.com", "hanako@example.com", False),
        ("Hello,", "world", False),
        ("100", "200", False),
        ("株式会社テ", "スト", False),
    ],
)
def test_token_breaks(before: str, after: str, joined: bool) -> None:
    assert extract.is_token_break(before, after) is joined
