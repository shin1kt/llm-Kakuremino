import io
import re
import zipfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

import pytest
from docx import Document
from lxml import etree
from openpyxl import load_workbook
from pptx import Presentation

from kakuremino.formats import read_document
from kakuremino.formats.base import FormatError
from kakuremino.formats.office import LeakError, extract_bytes, mask_bytes, restore_bytes
from kakuremino.formats.office.package import BROKEN, ENCRYPTED
from kakuremino.formats.office.pieces import Masker, Piece, Slot, coded_piece
from kakuremino.formats.office.xlsx import HEADER_CODE
from kakuremino.models import EntityType, MappingEntry
from tests.fixtures import make_office as fx

T = EntityType
MAPPINGS = [
    MappingEntry(token="[PERSON_001]", original=fx.PERSON, type=T.PERSON),
    MappingEntry(token="[PERSON_002]", original=fx.AUTHOR, type=T.PERSON),
    MappingEntry(token="[PERSON_003]", original=fx.TEXTBOX, type=T.PERSON),
    MappingEntry(token="[PERSON_004]", original=fx.REVIEWER, type=T.PERSON),
    MappingEntry(token="[PERSON_005]", original=fx.NOTE, type=T.PERSON),
    MappingEntry(token="[ORG_001]", original=fx.ORG, type=T.ORG),
    MappingEntry(token="[EMAIL_001]", original=fx.EMAIL, type=T.EMAIL),
    MappingEntry(token="[PHONE_001]", original=fx.PHONE, type=T.PHONE),
    MappingEntry(token="[AMOUNT_001]", original=fx.AMOUNT, type=T.AMOUNT),
]
SECRETS = [m.original for m in MAPPINGS]


def _piece(*texts: str | None, fixed: dict[int, str] | None = None) -> tuple[Piece, list[Slot]]:
    slots = []
    for i, text in enumerate(texts):
        el = etree.Element("t")
        el.text = text
        slots.append(Slot(el, fixed=(fixed or {}).get(i)))
    return Piece(slots), slots


def _texts(slots: list[Slot]) -> list[str]:
    return [s.text for s in slots]


# --- run の分断（完了条件：分断された語句を正しく置換できる）


def test_edit_across_runs_goes_to_first_run() -> None:
    piece, slots = _piece("担当は山", "田太", "郎です")
    piece.apply([(3, 7, "[P]")])
    assert _texts(slots) == ["担当は[P]", "", "です"]


def test_fixed_slots_are_kept() -> None:
    piece, slots = _piece("山田", "\t", "太郎", fixed={1: "\t"})
    piece.apply([(0, 5, "[P]")])
    assert _texts(slots) == ["[P]", "\t", ""]


def test_edit_starting_in_fixed_slot_uses_next_run() -> None:
    piece, slots = _piece("a", "\n", "山田", fixed={1: "\n"})
    piece.apply([(1, 4, "[P]")])
    assert _texts(slots) == ["a", "\n", "[P]"]


def test_several_edits_in_one_piece() -> None:
    piece, slots = _piece("山田と", "鈴木", "と山田")
    piece.apply([(0, 2, "[A]"), (3, 5, "[B]"), (6, 8, "[A]")])
    assert "".join(_texts(slots)) == "[A]と[B]と[A]"


def test_longer_word_wins() -> None:
    masker = Masker(
        [
            MappingEntry(token="[P1]", original="山田", type=T.PERSON),
            MappingEntry(token="[P2]", original="山田太郎", type=T.PERSON),
        ]
    )
    piece, slots = _piece("山田太郎と山田")
    piece.apply(masker.edits(piece.text))
    assert slots[0].text == "[P2]と[P1]"


def test_variants_and_width_differences_are_masked() -> None:
    masker = Masker(
        [MappingEntry(token="[P]", original="ABC商事", type=T.ORG, variants=["ABC 商事"])]
    )
    piece, slots = _piece("ＡＢＣ商事とABC 商事")
    piece.apply(masker.edits(piece.text))
    assert slots[0].text == "[P]と[P]"


def test_header_codes_are_not_part_of_words() -> None:
    el = etree.Element("oddHeader")
    el.text = '&L&"Arial,Bold"Yamada Taro&RPage &P'
    piece = coded_piece(el, HEADER_CODE)
    masker = Masker([MappingEntry(token="[P]", original="Yamada Taro", type=T.PERSON)])
    piece.apply(masker.edits(piece.text))
    assert el.text == '&L&"Arial,Bold"[P]&RPage &P'


# --- Word


def test_docx_text() -> None:
    doc = extract_bytes("a.docx", fx.docx_file(tracked=True))
    body = doc.body
    assert f"担当は{fx.PERSON}です。" in body
    assert f"| {fx.PERSON} | {fx.PHONE} |" in body
    assert body.count(fx.TEXTBOX) == 1  # 新旧2つの形式のテキストボックスを1回だけ
    assert f"{fx.ORG} 社外秘" in body
    extras = "\n".join(doc.extras)
    for word in (fx.AUTHOR, fx.REVIEWER, f"{fx.PERSON}さんに確認", f"mailto:{fx.EMAIL}"):
        assert word in extras
    assert fx.DELETED not in doc.text
    assert any("変更履歴" in n for n in doc.notices)


def test_docx_mask_keeps_formatting() -> None:
    masked = mask_bytes("a.docx", fx.docx_file(), MAPPINGS).data
    text = extract_bytes("a.docx", masked).text
    for secret in SECRETS:
        assert secret not in text
    doc = Document(io.BytesIO(masked))
    runs = doc.paragraphs[0].runs
    assert runs[1].text == "[PERSON_001]" and runs[1].bold
    assert runs[2].font.color.rgb == fx.RED
    assert len(doc.tables[0].rows) == 2 and len(doc.tables[0].columns) == 2
    assert doc.tables[0].cell(1, 1).text == "[PHONE_001]"
    assert doc.core_properties.author == ""
    assert doc.core_properties.last_modified_by == ""
    raw = _all_xml(masked)
    assert 'w:initials=""' in raw
    assert "mailto:[EMAIL_001]" in raw
    assert "<Company></Company>" in raw or "<Company/>" in raw


def test_docx_round_trip() -> None:
    original = fx.docx_file()
    masked = mask_bytes("a.docx", original, MAPPINGS).data
    restored, report = restore_bytes("a.docx", masked, MAPPINGS)
    assert extract_bytes("a.docx", restored).body == extract_bytes("a.docx", original).body
    assert report.restored > 0 and not report.unknown
    doc = Document(io.BytesIO(restored))
    assert doc.paragraphs[0].runs[1].bold
    assert doc.paragraphs[0].runs[2].font.color.rgb == fx.RED
    assert doc.tables[0].cell(1, 0).text == fx.PERSON


def test_docx_deleted_text_stays_with_notice() -> None:
    masked = mask_bytes("a.docx", fx.docx_file(tracked=True), MAPPINGS)
    assert fx.REVIEWER not in _all_xml(masked.data)  # 変更履歴の作成者は消える
    assert fx.DELETED in _all_xml(masked.data)  # 削除した文字は残る（注意を出す）


def test_word_across_paragraphs_is_a_leak() -> None:
    data = fx.docx_paragraphs("担当 山田", "太郎 です")
    with pytest.raises(LeakError) as e:
        mask_bytes("a.docx", data, MAPPINGS[:1])
    assert e.value.tokens == ["[PERSON_001]"]
    assert fx.PERSON not in str(e.value)


# --- Excel


def test_xlsx_text() -> None:
    doc = extract_bytes("a.xlsx", fx.xlsx_file())
    assert f"## {fx.PERSON}" in doc.body
    assert f"B1: {fx.PERSON}" in doc.body
    assert f"D1: {fx.TEXTBOX}" in doc.body
    assert f"A2: {fx.AMOUNT}" in doc.body
    assert "ヤマダタロウ" not in doc.text
    extras = "\n".join(doc.extras)
    assert f"ヘッダー・フッター: {fx.ORG}" in extras
    assert f"{fx.AUTHOR}が確認" in extras


def test_xlsx_mask_renames_sheets_and_references() -> None:
    masked = mask_bytes("a.xlsx", fx.xlsx_file(), MAPPINGS)
    wb = load_workbook(io.BytesIO(masked.data))
    assert wb.sheetnames == ["［PERSON_001］", "名簿", "集計"]
    assert wb["集計"]["A1"].value == "='［PERSON_001］'!A2"
    assert wb["集計"]["A2"].value == "=SUM('［PERSON_001］'!A2:A3)"
    first = wb.worksheets[0]
    assert first["B1"].value == "[PERSON_001]"
    assert first["D1"].value == "[PERSON_003]"
    assert first["A2"].value == "[AMOUNT_001]"
    assert first.oddHeader is not None and first.oddHeader.center.text == "[ORG_001]"
    assert wb["名簿"].tables["Members"].tableColumns[1].name == "[PERSON_001]"
    assert wb.properties.creator in ("", None)
    assert any("文字列にしました" in n for n in masked.notices)
    assert any("数式の中に文字列が1件" in n for n in masked.notices)
    # 数式の中の文字列はマスクしない（注意だけ出す）
    raw = re.sub(r"<f>.*?</f>", "", _all_xml(masked.data))
    for secret in SECRETS:
        assert secret not in raw
    assert "ヤマダタロウ" not in raw
    assert 'fullCalcOnLoad="1"' in raw


def test_xlsx_formula_results_are_dropped() -> None:
    data = fx.patch(
        fx.xlsx_file(),
        "xl/worksheets/sheet1.xml",
        lambda x: re.sub(
            r'(<c r="C2"[^>]*?)(?: t="\w+")?>(<f>.*?</f>)(?:<v>.*?</v>)?',
            rf'\1 t="str">\2<v>{fx.ORG}{fx.PERSON}</v>',
            x,
        ),
    )
    assert f"C2: {fx.ORG}{fx.PERSON}" in extract_bytes("a.xlsx", data).body
    masked = mask_bytes("a.xlsx", data, MAPPINGS).data
    assert fx.ORG + fx.PERSON not in _all_xml(masked)


def test_xlsx_round_trip_restores_sheet_names() -> None:
    original = fx.xlsx_file()
    masked = mask_bytes("a.xlsx", original, MAPPINGS).data
    restored, _ = restore_bytes("a.xlsx", masked, MAPPINGS)
    wb = load_workbook(io.BytesIO(restored), rich_text=True)
    assert wb.sheetnames == [fx.PERSON, "名簿", "集計"]
    assert wb["集計"]["A1"].value == f"='{fx.PERSON}'!A2"
    assert str(wb.worksheets[0]["B1"].value) == fx.PERSON
    assert wb.worksheets[0]["B1"].value[0].font.b  # 太字の部分が残る


def test_sheet_name_tokens_are_made_valid() -> None:
    long = [MappingEntry(token="[PERSON_001]" * 4, original=fx.PERSON, type=T.PERSON)]
    wb = load_workbook(io.BytesIO(mask_bytes("a.xlsx", fx.xlsx_file(), long).data))
    name = wb.sheetnames[0]
    assert len(name) <= 31 and not set(name) & set("[]:*?/\\")


# --- PowerPoint


def test_pptx_mask_and_round_trip() -> None:
    original = fx.pptx_file()
    doc = extract_bytes("a.pptx", original)
    assert f"| {fx.AUTHOR} | {fx.PHONE} |" in doc.body
    assert f"担当: {fx.PERSON}" in doc.body
    assert fx.TEXTBOX in doc.body  # グループの中の図形
    assert f"{fx.NOTE}さんに説明する" in doc.body

    masked = mask_bytes("a.pptx", original, MAPPINGS).data
    raw = _all_xml(masked)
    for secret in SECRETS:
        assert secret not in raw
    prs = Presentation(io.BytesIO(masked))
    para = prs.slides[0].shapes[1].text_frame.paragraphs[0]
    assert para.runs[0].text == "担当: [PERSON_001]" and para.runs[0].font.bold
    assert prs.core_properties.author == ""

    restored, report = restore_bytes("a.pptx", masked, MAPPINGS)
    assert extract_bytes("a.pptx", restored).body == doc.body
    assert report.restored > 0


# --- 読めないファイル


def test_broken_files() -> None:
    with pytest.raises(FormatError, match=BROKEN):
        extract_bytes("a.docx", b"not a zip")
    with pytest.raises(FormatError, match=re.escape(ENCRYPTED)):
        extract_bytes("a.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr("x.txt", "x")
    with pytest.raises(FormatError, match=BROKEN):
        extract_bytes("a.pptx", empty.getvalue())
    bad = fx.patch(fx.docx_paragraphs("a"), "word/document.xml", lambda x: x[:-20])
    with pytest.raises(FormatError, match=BROKEN):
        extract_bytes("a.docx", bad)


def test_external_entities_are_not_read(tmp_path: object) -> None:
    def change(xml: str) -> str:
        head, _, rest = xml.partition("?>")
        doctype = '<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/hostname">]>'
        return head + "?>" + doctype + rest.replace("<w:t>a</w:t>", "<w:t>&x;</w:t>")

    data = fx.patch(fx.docx_paragraphs("a"), "word/document.xml", change)
    try:
        text = extract_bytes("a.docx", data).text
    except FormatError:
        return
    with open("/etc/hostname", encoding="utf-8") as f:
        assert f.read().strip() not in text


def test_read_document_dispatches_office() -> None:
    assert fx.PERSON in read_document("A.DOCX", fx.docx_file()).text


def _all_xml(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    return "\n".join(
        z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith((".xml", ".rels"))
    )


def test_handler_works_with_paths(tmp_path: Path) -> None:
    from kakuremino.formats.base import RewritableHandler
    from kakuremino.formats.office import OfficeHandler

    handler: RewritableHandler = OfficeHandler()
    src, masked, restored = (tmp_path / n for n in ("a.pptx", "m.pptx", "r.pptx"))
    src.write_bytes(fx.pptx_file())
    handler.apply_mask(src, MAPPINGS, masked)
    assert fx.PERSON not in handler.extract_text(masked).text
    report = handler.apply_restore(masked, MAPPINGS, restored)
    assert report.restored > 0
    assert handler.extract_text(restored).body == handler.extract_text(src).body


# --- 1周目のレビューの指摘


def _xlsx_with(part: str, change: Callable[[str], str]) -> bytes:
    return fx.patch(fx.xlsx_file(), part, change)


def test_account_ids_are_cleared() -> None:
    people = (
        '<w15:people xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml">'
        f'<w15:person w15:author="{fx.REVIEWER}"><w15:presenceInfo w15:providerId="AD" '
        'w15:userId="S::watanabe@corp.example::1"/></w15:person></w15:people>'
    )
    data = _add_part(fx.docx_file(), "word/people.xml", people)
    raw = _all_xml(mask_bytes("a.docx", data, MAPPINGS).data)
    assert "watanabe@corp.example" not in raw
    assert fx.REVIEWER not in raw


def test_excel_local_path_and_user_are_removed() -> None:
    abs_path = (
        '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/'
        '2006"><mc:Choice Requires="x15"><x15ac:absPath xmlns:x15ac="http://schemas.microsoft.com'
        '/office/spreadsheetml/2010/11/ac" url="C:\\Users\\yamada\\顧客\\"/></mc:Choice>'
        "</mc:AlternateContent>"
    )
    data = _xlsx_with(
        "xl/workbook.xml",
        lambda x: re.sub(
            r"(<workbook[^>]*>)",
            lambda m: m[1] + '<fileSharing userName="yamada"/>' + abs_path,
            x,
            count=1,
        ),
    )
    raw = _all_xml(mask_bytes("a.xlsx", data, MAPPINGS).data)
    assert "Users" not in raw and "yamada" not in raw
    load_workbook(io.BytesIO(mask_bytes("a.xlsx", data, MAPPINGS).data))


def test_simple_field_codes_are_masked() -> None:
    field = (
        f'<w:p><w:fldSimple w:instr=" HYPERLINK &quot;mailto:{fx.EMAIL}&quot; ">'
        "<w:r><w:t>連絡先</w:t></w:r></w:fldSimple></w:p>"
    )
    data = fx.patch(
        fx.docx_paragraphs("a"),
        "word/document.xml",
        lambda x: x.replace("<w:sectPr", field + "<w:sectPr", 1),
    )
    assert f"mailto:{fx.EMAIL}" in "\n".join(extract_bytes("a.docx", data).extras)
    assert fx.EMAIL not in _all_xml(mask_bytes("a.docx", data, MAPPINGS).data)


def test_alt_text_is_extracted_and_masked() -> None:
    prs = Presentation(io.BytesIO(fx.pptx_file()))
    shape = prs.slides[0].shapes[1]
    shape._element.nvSpPr.cNvPr.set("descr", f"{fx.NOTE}の写真")
    shape._element.nvSpPr.cNvPr.set("name", f"{fx.NOTE}の枠")
    buf = io.BytesIO()
    prs.save(buf)
    extras = "\n".join(extract_bytes("a.pptx", buf.getvalue()).extras)
    assert f"代替テキスト: {fx.NOTE}の写真" in extras
    assert f"図形の名前: {fx.NOTE}の枠" in extras
    assert "TextBox" not in extras  # 自動の名前は出さない
    assert fx.NOTE not in _all_xml(mask_bytes("a.pptx", buf.getvalue(), MAPPINGS).data)


def test_internal_hyperlinks_follow_renamed_sheets() -> None:
    link = f'<hyperlinks><hyperlink ref="A1" location="\'{fx.PERSON}\'!A1"/></hyperlinks>'
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml", lambda x: x.replace("<pageMargins", link + "<pageMargins", 1)
    )
    masked = mask_bytes("a.xlsx", data, MAPPINGS).data
    assert "location=\"'［PERSON_001］'!A1\"" in _all_xml(masked)
    restored, _ = restore_bytes("a.xlsx", masked, MAPPINGS)
    assert f"location=\"'{fx.PERSON}'!A1\"" in _all_xml(restored)


def test_spilled_array_results_are_masked() -> None:
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml",
        lambda x: x.replace(
            "</sheetData>",
            f'<row r="9"><c r="A9" t="str"><v>{fx.ORG}</v></c></row></sheetData>',
        ),
    )
    assert f"A9: {fx.ORG}" in extract_bytes("a.xlsx", data).body
    raw = re.sub(r"<f>.*?</f>", "", _all_xml(mask_bytes("a.xlsx", data, MAPPINGS).data))
    assert fx.ORG not in raw


def test_percent_encoded_links_are_decoded() -> None:
    url = "https://example.com/" + quote(f"{fx.ORG}/資料") + "/"
    doc = Document()
    fx_paragraph = doc.add_paragraph("リンク: ")
    fx._add_hyperlink(fx_paragraph, url, "資料")
    buf = io.BytesIO()
    doc.save(buf)
    assert f"https://example.com/{fx.ORG}/資料/" in "\n".join(
        extract_bytes("a.docx", buf.getvalue()).extras
    )
    masked = mask_bytes("a.docx", buf.getvalue(), MAPPINGS).data
    raw = _all_xml(masked)
    assert quote(fx.ORG) not in raw
    assert "https://example.com/[ORG_001]/" + quote("資料") + "/" in raw


def test_unreadable_parts_are_reported_as_broken() -> None:
    src = zipfile.ZipFile(io.BytesIO(fx.docx_paragraphs("a")))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for info in src.infolist():
            out.writestr(info, src.read(info))
        out.writestr("word/media/image1.png", b"x" * 1000)
    data = bytearray(buf.getvalue())
    # 最後に入れた部品の圧縮データを壊す（読むのは保存するときだけ）
    pos = data.rfind(b"word/media/image1.png", 0, data.find(b"PK\x01\x02")) + 21
    data[pos : pos + 8] = b"\xff" * 8
    with pytest.raises(FormatError, match=BROKEN):
        mask_bytes("a.docx", bytes(data), MAPPINGS)


def _add_part(data: bytes, name: str, xml: str) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for info in src.infolist():
            out.writestr(info, src.read(info))
        out.writestr(name, xml)
    return buf.getvalue()


# --- 2周目のレビューの指摘


def test_custom_xml_values_are_masked() -> None:
    item = (
        '<CoverPageProperties xmlns="http://schemas.microsoft.com/office/2006/coverPageProps">'
        f"<CompanyPhone>{fx.PHONE}</CompanyPhone><CompanyAddress>{fx.ORG} 本社</CompanyAddress>"
        "<PublishDate>2024-01-01</PublishDate></CoverPageProperties>"
    )
    data = _add_part(fx.docx_paragraphs("a"), "customXml/item9.xml", item)
    extras = extract_bytes("a.docx", data).extras
    assert f"埋め込みデータ: {fx.PHONE}" in extras
    assert not any("2024-01-01" in e for e in extras)
    raw = _all_xml(mask_bytes("a.docx", data, MAPPINGS).data)
    assert fx.PHONE not in raw and fx.ORG not in raw


def test_excel_filters_validation_and_pivot_items_are_masked() -> None:
    extra = (
        f'<autoFilter ref="A1:B2"><filterColumn colId="1"><filters><filter val="{fx.PERSON}"/>'
        "</filters></filterColumn></autoFilter>"
    )
    validation = (
        '<dataValidations count="1"><dataValidation type="list" sqref="C1" '
        f'prompt="{fx.AUTHOR}に確認"><formula1>"{fx.PERSON},{fx.NOTE}"</formula1>'
        '</dataValidation><dataValidation type="list" sqref="C2"><formula1>$A$1:$A$2</formula1>'
        "</dataValidation></dataValidations>"
    )
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml",
        lambda x: x.replace("</sheetData>", "</sheetData>" + extra).replace(
            "<pageMargins", validation + "<pageMargins"
        ),
    )
    extras = "\n".join(extract_bytes("a.xlsx", data).extras)
    assert f"フィルターの値: {fx.PERSON}" in extras
    assert f"入力規則の選択肢: {fx.PERSON},{fx.NOTE}" in extras
    masked = mask_bytes("a.xlsx", data, MAPPINGS).data
    raw = re.sub(r"<f>.*?</f>", "", _all_xml(masked))
    for word in (fx.PERSON, fx.NOTE, fx.AUTHOR):
        assert word not in raw
    assert "<formula1>$A$1:$A$2</formula1>" in raw  # 参照の数式は書きかえない
    load_workbook(io.BytesIO(masked))


def test_word_cells_inside_content_controls_are_read() -> None:
    table = (
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>氏名</w:t></w:r></w:p></w:tc>"
        f"<w:sdt><w:sdtContent><w:tc><w:p><w:r><w:t>{fx.PERSON}</w:t></w:r></w:p></w:tc>"
        "</w:sdtContent></w:sdt></w:tr></w:tbl>"
    )
    data = fx.patch(
        fx.docx_paragraphs("a"),
        "word/document.xml",
        lambda x: x.replace("<w:sectPr", table + "<w:sectPr", 1),
    )
    assert f"| 氏名 | {fx.PERSON} |" in extract_bytes("a.docx", data).body
    assert fx.PERSON not in _all_xml(mask_bytes("a.docx", data, MAPPINGS).data)


def test_nested_table_rows_are_not_outer_rows() -> None:
    doc = Document()
    outer = doc.add_table(rows=1, cols=2)
    outer.cell(0, 0).text = "外"
    outer.cell(0, 1).add_table(rows=2, cols=1).cell(1, 0).text = "内"
    buf = io.BytesIO()
    doc.save(buf)
    body = extract_bytes("a.docx", buf.getvalue()).body
    assert body.count("| 外 |") == 1
    assert len([ln for ln in body.splitlines() if ln.startswith("|")]) == 2


def test_hyperlink_list_in_app_properties_is_removed() -> None:
    links = (
        '<HLinks><vt:vector size="1" baseType="variant" xmlns:vt="http://schemas.openxml'
        f'formats.org/officeDocument/2006/docPropsVTypes"><vt:variant><vt:lpwstr>mailto:{fx.EMAIL}'
        "</vt:lpwstr></vt:variant></vt:vector></HLinks><Template>山田用.dotx</Template>"
    )
    data = fx.patch(
        fx.docx_file(),
        "docProps/app.xml",
        lambda x: x.replace("</Properties>", links + "</Properties>"),
    )
    raw = _all_xml(mask_bytes("a.docx", data, MAPPINGS).data)
    assert fx.EMAIL not in raw and "山田用" not in raw


def test_tab_stops_are_not_text() -> None:
    tabs = (
        '<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/><w:tab w:val="left" w:pos="1440"/>'
        "</w:tabs></w:pPr><w:r><w:t>Hello</w:t><w:tab/><w:t>World</w:t></w:r></w:p>"
    )
    data = fx.patch(
        fx.docx_paragraphs("a"),
        "word/document.xml",
        lambda x: x.replace("<w:sectPr", tabs + "<w:sectPr", 1),
    )
    assert "\nHello\tWorld" in extract_bytes("a.docx", data).body


def test_validation_and_conditional_format_references_follow_sheets() -> None:
    rules = (
        f'<conditionalFormatting sqref="A1"><cfRule type="expression" priority="1"><formula>'
        f"'{fx.PERSON}'!$A$1&gt;0</formula></cfRule></conditionalFormatting>"
        f'<dataValidations count="1"><dataValidation type="list" sqref="B1"><formula1>'
        f"{fx.PERSON}!$A$1:$A$5</formula1></dataValidation></dataValidations>"
    )
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml", lambda x: x.replace("<pageMargins", rules + "<pageMargins", 1)
    )
    raw = _all_xml(mask_bytes("a.xlsx", data, MAPPINGS).data)
    assert "<formula>'［PERSON_001］'!$A$1&gt;0</formula>" in raw
    assert "<formula1>'［PERSON_001］'!$A$1:$A$5</formula1>" in raw


def test_structured_references_follow_column_names() -> None:
    data = _xlsx_with(
        "xl/worksheets/sheet2.xml",
        lambda x: x.replace(
            "</sheetData>",
            f'<row r="5"><c r="A5"><f>SUM(Members[{fx.PERSON}])</f></c></row></sheetData>',
        ),
    )
    masked = mask_bytes("a.xlsx", data, MAPPINGS).data
    assert "<f>SUM(Members['[PERSON_001']])</f>" in _all_xml(masked)
    restored, _ = restore_bytes("a.xlsx", masked, MAPPINGS)
    assert f"<f>SUM(Members[{fx.PERSON}])</f>" in _all_xml(restored)


def test_long_sheet_names_are_cut_outside_tokens() -> None:
    long_name = "あ" * 20 + fx.PERSON + "い" * 6  # 30文字。トークンにすると38文字
    data = _xlsx_with(
        "xl/workbook.xml", lambda x: x.replace(f'name="{fx.PERSON}"', f'name="{long_name}"')
    )
    masked = mask_bytes("a.xlsx", data, MAPPINGS)
    name = load_workbook(io.BytesIO(masked.data)).sheetnames[0]
    assert name == "あ" * 20  # トークンの途中では切らない
    assert any("31文字を超えた" in n for n in masked.notices)


def _docx_with(xml: str) -> bytes:
    """本文の末尾に XML を入れた Word ファイル。"""
    return fx.patch(
        fx.docx_paragraphs("a"),
        "word/document.xml",
        lambda x: x.replace("<w:sectPr", xml + "<w:sectPr", 1),
    )
