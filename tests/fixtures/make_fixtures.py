"""テスト用の合成PDFを作る。実データは使わない（実装計画 §15）。

テストの中から呼ぶほか、`uv run python -m tests.fixtures.make_fixtures 出力先` で
ファイルとして書き出して、目で確かめることもできる。
"""

import sys
from pathlib import Path

import pymupdf

FONT = "japan"  # PyMuPDF に組み込みの日本語フォント
A4 = (595, 842)

ONE_COLUMN = [
    "お見積書のご送付",
    "株式会社テスト商事　営業部　山田太郎様",
    "平素より大変お世話になっております。",
    "下記のとおりお見積りいたします。",
]
LEFT_COLUMN = ["左の段の一つめの段落です。", "左の段の二つめの段落です。"]
RIGHT_COLUMN = ["右の段の一つめの段落です。", "右の段の二つめの段落です。"]
TABLE = [["氏名", "金額"], ["山田太郎", "1,000円"], ["佐藤花子", "2,000円"]]
VERTICAL = ["一行目の縦書き", "二行目の縦書き"]
HEADER = "株式会社テスト商事　社外秘"
META_AUTHOR = "鈴木一郎"


def _paragraph(page: pymupdf.Page, x: float, y: float, lines: list[str]) -> None:
    """複数行の段落（同じブロックになるよう、行の間を詰める）。"""
    for i, line in enumerate(lines):
        page.insert_text((x, y + i * 14), line, fontname=FONT, fontsize=11)


def _header_footer(page: pymupdf.Page, number: int) -> None:
    page.insert_text((72, 40), HEADER, fontname=FONT, fontsize=9)
    page.insert_text((290, 810), f"- {number} -", fontname=FONT, fontsize=9)


def one_column() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    for i, line in enumerate(ONE_COLUMN):
        page.insert_text((72, 120 + i * 40), line, fontname=FONT, fontsize=11)
    return bytes(doc.tobytes())


def two_columns() -> bytes:
    """タイトルが全幅、その下が2段組み。各段は2行ずつの段落。"""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text((72, 100), "2段組みの資料のタイトルをここに書きます（全幅）", fontname=FONT)
    for i, text in enumerate(LEFT_COLUMN):
        _paragraph(page, 60, 160 + i * 80, [text, "（左の続き）"])
    for i, text in enumerate(RIGHT_COLUMN):
        _paragraph(page, 320, 160 + i * 80, [text, "（右の続き）"])
    return bytes(doc.tobytes())


def _draw_table(page: pymupdf.Page, top: float = 300) -> None:
    for r, row in enumerate(TABLE):
        for c, value in enumerate(row):
            rect = pymupdf.Rect(72 + c * 120, top + r * 20, 72 + (c + 1) * 120, top + (r + 1) * 20)
            page.draw_rect(rect, color=(0, 0, 0), width=0.5)
            page.insert_text((rect.x0 + 4, rect.y1 - 6), value, fontname=FONT, fontsize=10)


def with_table() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text((72, 80), "表の前の文章", fontname=FONT, fontsize=11)
    _draw_table(page, top=100)
    page.insert_text((72, 200), "表の後の文章", fontname=FONT, fontsize=11)
    return bytes(doc.tobytes())


def rotated_table(
    rotation: int,
    crop: tuple[float, float, float, float] | None = None,
    mediabox: str | None = None,
) -> bytes:
    """回転（/Rotate）・CropBox・原点のずれた MediaBox のあるページに、表と本文を置く。

    mediabox は PDF の配列の書きかた（例 "[36 36 631 878]"）。
    """
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text((72, 200), "表の前の文章", fontname=FONT, fontsize=11)
    _draw_table(page)
    page.insert_text((72, 400), "表の後の文章", fontname=FONT, fontsize=11)
    if mediabox:
        doc.xref_set_key(page.xref, "MediaBox", mediabox)
        page = doc[0]
    if crop:
        page.set_cropbox(pymupdf.Rect(*crop))
    page.set_rotation(rotation)
    return bytes(doc.tobytes())


def landscape_slides() -> bytes:
    """横向きのスライドを、縦長のページ＋回転で保存したもの。各ページの下にページ番号。

    文字は、回転したページの上で正立して見えるように書く。
    """
    doc = pymupdf.open()
    for n in range(1, 3):
        page = doc.new_page(width=A4[0], height=A4[1])
        page.set_rotation(90)

        def put(x: float, y: float, text: str, size: float, page: pymupdf.Page = page) -> None:
            # 見た目の座標（横842×縦595）を、回転前の座標にもどして書く
            point = pymupdf.Point(x, y) * page.derotation_matrix
            page.insert_text(point, text, fontname=FONT, fontsize=size, rotate=90)

        put(72, 100, f"スライド{n}のタイトル", 20)
        put(72, 470, "下のほうの本文", 11)
        put(800, 580, str(n), 9)
    return bytes(doc.tobytes())


def sideways_table() -> bytes:
    """縦長のページの本文の中に、反時計回りに90度回した表を置く（ページの回転はなし）。"""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    for i in range(6):
        page.insert_text((72, 80 + i * 16), f"本文の{i}行目です。", fontname=FONT, fontsize=11)
    for r, row in enumerate(TABLE):
        for c, value in enumerate(row):
            # 回した表：行は左から右へ、列は下から上へ並ぶ
            rect = pymupdf.Rect(
                100 + r * 20, 600 - (c + 1) * 120, 100 + (r + 1) * 20, 600 - c * 120
            )
            page.draw_rect(rect, color=(0, 0, 0), width=0.5)
            page.insert_text(
                (rect.x1 - 6, rect.y1 - 4), value, fontname=FONT, fontsize=10, rotate=90
            )
    return bytes(doc.tobytes())


def vertical() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    # 縦書きは右の行から。rotate=270 で上から下へ文字が並ぶ
    for i, line in enumerate(VERTICAL):
        page.insert_text((400 - i * 20, 100), line, fontname=FONT, fontsize=14, rotate=270)
    return bytes(doc.tobytes())


def multi_page() -> bytes:
    """3ページ。どのページにも同じヘッダーとページ番号がある。"""
    doc = pymupdf.open()
    for n in range(1, 4):
        page = doc.new_page(width=A4[0], height=A4[1])
        _header_footer(page, n)
        page.insert_text((72, 200), f"{n}ページ目の本文です。", fontname=FONT, fontsize=11)
    return bytes(doc.tobytes())


def with_extras() -> bytes:
    """メタデータ・注釈・しおり・フォームに、本文にない人名を入れる。"""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text((72, 100), "本文には名前がありません。", fontname=FONT, fontsize=11)
    doc.set_metadata({"author": META_AUTHOR, "title": "高橋次郎さんの評価", "keywords": "人事"})
    page.add_text_annot((300, 300), "伊藤三郎さんに確認する")
    doc.set_toc([[1, "渡辺四郎の件", 1]])
    widget = pymupdf.Widget()
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_name = "name"
    widget.field_value = "中村五郎"
    widget.rect = pymupdf.Rect(72, 400, 272, 420)
    page.add_widget(widget)
    doc.embfile_add("memo.txt", b"attached")
    return bytes(doc.tobytes())


def scanned() -> bytes:
    """1ページ目はふつうの文章、2ページ目は全面が画像（文字なし）。"""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text((72, 100), "1ページ目は文字のあるページです。", fontname=FONT, fontsize=11)
    image = doc.new_page(width=A4[0], height=A4[1])
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False)
    pix.clear_with(230)
    image.insert_image(image.rect, pixmap=pix, keep_proportion=False)
    return bytes(doc.tobytes())


# マスク済みPDFのテスト用（フェーズ5）
REDACT_NAME = "山田太郎"
REDACT_EMAIL = "taro@example.com"
REDACT_ORG = "株式会社テスト"
SCAN_LINES = ["担当者は山田太郎です。", "株式会社テストの見積書"]
SCAN_ORIGIN = (72, 100)  # 1行目の文字の基準点（ポイント）
SCAN_SIZE = 14
SCAN_STEP = 30


def to_redact() -> bytes:
    """本文・回転したページ・縦書き・本文以外の情報に、かくす語を入れる。"""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text(
        (72, 100), f"担当は{REDACT_NAME}さんです。連絡先 {REDACT_EMAIL}", fontname=FONT, fontsize=11
    )
    page.insert_text((72, 120), f"{REDACT_ORG}の見積書です。", fontname=FONT, fontsize=11)
    # 行の切れ目をまたぐ語
    page.insert_text((480, 140), "宛先は山田", fontname=FONT, fontsize=11)
    page.insert_text((72, 154), "太郎さんです。", fontname=FONT, fontsize=11)
    page.add_text_annot((300, 300), f"{REDACT_NAME}に確認")
    page.insert_link(
        {"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 90, 300, 102), "uri": "mailto:x@y"}
    )
    widget = pymupdf.Widget()
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_name = "name"
    widget.field_value = REDACT_NAME
    widget.rect = pymupdf.Rect(72, 400, 272, 420)
    page.add_widget(widget)
    rotated = doc.new_page(width=A4[0], height=A4[1])
    rotated.insert_text(
        (72, 100), f"回転したページの{REDACT_NAME}です。", fontname=FONT, fontsize=11
    )
    rotated.set_rotation(90)
    vertical = doc.new_page(width=A4[0], height=A4[1])
    vertical.insert_text(
        (400, 100), f"縦書きの{REDACT_NAME}です", fontname=FONT, fontsize=14, rotate=270
    )
    doc.set_metadata({"author": REDACT_NAME, "title": REDACT_ORG})
    doc.set_toc([[1, f"{REDACT_NAME}の件", 1]])
    doc.embfile_add("memo.txt", REDACT_NAME.encode())
    return bytes(doc.tobytes())


def scanned_text(lines: list[str] | None = None) -> bytes:
    """1ページ目はふつうの文章、2ページ目は文字を描いた画像（スキャンをまねたもの）。

    画像に描く行は lines（省くと SCAN_LINES）。"""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text((72, 100), "1ページ目は文字のあるページです。", fontname=FONT, fontsize=11)
    src = pymupdf.open()
    paper = src.new_page(width=A4[0], height=A4[1])
    for i, line in enumerate(SCAN_LINES if lines is None else lines):
        point = (SCAN_ORIGIN[0], SCAN_ORIGIN[1] + i * SCAN_STEP)
        paper.insert_text(point, line, fontname=FONT, fontsize=SCAN_SIZE)
    image = doc.new_page(width=A4[0], height=A4[1])
    image.insert_image(image.rect, pixmap=paper.get_pixmap(dpi=200))
    return bytes(doc.tobytes())


ALL = {
    "one_column": one_column,
    "two_columns": two_columns,
    "with_table": with_table,
    "rotated_table": lambda: rotated_table(90, (30, 50, 500, 700)),
    "landscape_slides": landscape_slides,
    "sideways_table": sideways_table,
    "vertical": vertical,
    "multi_page": multi_page,
    "with_extras": with_extras,
    "scanned": scanned,
    "to_redact": to_redact,
    "scanned_text": scanned_text,
}


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, make in ALL.items():
        (out / f"{name}.pdf").write_bytes(make())


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "fixtures_out"))
