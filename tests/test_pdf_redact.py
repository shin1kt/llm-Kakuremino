"""マスク済みPDF・サニタイズ・OCR（フェーズ5）。"""

import io
import shutil

import pymupdf
import pytest

from kakuremino.config import Config, PdfConfig
from kakuremino.formats import mask_file, read_document
from kakuremino.formats.base import FormatError, LeakError
from kakuremino.formats.pdf import extract, ocr, redact
from kakuremino.formats.pdf.ocr import OCR_DPI, OcrChoice, OcrLine, choose, parse_tsv
from kakuremino.models import EntityType, MappingEntry
from tests.fixtures import make_fixtures as fx

T = EntityType
MAPPINGS = [
    MappingEntry(token="[PERSON_001]", original=fx.REDACT_NAME, type=T.PERSON),
    MappingEntry(token="[EMAIL_001]", original=fx.REDACT_EMAIL, type=T.EMAIL),
    MappingEntry(token="[ORG_001]", original=fx.REDACT_ORG, type=T.ORG),
]
SECRETS = [m.original for m in MAPPINGS]
HAS_TESSERACT = shutil.which("tesseract") is not None
PX = OCR_DPI / 72


@pytest.fixture(autouse=True)
def _clear_ocr_cache() -> None:
    ocr._CACHE.clear()


def _text(data: bytes) -> str:
    return extract.extract_bytes(data, PdfConfig()).text


def _plain(data: bytes) -> str:
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return "\n".join(page.get_text() for page in doc.pages())


class FakeOcr:
    """スキャンのテスト用。fx.SCAN_LINES を、正しい文字の位置で返す。"""

    name = "fake"
    locates = True

    def __init__(self) -> None:
        self.calls = 0

    def read(self, png: bytes) -> list[OcrLine]:
        self.calls += 1
        lines = []
        size = fx.SCAN_SIZE * PX
        for i, text in enumerate(fx.SCAN_LINES):
            x0 = fx.SCAN_ORIGIN[0] * PX
            base = (fx.SCAN_ORIGIN[1] + i * fx.SCAN_STEP) * PX
            boxes: list[tuple[float, float, float, float] | None] = [
                (x0 + k * size, base - size * 0.88, x0 + (k + 1) * size, base + size * 0.12)
                for k in range(len(text))
            ]
            lines.append(OcrLine(text, boxes, i))
        return lines


def _fake() -> tuple[OcrChoice, FakeOcr]:
    engine = FakeOcr()
    return OcrChoice(engine), engine


# --- 文字のあるPDF


def test_masked_pdf_has_no_originals() -> None:
    masked = redact.mask_bytes(fx.to_redact(), MAPPINGS, PdfConfig(), None)
    text, plain = _text(masked.data), _plain(masked.data)
    for word in SECRETS:
        assert word not in text and word not in plain
    for token in ("[PERSON_001]", "[EMAIL_001]", "[ORG_001]"):
        assert token in plain
    # まわりの文字は残る
    assert "担当は" in plain and "さんです。" in plain and "の見積書です。" in plain


def test_metadata_annotations_and_attachments_are_removed() -> None:
    masked = redact.mask_bytes(fx.to_redact(), MAPPINGS, PdfConfig(), None).data
    with pymupdf.open(stream=masked, filetype="pdf") as doc:
        assert not any(v for k, v in doc.metadata.items() if k not in ("format", "encryption"))
        assert doc.get_xml_metadata() == ""
        assert doc.embfile_count() == 0
        assert doc.get_toc() == []
        for page in doc.pages():
            assert list(page.annots()) == []
            assert list(page.widgets()) == []
            assert page.get_links() == []
    assert fx.REDACT_NAME.encode("utf-16-be") not in masked


def test_tokens_do_not_overlap_the_remaining_text() -> None:
    masked = redact.mask_bytes(fx.to_redact(), MAPPINGS, PdfConfig(), None).data
    with pymupdf.open(stream=masked, filetype="pdf") as doc:
        words = doc[0].get_text("words")
    tokens = [pymupdf.Rect(w[:4]) for w in words if w[4].startswith("[")]
    others = [pymupdf.Rect(w[:4]) for w in words if not w[4].startswith("[")]
    assert tokens
    for token in tokens:
        for other in others:
            overlap = token & other
            assert overlap.is_empty or overlap.get_area() < token.get_area() * 0.2


def test_rotated_and_vertical_pages_are_masked() -> None:
    masked = redact.mask_bytes(fx.to_redact(), MAPPINGS, PdfConfig(), None).data
    with pymupdf.open(stream=masked, filetype="pdf") as doc:
        assert doc[1].rotation == 90
        for index in (1, 2):
            text = doc[index].get_text()
            assert fx.REDACT_NAME not in text and "[PERSON_001]" in text


def test_word_across_lines_is_masked() -> None:
    masked = redact.mask_bytes(fx.to_redact(), MAPPINGS, PdfConfig(), None).data
    plain = _plain(masked)
    assert "宛先は" in plain and "さんです。" in plain
    assert "山田\n" not in plain and "\n太郎" not in plain


def test_leftover_word_stops_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redact, "_redact_text_page", lambda *a: 0)
    with pytest.raises(LeakError):
        redact.mask_bytes(fx.to_redact(), MAPPINGS, PdfConfig(), None)


def test_images_are_reported() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), f"{fx.REDACT_NAME}の写真", fontname=fx.FONT, fontsize=11)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.clear_with(120)
    page.insert_image(pymupdf.Rect(72, 200, 172, 300), pixmap=pix)
    masked = redact.mask_bytes(doc.tobytes(), MAPPINGS, PdfConfig(), None)
    assert any("画像の中の文字" in n for n in masked.notices)


def test_password_pdf_is_refused() -> None:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "x")
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")
    with pytest.raises(FormatError):
        redact.mask_bytes(data, MAPPINGS, PdfConfig(), None)


def test_dispatcher_makes_pdf() -> None:
    masked = mask_file("a.pdf", fx.to_redact(), MAPPINGS, PdfConfig())
    assert masked.data.startswith(b"%PDF")


def test_draw_token_shrinks_and_reports_overflow() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    assert not redact.draw_token(page, (72, 90, 200, 102), (1, 0), "[PERSON_001]", 4)
    assert redact.draw_token(page, (72, 90, 80, 102), (1, 0), "[PERSON_001]", 4)
    assert page.get_text().count("[PERSON_001]") == 2


# --- スキャンしたページ


def test_scanned_page_is_read_with_ocr() -> None:
    choice, engine = _fake()
    doc = read_document("s.pdf", fx.scanned_text(), PdfConfig(), choice)
    assert fx.REDACT_NAME in doc.text
    assert any("OCRで読み取りました" in n for n in doc.notices)
    assert "OCRで読み取った文字" in doc.body
    assert engine.calls == 1


def test_scanned_page_without_ocr_is_reported() -> None:
    doc = read_document("s.pdf", fx.scanned_text(), PdfConfig(), OcrChoice(None, "理由"))
    assert any("OCRが必要です" in n and "理由" in n for n in doc.notices)


def test_scanned_page_is_painted_and_rebuilt() -> None:
    choice, engine = _fake()
    read_document("s.pdf", fx.scanned_text(), PdfConfig(), choice)
    masked = redact.mask_bytes(fx.scanned_text(), MAPPINGS, PdfConfig(), choice)
    assert engine.calls == 1  # 読み取りのときの OCR の結果を使いまわす（同じ画像）
    assert any("OCRで見つけた語だけ" in n for n in masked.notices)
    with pymupdf.open(stream=masked.data, filetype="pdf") as doc:
        page = doc[1]
        assert "[PERSON_001]" in page.get_text() and "[ORG_001]" in page.get_text()
        images = page.get_images()
        assert len(images) == 1
        image = pymupdf.Pixmap(doc, images[0][0])
    gray = pymupdf.Pixmap(pymupdf.csGRAY, image)

    def ink(x0: float, y0: float, x1: float, y1: float) -> int:
        return sum(
            1
            for y in range(int(y0 * PX), int(y1 * PX))
            for x in range(int(x0 * PX), int(x1 * PX))
            if gray.samples[y * gray.width + x] < 128
        )

    base = fx.SCAN_ORIGIN[1]
    size = fx.SCAN_SIZE
    # 「山田太郎」（5〜8文字目）の場所は白く、「担当」は残る
    assert ink(72 + 4 * size, base - size, 72 + 8 * size, base + 2) == 0
    assert ink(72, base - size, 72 + 2 * size, base + 2) > 100


def test_scanned_page_needs_ocr_for_pdf() -> None:
    with pytest.raises(FormatError, match="OCRを使えない"):
        redact.mask_bytes(fx.scanned_text(), MAPPINGS, PdfConfig(), OcrChoice(None, "x"))


def test_ocr_without_locations_cannot_make_pdf() -> None:
    class Vision(FakeOcr):
        name = "vision"
        locates = False

    with pytest.raises(FormatError, match="ビジョンモデル"):
        redact.mask_bytes(fx.scanned_text(), MAPPINGS, PdfConfig(), OcrChoice(Vision()))


def test_tesseract_tsv_is_joined_into_lines() -> None:
    cols = ["level", "page_num", "block_num", "par_num", "line_num", "word_num"]
    head = "\t".join([*cols, "left", "top", "width", "height", "conf", "text"])
    rows = [
        "5\t1\t1\t1\t1\t1\t0\t0\t20\t10\t90\t山田",
        "5\t1\t1\t1\t1\t2\t20\t0\t20\t10\t90\t太郎",
        "5\t1\t1\t1\t1\t3\t60\t0\t30\t10\t90\tabc",
        "5\t1\t1\t1\t2\t1\t0\t20\t10\t10\t90\t次",
    ]
    lines = parse_tsv("\n".join([head, *rows]))
    assert [ln.text for ln in lines] == ["山田太郎 abc", "次"]
    assert lines[0].boxes[0] == (0, 0, 10, 10)
    assert lines[0].boxes[4] is None


def test_ocr_can_be_turned_off() -> None:
    config = Config()
    config.pdf.ocr = False
    assert choose(config).engine is None


@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract がない")
def test_tesseract_reads_and_masks_a_scan() -> None:
    config = Config()
    choice = choose(config)
    assert choice.engine is not None
    doc = read_document("s.pdf", fx.scanned_text(), config.pdf, choice)
    assert fx.REDACT_NAME in doc.text
    masked = redact.mask_bytes(fx.scanned_text(), MAPPINGS, config.pdf, choice)
    # マスク済みのページを、もう一度 OCR しても元の語は出てこない
    with pymupdf.open(stream=masked.data, filetype="pdf") as out:
        png = out[1].get_pixmap(dpi=OCR_DPI).tobytes("png")
    again = "\n".join(ln.text for ln in choice.engine.read(png))
    assert fx.REDACT_NAME not in again and fx.REDACT_ORG not in again
    assert io.BytesIO(masked.data).getvalue().startswith(b"%PDF")


# --- 1周目のレビューの指摘


class BrokenOcr(FakeOcr):
    name = "broken"

    def read(self, png: bytes) -> list[OcrLine]:
        raise ocr.OcrError("OCR が時間内に終わりませんでした")


def test_ocr_failure_is_a_format_error() -> None:
    with pytest.raises(FormatError, match="OCRを使えない"):
        mask_file("s.pdf", fx.scanned_text(), MAPPINGS, PdfConfig(), OcrChoice(BrokenOcr()))


def test_changed_reading_stops_the_file() -> None:
    choice, _ = _fake()
    doc = read_document("s.pdf", fx.scanned_text(), PdfConfig(), choice)
    redact.mask_bytes(fx.scanned_text(), MAPPINGS, PdfConfig(), choice, doc.text)
    with pytest.raises(FormatError, match="読み取り結果がちがう"):
        redact.mask_bytes(fx.scanned_text(), MAPPINGS, PdfConfig(), choice, "ちがう文字")


def _scan_with_hidden_text(hidden: str) -> bytes:
    doc = pymupdf.open(stream=fx.scanned_text(), filetype="pdf")
    doc[1].insert_text((72, 700), hidden, fontname=fx.FONT, fontsize=11, render_mode=3)
    return bytes(doc.tobytes())


def test_hidden_text_on_scanned_pages_is_read_and_removed() -> None:
    data = _scan_with_hidden_text("鈴木一郎")
    choice, _ = _fake()
    assert "鈴木一郎" in read_document("s.pdf", data, PdfConfig(), choice).text
    masked = redact.mask_bytes(data, MAPPINGS, PdfConfig(), choice)
    with pymupdf.open(stream=masked.data, filetype="pdf") as doc:
        assert "鈴木一郎" not in doc[1].get_text()  # ページは画像だけに作りなおす


def test_hidden_layers_are_shown_and_masked() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    layer = doc.add_ocg("secret", on=False)
    page.insert_text((72, 100), "visible", fontname="helv")
    page.insert_text((72, 140), f"{fx.REDACT_NAME}の件", fontname=fx.FONT, oc=layer)
    data = bytes(doc.tobytes())
    read = read_document("a.pdf", data, PdfConfig())
    assert fx.REDACT_NAME in read.text
    assert any("非表示のレイヤー" in n for n in read.notices)
    masked = redact.mask_bytes(data, MAPPINGS, PdfConfig(), None)
    assert fx.REDACT_NAME not in _plain(masked.data)
    assert "[PERSON_001]" in _plain(masked.data)


def _raw(data: bytes) -> bytes:
    with pymupdf.open(stream=data, filetype="pdf") as out:
        return b"".join(
            out.xref_object(x).encode() + (out.xref_stream(x) or b"")
            for x in range(1, out.xref_length())
            if out.xref_object(x)
        )


def test_text_outside_the_page_is_removed() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), f"{fx.REDACT_NAME}の件", fontname=fx.FONT)
    page.insert_text((72, -50), fx.REDACT_NAME, fontname=fx.FONT)  # CIDフォント
    page.insert_text((700, 100), "Yamada Taro", fontname="helv")
    names = [*MAPPINGS, MappingEntry(token="[PERSON_009]", original="Yamada Taro", type=T.PERSON)]
    masked = redact.mask_bytes(bytes(doc.tobytes()), names, PdfConfig(), None).data
    with pymupdf.open(stream=masked, filetype="pdf") as out:
        page = out[0]
        page.set_mediabox(pymupdf.Rect(-2000, -2000, 3000, 3000))
        shown = page.get_text()
    assert fx.REDACT_NAME not in shown and "Yamada" not in shown
    assert b"Yamada" not in _raw(masked)


def test_raw_scan_skips_fonts_and_inline_images() -> None:
    from kakuremino.formats.pdf import scan

    adobe = [MappingEntry(token="[ORG_009]", original="Adobe", type=T.ORG)]
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "日本語", fontname=fx.FONT)
    assert b"(Adobe)" in _raw(bytes(doc.tobytes()))
    assert scan.find_raw_leaks(doc, adobe) == []
    stream = b"BI /W 1 /H 1 /BPC 8 /CS /G ID \x3c\x00 EI (Adobe) Tj <</MCID 0>> BDC"
    assert [v for _, _, v in scan.strings(stream, content=True)] == [b"Adobe"]


def test_structure_and_actual_text_are_removed() -> None:
    names = [MappingEntry(token="[PERSON_009]", original="Yamada Taro", type=T.PERSON)]
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Report by Yamada Taro", fontname="helv")
    xref = page.get_contents()[0]
    body = doc.xref_stream(xref)
    doc.update_stream(xref, b"/Span <</ActualText (Yamada Taro)>> BDC " + body + b" EMC")
    tree = doc.get_new_xref()
    doc.update_object(tree, "<< /Type /StructTreeRoot /K << /S /Figure /Alt (Yamada Taro) >> >>")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{tree} 0 R")
    data = bytes(doc.tobytes())
    masked = redact.mask_bytes(data, names, PdfConfig(), None).data
    with pymupdf.open(stream=masked, filetype="pdf") as out:
        assert out.xref_get_key(out.pdf_catalog(), "StructTreeRoot")[0] == "null"
    raw = _raw(masked)
    assert b"Yamada" not in raw and b"ActualText" not in raw


def test_raw_scan_reads_pdf_strings() -> None:
    from kakuremino.formats.pdf import scan

    found = [v for _, _, v in scan.strings(b"(a\\(b\\)) <feff5c71> (x(y)z) <<>> (\\101)")]
    assert found == [b"a(b)", b"\xfe\xff\x5c\x71", b"x(y)z", b"A"]
    assert scan.strip_keys(b"<</ActualText (x(y)) /MCID 0>>", (b"ActualText",)) == b"<< /MCID 0>>"


# --- 3周目のレビューの指摘


@pytest.mark.parametrize(
    ("media", "crop"),
    [((0, 0, 600, 800), (10, 10, 590, 790)), ((100, 100, 700, 900), None)],
)
def test_text_at_the_edges_stays_with_offset_boxes(
    media: tuple[int, ...], crop: tuple[int, ...] | None
) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.set_mediabox(pymupdf.Rect(media))
    if crop:
        page.set_cropbox(pymupdf.Rect(crop))
    page.insert_text((5, 15), "TOPLEFT", fontname="helv")
    page.insert_text((100, 200), f"{fx.REDACT_NAME}の件", fontname=fx.FONT)
    masked = redact.mask_bytes(bytes(doc.tobytes()), MAPPINGS, PdfConfig(), None).data
    assert "TOPLEFT" in _plain(masked) and "[PERSON_001]" in _plain(masked)


def test_latin_words_from_ocr_keep_their_spaces() -> None:
    tsv = "\t".join(["level", *"abcdefghijk"]) + "\n"
    for i, (word, left) in enumerate([("Contact", 0), ("Smith", 154), ("今日", 270)]):
        width = 140 if i == 0 else 102
        tsv += "\t".join(["5", "1", "1", "1", "1", str(i + 1), str(left), "0", str(width), "40"])
        tsv += f"\t95\t{word}\n"
    assert [ln.text for ln in ocr.parse_tsv(tsv)] == ["Contact Smith今日"]


def test_nested_alt_next_to_a_font_is_removed() -> None:
    names = [MappingEntry(token="[PERSON_009]", original="SECRETNAME", type=T.PERSON)]
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "hello", fontname="helv")
    res = doc.xref_get_key(page.xref, "Resources")[1].split()[0]
    font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    doc.update_object(
        int(res),
        f"<< /Font << /F9 {font} >> /Properties << /MC0 << /Alt (SECRETNAME) >> >> >>",
    )
    xref = page.get_contents()[0]
    doc.update_stream(xref, b"/Span /MC0 BDC " + doc.xref_stream(xref) + b" EMC")
    masked = redact.mask_bytes(bytes(doc.tobytes()), names, PdfConfig(), None).data
    assert b"SECRETNAME" not in _raw(masked)


# --- 4周目のレビューの指摘


def test_vertical_ocr_lines_are_vertical() -> None:
    from kakuremino.formats.pdf import extract
    from kakuremino.formats.pdf.backend import Page

    tall = OcrLine("縦の行", [(10.0, 0.0, 40.0, 30.0), (10.0, 30.0, 40.0, 60.0), (10, 60, 40, 90)])
    wide = OcrLine("横の行", [(0.0, 0.0, 30.0, 30.0), (30.0, 0.0, 60.0, 30.0), (60, 0, 90, 30)])
    page = extract.ocr_page(Page(width=595, height=842, blocks=[]), [tall, wide])
    assert [ln.vertical for b in page.blocks for ln in b.lines] == [True, False]


def test_free_part_ignores_the_next_line_and_leftovers() -> None:
    box = (100.0, 100.0, 160.0, 112.0)
    above = (90.0, 92.0, 102.0, 104.0)  # となりの行の文字（重なりが2割をこえる）
    before = (95.0, 100.0, 105.0, 112.0)  # 手前から始まる文字
    after = (130.0, 100.0, 142.0, 112.0)  # 前にずれてきた文字
    assert redact._free_part(box, (1, 0), [above, before]) == box
    assert redact._free_part(box, (1, 0), [above, before, after]) == (100, 100, 130, 112)


# --- スキャンに文字の層を重ねたPDF（#11）


def _searchable(offset: float = 0) -> bytes:
    """スキャンをまねた画像の上に、見えない文字の層を offset ポイント下にずらして重ねたPDF。"""
    doc = pymupdf.open()
    src = pymupdf.open()
    paper = src.new_page(width=fx.A4[0], height=fx.A4[1])
    page = doc.new_page(width=fx.A4[0], height=fx.A4[1])
    for i, line in enumerate(fx.SCAN_LINES):
        x, y = fx.SCAN_ORIGIN[0], fx.SCAN_ORIGIN[1] + i * fx.SCAN_STEP
        paper.insert_text((x, y), line, fontname=fx.FONT, fontsize=fx.SCAN_SIZE)
    page.insert_image(page.rect, pixmap=paper.get_pixmap(dpi=200))
    for i, line in enumerate(fx.SCAN_LINES):
        at = (fx.SCAN_ORIGIN[0], fx.SCAN_ORIGIN[1] + offset + i * fx.SCAN_STEP)
        page.insert_text(at, line, fontname=fx.FONT, fontsize=fx.SCAN_SIZE, render_mode=3)
    return bytes(doc.tobytes())


def _ink(data: bytes, index: int, box: tuple[float, float, float, float]) -> int:
    """マスク済みPDFのページの画像の、box（ポイント）の中の黒い点の数。"""
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        page = doc[index]
        images = page.get_images()
        assert len(images) == 1
        gray = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.Pixmap(doc, images[0][0]))
    samples, width = bytes(gray.samples), gray.width
    x0, y0, x1, y1 = box
    return sum(
        1
        for y in range(int(y0 * PX), int(y1 * PX))
        for x in range(int(x0 * PX), int(x1 * PX))
        if samples[y * width + x] < 128
    )


SIZE = fx.SCAN_SIZE
BASE = fx.SCAN_ORIGIN[1]
NAME_BOX = (72 + 4 * SIZE, BASE - SIZE, 72 + 8 * SIZE, BASE + 2)  # 画像の「山田太郎」
KEEP_BOX = (72, BASE - SIZE, 72 + 2 * SIZE, BASE + 2)  # 画像の「担当」


def test_offset_text_layer_is_painted_with_ocr() -> None:
    data = _searchable(offset=60)
    choice, engine = _fake()
    read = read_document("s.pdf", data, PdfConfig(), choice)
    # 検出には文字の層を使う（OCR の文字は加えないので、同じ語が2回出ない）
    assert read.text.count(fx.REDACT_NAME) == 1
    assert engine.calls == 0
    masked = redact.mask_bytes(data, MAPPINGS, PdfConfig(), choice, read.text)
    assert engine.calls == 1
    assert any("文字の層を重ねたPDF" in n and "作りなおしました" in n for n in masked.notices)
    assert not any("画像の中の文字" in n for n in masked.notices)
    with pymupdf.open(stream=masked.data, filetype="pdf") as doc:
        shown = doc[0].get_text()
    # 文字の層は残らず、トークンだけになる
    assert fx.REDACT_NAME not in shown and "担当者" not in shown
    assert "[PERSON_001]" in shown and "[ORG_001]" in shown
    # 画像の「山田太郎」は、文字の層がずれていても白くなる
    assert _ink(masked.data, 0, NAME_BOX) == 0
    assert _ink(masked.data, 0, KEEP_BOX) > 100


class NoWords(FakeOcr):
    def read(self, png: bytes) -> list[OcrLine]:
        self.calls += 1
        return []


def test_text_layer_places_are_painted_when_ocr_misses() -> None:
    data = _searchable()
    masked = redact.mask_bytes(data, MAPPINGS, PdfConfig(), OcrChoice(NoWords()))
    assert _ink(masked.data, 0, NAME_BOX) == 0
    assert _ink(masked.data, 0, KEEP_BOX) > 100
    with pymupdf.open(stream=masked.data, filetype="pdf") as doc:
        assert doc[0].get_text().count("[PERSON_001]") == 1


def test_token_is_written_once_when_layer_and_ocr_agree() -> None:
    choice, _ = _fake()
    masked = redact.mask_bytes(_searchable(), MAPPINGS, PdfConfig(), choice)
    with pymupdf.open(stream=masked.data, filetype="pdf") as doc:
        shown = doc[0].get_text()
    assert shown.count("[PERSON_001]") == 1 and shown.count("[ORG_001]") == 1


@pytest.mark.parametrize(
    ("choice", "message"),
    [
        (None, "OCR を使っていません"),
        (OcrChoice(None, "理由"), "理由"),
        (OcrChoice(BrokenOcr()), "時間内に終わりません"),
    ],
)
def test_searchable_page_needs_ocr_for_pdf(choice: OcrChoice | None, message: str) -> None:
    with pytest.raises(FormatError, match="文字の層を重ねたページ") as e:
        redact.mask_bytes(_searchable(), MAPPINGS, PdfConfig(), choice)
    assert message in str(e.value)


def test_searchable_page_needs_ocr_with_locations() -> None:
    class Vision(FakeOcr):
        name = "vision"
        locates = False

    engine = Vision()
    with pytest.raises(FormatError, match=r"文字の層を重ねたページ.*ビジョンモデル"):
        redact.mask_bytes(_searchable(), MAPPINGS, PdfConfig(), OcrChoice(engine))
    assert engine.calls == 0


def test_searchable_and_scanned_pages_together() -> None:
    doc = pymupdf.open(stream=fx.scanned_text(), filetype="pdf")
    doc.insert_pdf(pymupdf.open(stream=_searchable(offset=60), filetype="pdf"))
    data = bytes(doc.tobytes())
    choice, _ = _fake()
    read = read_document("s.pdf", data, PdfConfig(), choice)
    masked = redact.mask_bytes(data, MAPPINGS, PdfConfig(), choice, read.text)
    assert any("2ページはスキャンした画像" in n for n in masked.notices)
    assert any("3ページは、スキャンした画像に文字の層" in n for n in masked.notices)
    for index in (1, 2):
        assert _ink(masked.data, index, NAME_BOX) == 0
    assert "1ページ目は文字のあるページです。" in _plain(masked.data)


def test_text_page_with_a_small_image_keeps_its_text() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), f"{fx.REDACT_NAME}の写真", fontname=fx.FONT, fontsize=11)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.clear_with(120)
    page.insert_image(pymupdf.Rect(72, 200, 372, 500), pixmap=pix)
    masked = redact.mask_bytes(bytes(doc.tobytes()), MAPPINGS, PdfConfig(), None)
    # OCR がなくても作れ、文字は文字のまま残る
    assert "の写真" in _plain(masked.data) and "[PERSON_001]" in _plain(masked.data)
    assert not any("文字の層" in n for n in masked.notices)


@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract がない")
def test_tesseract_masks_an_offset_text_layer() -> None:
    config = Config()
    choice = choose(config)
    assert choice.engine is not None
    data = _searchable(offset=60)
    read = read_document("s.pdf", data, config.pdf, choice)
    masked = redact.mask_bytes(data, MAPPINGS, config.pdf, choice, read.text)
    # マスク済みのページを、もう一度 OCR しても元の語は出てこない
    with pymupdf.open(stream=masked.data, filetype="pdf") as out:
        png = out[0].get_pixmap(dpi=OCR_DPI).tobytes("png")
    again = "\n".join(ln.text for ln in choice.engine.read(png))
    assert fx.REDACT_NAME not in again and fx.REDACT_ORG not in again
    assert "担当" in again


# --- #11 の1周目のレビューの指摘


def test_forms_on_searchable_pages_are_not_drawn_into_the_image() -> None:
    doc = pymupdf.open(stream=_searchable(), filetype="pdf")
    widget = pymupdf.Widget()
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_name = "name"
    widget.field_value = fx.REDACT_NAME
    widget.rect = pymupdf.Rect(72, 500, 272, 530)
    doc[0].add_widget(widget)
    doc[0].add_freetext_annot(pymupdf.Rect(72, 600, 272, 630), "memo", fontsize=20)
    data = bytes(doc.tobytes())
    with pymupdf.open(stream=data, filetype="pdf") as check:
        drawn = pymupdf.Pixmap(pymupdf.csGRAY, check[0].get_pixmap(dpi=OCR_DPI))
    row = int(505 * PX) * drawn.width
    assert any(v < 128 for v in bytes(drawn.samples)[row : row + drawn.width * 60])
    choice, _ = _fake()
    masked = redact.mask_bytes(data, MAPPINGS, PdfConfig(), choice)
    # フォームの値・注釈は、画像に描かずに消す
    assert _ink(masked.data, 0, (72, 500, 272, 530)) == 0
    assert _ink(masked.data, 0, (72, 600, 272, 630)) == 0


def test_words_the_text_layer_misses_stop_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    # 文字の層で語を見つけられないと、画像のその場所を塗れないので、ファイルを作らない
    monkeypatch.setattr(redact, "_marks", lambda *a: [])
    choice, _ = _fake()
    with pytest.raises(LeakError):
        redact.mask_bytes(_searchable(), MAPPINGS, PdfConfig(), choice)


def _image_page(text: str, **kwargs: object) -> pymupdf.Document:
    """ページ全体に画像をしき、文字を書いたPDF。"""
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False)
    pix.clear_with(230)
    page.insert_image(page.rect, pixmap=pix)
    page.insert_text((72, 100), text, fontname=fx.FONT, **kwargs)  # type: ignore[arg-type]
    return doc


def test_background_image_with_visible_text_stays_a_text_page() -> None:
    doc = _image_page(f"{fx.REDACT_NAME}の件です。" * 3)
    masked = redact.mask_bytes(bytes(doc.tobytes()), MAPPINGS, PdfConfig(), None)
    plain = _plain(masked.data)
    assert "の件です。" in plain and "[PERSON_001]" in plain and fx.REDACT_NAME not in plain
    # 画像がページの大半をおおうので、画像の文字を確かめるよう知らせる
    assert any("画像がページの大半" in n for n in masked.notices)
    assert not any("文字の層とOCR" in n or "画像の中の文字" in n for n in masked.notices)


def _hidden(data: bytes) -> tuple[int, list[int]]:
    from kakuremino.formats.pdf.pymupdf_backend import PyMuPdfBackend

    content = PyMuPdfBackend().read(data)
    return content.pages[0].hidden_chars, extract.searchable_pages(content, PdfConfig())


def test_hidden_text_is_counted() -> None:
    text = f"{fx.REDACT_NAME}の件です。" * 3  # 空白のない27文字
    assert _hidden(bytes(_image_page(text).tobytes())) == (0, [])
    assert _hidden(bytes(_image_page(text, render_mode=3).tobytes())) == (27, [0])
    assert _hidden(bytes(_image_page(text, fill_opacity=0).tobytes())) == (27, [0])
    # 文字のあとに描いた画像の下にある文字
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), text, fontname=fx.FONT)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False)
    pix.clear_with(230)
    page.insert_image(page.rect, pixmap=pix, keep_proportion=False)
    assert _hidden(bytes(doc.tobytes())) == (27, [0])


# --- #11 の2周目のレビューの指摘


def test_text_under_a_transparent_image_is_not_hidden() -> None:
    text = f"{fx.REDACT_NAME}の件です。" * 3
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), text, fontname=fx.FONT)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), True)  # すかし
    pix.clear_with(120)
    page.insert_image(page.rect, pixmap=pix, keep_proportion=False)
    assert _hidden(bytes(doc.tobytes())) == (0, [])
    masked = redact.mask_bytes(bytes(doc.tobytes()), MAPPINGS, PdfConfig(), None)
    assert "[PERSON_001]" in _plain(masked.data)
    # ほとんど透明な文字は、見えない文字とみなす
    assert _hidden(bytes(_image_page(text, fill_opacity=0.01).tobytes())) == (27, [0])


def test_hidden_chars_errors_do_not_stop_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: pymupdf.Page) -> list[object]:
        raise RuntimeError("x")

    monkeypatch.setattr(pymupdf.Page, "get_texttrace", broken)
    assert _hidden(bytes(_image_page("文字", render_mode=3).tobytes())) == (0, [])


def test_leak_check_keeps_page_order(monkeypatch: pytest.MonkeyPatch) -> None:
    # 文字の層を重ねたページ（1・3ページ）の写しは、元のページの順番のまま調べる
    data = _searchable()
    doc = pymupdf.open(stream=data, filetype="pdf")
    middle = doc.new_page(width=fx.A4[0], height=fx.A4[1])
    middle.insert_text((72, 100), "あいだのページです。", fontname=fx.FONT)
    doc.insert_pdf(pymupdf.open(stream=data, filetype="pdf"))
    seen: list[str] = []
    real = extract.extract_bytes

    def spy(data: bytes, config: PdfConfig) -> object:
        doc = real(data, config)
        seen.append(doc.text)
        return doc

    monkeypatch.setattr(extract, "extract_bytes", spy)
    choice, _ = _fake()
    redact.mask_bytes(bytes(doc.tobytes()), MAPPINGS, PdfConfig(), choice)
    assert len(seen) == 1
    first, middle_at, last = (seen[0].find(w) for w in ("<!-- page 1", "あいだの", "<!-- page 3"))
    assert -1 < first < middle_at < last
    assert "[PERSON_001]" in seen[0] and fx.REDACT_NAME not in seen[0]


# --- #11 の3周目のレビューの指摘


def test_large_inline_image_gets_the_notice() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), f"{fx.REDACT_NAME}の件です。" * 3, fontname=fx.FONT)
    xref = page.get_contents()[0]
    inline = b"q 612 0 0 792 0 0 cm BI /W 1 /H 1 /BPC 8 /CS /G ID \xe0 EI Q\n"
    doc.update_stream(xref, inline + doc.xref_stream(xref))
    data = bytes(doc.tobytes())
    with pymupdf.open(stream=data, filetype="pdf") as check:
        assert check[0].get_images() == []  # インライン画像は get_images に出ない
    masked = redact.mask_bytes(data, MAPPINGS, PdfConfig(), None)
    assert "[PERSON_001]" in _plain(masked.data)
    assert any("画像がページの大半" in n for n in masked.notices)
