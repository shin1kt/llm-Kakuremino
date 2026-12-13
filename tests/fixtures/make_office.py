"""テスト用の合成 Office ファイル（docx / xlsx / pptx）を作る。実データは使わない。

語句が書式の単位（run）に分かれたもの、表、ヘッダー・フッター、コメント、テキストボックス、
変更履歴、文書のプロパティなどを、意図的に入れる。

    uv run python -m tests.fixtures.make_office 出力先
"""

import io
import re
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from docx.shared import RGBColor
from docx.text.paragraph import Paragraph
from lxml import etree
from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.comments import Comment
from openpyxl.worksheet.table import Table
from pptx import Presentation
from pptx.util import Inches

PERSON = "山田太郎"
AUTHOR = "鈴木一郎"
ORG = "株式会社テスト"
TEXTBOX = "高橋次郎"
DELETED = "伊藤三郎"
REVIEWER = "渡辺四郎"
EMAIL = "taro@example.com"
PHONE = "03-1234-5678"
NOTE = "中村五郎"
AMOUNT = "1500000"
RED = RGBColor(0xFF, 0x00, 0x00)


def patch(data: bytes, name: str, change: Callable[[str], str]) -> bytes:
    """zip の中の1つの部品の文字を書きかえる。"""
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for info in src.infolist():
            body = src.read(info)
            if info.filename == name:
                body = change(body.decode()).encode()
            out.writestr(info, body)
    return buf.getvalue()


def _set_company(data: bytes, company: str) -> bytes:
    def change(xml: str) -> str:
        if "<Company>" in xml:
            return re.sub(r"<Company>.*?</Company>", f"<Company>{company}</Company>", xml)
        return xml.replace("</Properties>", f"<Company>{company}</Company></Properties>")

    return patch(data, "docProps/app.xml", change)


def _add_hyperlink(paragraph: Paragraph, url: str, text: str) -> None:
    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = etree.SubElement(paragraph._p, qn("w:hyperlink"))
    link.set(qn("r:id"), r_id)
    run = etree.SubElement(link, qn("w:r"))
    etree.SubElement(run, qn("w:t")).text = text


_TEXTBOX = (
    '<w:p><w:r><mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/'
    'markup-compatibility/2006"><mc:Choice Requires="wps"><w:drawing><wps:txbx xmlns:wps="'
    'http://schemas.microsoft.com/office/word/2010/wordprocessingShape"><w:txbxContent>'
    "<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:txbxContent></wps:txbx></w:drawing>"
    '</mc:Choice><mc:Fallback><w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml">'
    "<v:textbox><w:txbxContent><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:txbxContent>"
    "</v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r></w:p>"
)
_DELETION = (
    '<w:p><w:r><w:t xml:space="preserve">削除前の担当：</w:t></w:r>'
    '<w:del w:id="90" w:author="{author}" w:date="2024-01-01T00:00:00Z">'
    "<w:r><w:delText>{text}</w:delText></w:r></w:del></w:p>"
)


def docx_file(*, textbox: bool = True, tracked: bool = False) -> bytes:
    doc = Document()
    doc.core_properties.author = AUTHOR
    doc.core_properties.last_modified_by = AUTHOR
    doc.core_properties.title = f"{ORG} 提案書"
    p = doc.add_paragraph("担当は")
    bold = p.add_run(PERSON[:2])
    bold.bold = True
    red = p.add_run(PERSON[2:])
    red.font.color.rgb = RED
    p.add_run("です。連絡先は ")
    _add_hyperlink(p, f"mailto:{EMAIL}", EMAIL)
    p.add_run(" です。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "氏名"
    table.cell(0, 1).text = "電話"
    table.cell(1, 0).text = PERSON
    table.cell(1, 1).text = PHONE
    note = doc.add_paragraph("確認者は")
    doc.add_comment(
        note.add_run(AUTHOR), text=f"{PERSON}さんに確認", author=REVIEWER, initials="WS"
    )
    section = doc.sections[0]
    section.header.paragraphs[0].text = f"{ORG} 社外秘"
    section.footer.paragraphs[0].text = f"TEL {PHONE}"
    buf = io.BytesIO()
    doc.save(buf)
    data = _set_company(buf.getvalue(), ORG)
    extra = ""
    if textbox:
        extra += _TEXTBOX.format(text=TEXTBOX)
    if tracked:
        extra += _DELETION.format(author=REVIEWER, text=DELETED)
    if extra:
        data = patch(
            data, "word/document.xml", lambda x: x.replace("<w:sectPr", extra + "<w:sectPr", 1)
        )
    return data


def docx_paragraphs(*texts: str) -> bytes:
    doc = Document()
    for text in texts:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def xlsx_file() -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = PERSON
    ws["A1"] = "担当"
    parts: list[str | TextBlock] = [TextBlock(InlineFont(b=True), PERSON[:2]), PERSON[2:]]
    ws["B1"] = CellRichText(parts)
    ws["A2"] = int(AMOUNT)
    ws["B2"] = "=A2*2"
    ws["C2"] = f'="{ORG}"&B1'
    ws["B1"].comment = Comment(f"{AUTHOR}が確認", AUTHOR)
    assert ws.oddHeader is not None
    ws.oddHeader.center.text = ORG
    data_sheet = wb.create_sheet("名簿")
    data_sheet.append(["番号", PERSON])
    data_sheet.append([1, "東京"])
    data_sheet.add_table(Table(displayName="Members", ref="A1:B2"))
    total = wb.create_sheet("集計")
    total["A1"] = f"='{PERSON}'!A2"
    total["A2"] = f"=SUM({PERSON}!A2:A3)"
    wb.properties.creator = AUTHOR
    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    # ふりがな（rPh）と、セル内の文字列（inlineStr）。openpyxl では書けないので直接入れる
    data = patch(
        data,
        "xl/sharedStrings.xml",
        lambda x: x.replace(
            "<si><t>番号</t></si>",
            '<si><t>番号</t><rPh sb="0" eb="2"><t>ヤマダタロウ</t></rPh></si>',
        ),
    )
    return patch(
        data,
        "xl/worksheets/sheet1.xml",
        lambda x: x.replace(
            "</row>", f'<c r="D1" t="inlineStr"><is><t>{TEXTBOX}</t></is></c></row>', 1
        ),
    )


def pptx_file() -> bytes:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    title = slide.shapes.title
    assert title is not None
    title.text = f"{ORG} 提案"
    para = slide.shapes.add_textbox(
        Inches(1), Inches(2), Inches(4), Inches(1)
    ).text_frame.paragraphs[0]
    first = para.add_run()
    first.text = "担当: " + PERSON[:1]
    first.font.bold = True
    second = para.add_run()
    second.text = PERSON[1:]
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "氏名"
    table.cell(0, 1).text = "電話"
    table.cell(1, 0).text = AUTHOR
    table.cell(1, 1).text = PHONE
    group = slide.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(5), Inches(5), Inches(2), Inches(1)).text_frame.text = TEXTBOX
    notes = slide.notes_slide.notes_text_frame
    assert notes is not None
    notes.text = f"{NOTE}さんに説明する"
    prs.core_properties.author = AUTHOR
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


ALL: dict[str, Callable[[], bytes]] = {
    "split_runs.docx": lambda: docx_file(tracked=True),
    "book.xlsx": xlsx_file,
    "slides.pptx": pptx_file,
}


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, make in ALL.items():
        (out / name).write_bytes(make())


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "fixtures_out"))
