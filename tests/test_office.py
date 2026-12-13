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
    assert fx.DELETED not in body
    assert f"変更履歴で削除した文字: {fx.DELETED}" in doc.extras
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


def test_docx_deleted_text_is_masked() -> None:
    deleted = MappingEntry(token="[PERSON_009]", original=fx.DELETED, type=T.PERSON)
    masked = mask_bytes("a.docx", fx.docx_file(tracked=True), [*MAPPINGS, deleted])
    raw = _all_xml(masked.data)
    assert fx.REVIEWER not in raw  # 変更履歴の作成者
    assert fx.DELETED not in raw and "[PERSON_009]" in raw  # 削除した文字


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
    assert first["C2"].value == '="[ORG_001]"&B1'  # 数式の中の文字列も置き換える
    raw = _all_xml(masked.data)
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
    assert f"数式の中の文字列: {fx.PERSON},{fx.NOTE}" in extras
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
    data = fx.patch(
        _xlsx_with(
            "xl/workbook.xml", lambda x: x.replace(f'name="{fx.PERSON}"', f'name="{long_name}"')
        ),
        "xl/worksheets/sheet3.xml",
        # openpyxl は日本語を文字参照（&#23665; など）で書く
        lambda x: x.replace("".join(f"&#{ord(c)};" for c in fx.PERSON), long_name),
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


# --- 3周目のレビューの指摘


def test_strict_files_are_refused() -> None:
    strict = "http://purl.oclc.org/ooxml/wordprocessingml/main"
    data = fx.patch(
        fx.docx_paragraphs(fx.PERSON),
        "word/document.xml",
        lambda x: x.replace("http://schemas.openxmlformats.org/wordprocessingml/2006/main", strict),
    )
    with pytest.raises(FormatError, match="Strict"):
        extract_bytes("a.docx", data)


def test_leaks_in_unread_parts_stop_the_file() -> None:
    data = _add_part(fx.docx_file(), "word/unknown.xml", f"<x><y>{fx.PERSON}</y></x>")
    with pytest.raises(LeakError) as e:
        mask_bytes("a.docx", data, MAPPINGS)
    assert e.value.parts == ["word/unknown.xml"]
    assert fx.PERSON not in str(e.value)


def test_numbers_in_attributes_are_not_leaks() -> None:
    # 図形の座標などの数値は、数字だけの語と同じでも、もれとみなさない
    data = _add_part(fx.docx_file(), "word/unknown.xml", f'<x w="{fx.AMOUNT}"/>')
    mask_bytes("a.docx", data, MAPPINGS)


def test_pivot_caches_are_cleared() -> None:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    definition = (
        f'<pivotCacheDefinition {ns}><cacheFields count="2"><cacheField name="担当">'
        f'<sharedItems><s v="{fx.PERSON}"/></sharedItems></cacheField><cacheField name="金額">'
        f'<sharedItems containsNumber="1" minValue="{fx.AMOUNT}" maxValue="{fx.AMOUNT}"/>'
        "</cacheField></cacheFields></pivotCacheDefinition>"
    )
    records = (
        f'<pivotCacheRecords {ns} count="1"><r><x v="0"/><n v="{fx.AMOUNT}"/></r>'
        "</pivotCacheRecords>"
    )
    pivot = (
        f'<pivotTableDefinition {ns} name="P"><pivotFields count="1">'
        f'<pivotField name="{fx.AUTHOR}">'
        f'<items count="1"><item n="{fx.NOTE}" x="0"/></items></pivotField></pivotFields>'
        f'<dataFields count="1"><dataField name="合計 / {fx.PERSON}" fld="1"/></dataFields>'
        "</pivotTableDefinition>"
    )
    data = fx.xlsx_file()
    data = _add_part(data, "xl/pivotCache/pivotCacheDefinition1.xml", definition)
    data = _add_part(data, "xl/pivotCache/pivotCacheRecords1.xml", records)
    data = _add_part(data, "xl/pivotTables/pivotTable1.xml", pivot)
    extras = "\n".join(extract_bytes("a.xlsx", data).extras)
    assert f"ピボットテーブルの項目名: 合計 / {fx.PERSON}" in extras
    raw = _all_xml(mask_bytes("a.xlsx", data, MAPPINGS).data)
    for word in (fx.PERSON, fx.AUTHOR, fx.NOTE, f'"{fx.AMOUNT}"'):
        assert word not in raw


def test_link_tooltips_and_display_text_are_masked() -> None:
    link = (
        f'<hyperlinks><hyperlink ref="A1" display="{fx.EMAIL}" tooltip="{fx.AUTHOR}宛て"/>'
        "</hyperlinks>"
    )
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml", lambda x: x.replace("<pageMargins", link + "<pageMargins", 1)
    )
    raw = _all_xml(mask_bytes("a.xlsx", data, MAPPINGS).data)
    assert fx.EMAIL not in raw and fx.AUTHOR not in raw

    tip = (
        f'<w:p><w:hyperlink w:anchor="x" w:tooltip="{fx.NOTE}の連絡先">'
        "<w:r><w:t>a</w:t></w:r></w:hyperlink></w:p>"
    )
    raw = _all_xml(mask_bytes("a.docx", _docx_with(tip), MAPPINGS).data)
    assert fx.NOTE not in raw


def test_ruby_reading_is_removed() -> None:
    ruby = (
        "<w:p><w:r><w:ruby><w:rubyPr/><w:rt><w:r><w:t>やまだたろう</w:t></w:r></w:rt>"
        f"<w:rubyBase><w:r><w:t>{fx.PERSON}</w:t></w:r></w:rubyBase></w:ruby></w:r></w:p>"
    )
    data = _docx_with(ruby)
    body = extract_bytes("a.docx", data).body
    assert fx.PERSON in body and "やまだ" not in body
    raw = _all_xml(mask_bytes("a.docx", data, MAPPINGS).data)
    assert "やまだ" not in raw and "[PERSON_001]" in raw


def test_section_names_are_masked() -> None:
    section = (
        '<p:extLst><p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}"><p14:sectionLst '
        'xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main">'
        f'<p14:section name="{fx.ORG}向け" id="{{00000000-0000-0000-0000-000000000001}}">'
        "<p14:sldIdLst/></p14:section></p14:sectionLst></p:ext></p:extLst>"
    )
    data = fx.patch(
        fx.pptx_file(),
        "ppt/presentation.xml",
        lambda x: x.replace("</p:presentation>", section + "</p:presentation>"),
    )
    assert f"セクション名: {fx.ORG}向け" in extract_bytes("a.pptx", data).extras
    assert fx.ORG not in _all_xml(mask_bytes("a.pptx", data, MAPPINGS).data)


def test_alt_chunk_is_reported_and_not_masked() -> None:
    rel = (
        '<Relationship Id="rIdX" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/aFChunk" Target="afchunk.mht"/></Relationships>'
    )
    data = fx.patch(
        _add_part(fx.docx_paragraphs("a"), "word/afchunk.mht", fx.PERSON),
        "word/_rels/document.xml.rels",
        lambda x: x.replace("</Relationships>", rel),
    )
    assert any("altChunk" in n for n in extract_bytes("a.docx", data).notices)
    with pytest.raises(FormatError, match="altChunk"):
        mask_bytes("a.docx", data, MAPPINGS)


def test_escaped_links_keep_other_escapes() -> None:
    from kakuremino.formats.office.pieces import Slot

    el = etree.Element("r", Target="https://x/" + quote(fx.PERSON) + "?q=100%25&p=a%2Fb")
    slot = Slot(el, "Target", url=True)
    assert slot.text == f"https://x/{fx.PERSON}?q=100%&p=a/b"
    slot.text = slot.text.replace(fx.PERSON, "[PERSON_001]")
    assert el.get("Target") == "https://x/[PERSON_001]?q=100%25&p=a%2Fb"


def test_sheet_renames_do_not_chain() -> None:
    swap = [
        MappingEntry(token="名簿", original=fx.PERSON, type=T.PERSON),
        MappingEntry(token="Z", original="名簿", type=T.ORG),
    ]
    wb = load_workbook(io.BytesIO(mask_bytes("a.xlsx", fx.xlsx_file(), swap).data))
    assert wb.sheetnames == ["名簿", "Z", "集計"]
    assert wb["集計"]["A1"].value == "='名簿'!A2"  # 「Z」にならない


def test_structured_references_use_display_names() -> None:
    data = fx.patch(
        _xlsx_with(
            "xl/worksheets/sheet2.xml",
            lambda x: x.replace(
                "</sheetData>",
                f'<row r="5"><c r="A5"><f>SUM(売上[{fx.PERSON}])</f></c></row></sheetData>',
            ),
        ),
        "xl/tables/table1.xml",
        lambda x: x.replace('displayName="Members"', 'displayName="売上"'),
    )
    raw = _all_xml(mask_bytes("a.xlsx", data, MAPPINGS).data)
    assert "<f>SUM(売上['[PERSON_001']])</f>" in raw


def test_date_cells_can_be_masked() -> None:
    date = MappingEntry(token="[DATE_001]", original="1980-04-01T00:00:00", type=T.DATE)
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml",
        lambda x: x.replace(
            "</sheetData>",
            '<row r="9"><c r="A9" t="d"><v>1980-04-01T00:00:00</v></c></row></sheetData>',
        ),
    )
    masked = mask_bytes("a.xlsx", data, [*MAPPINGS, date])
    assert load_workbook(io.BytesIO(masked.data))["集計"]["A9"].value == "[DATE_001]"


def test_restore_drops_formula_results() -> None:
    masked = mask_bytes("a.xlsx", fx.xlsx_file(), MAPPINGS).data
    # Excel で開いて保存すると、数式の結果にトークンが入る
    cached = fx.patch(
        masked,
        "xl/worksheets/sheet1.xml",
        lambda x: re.sub(
            r"(<c r=\"C2\"[^>]*>)(<f>.*?</f>)", r"\1\2<v>[ORG_001][PERSON_001]</v>", x
        ),
    )
    assert "<v>[ORG_001][PERSON_001]</v>" in _all_xml(cached)
    restored, _ = restore_bytes("a.xlsx", cached, MAPPINGS)
    raw = _all_xml(restored)
    assert "[ORG_001]" not in raw and 'fullCalcOnLoad="1"' in raw


# --- 4周目のレビューの指摘


def test_raw_check_does_not_join_separate_values() -> None:
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml",
        lambda x: x.replace(
            "</sheetData>",
            '<row r="9"><c r="A9" t="inlineStr"><is><t>富士山</t></is></c>'
            '<c r="B9" t="inlineStr"><is><t>田中</t></is></c></row></sheetData>',
        ),
    )
    short = [MappingEntry(token="[PERSON_009]", original="山田", type=T.PERSON)]
    mask_bytes("a.xlsx", data, short)  # 「富士山」と「田中」の切れ目を「山田」とみなさない


def test_escaped_column_names_are_masked() -> None:
    escaped = fx.PERSON[:2] + "_x000a_" + fx.PERSON[2:]
    data = _xlsx_with("xl/tables/table1.xml", lambda x: x.replace(fx.PERSON, escaped))
    assert escaped in _all_xml(data)
    raw = _all_xml(mask_bytes("a.xlsx", data, MAPPINGS).data)
    assert "_x000a_" not in raw
    assert 'name="[PERSON_001]"' in raw


def test_escaped_names_are_found_by_raw_check() -> None:
    escaped = fx.PERSON[:2] + "_x000a_" + fx.PERSON[2:]
    data = _add_part(fx.docx_file(), "word/unknown.xml", f'<x name="{escaped}"/>')
    with pytest.raises(LeakError):
        mask_bytes("a.docx", data, MAPPINGS)


def test_thumbnail_is_removed() -> None:
    for name, data in (("a.pptx", fx.pptx_file()), ("a.docx", fx.docx_file())):
        masked = mask_bytes(name, data, MAPPINGS).data
        z = zipfile.ZipFile(io.BytesIO(masked))
        assert "docProps/thumbnail.jpeg" not in z.namelist()
        assert "thumbnail" not in z.read("_rels/.rels").decode()
        assert "thumbnail" not in z.read("[Content_Types].xml").decode()
    Presentation(io.BytesIO(mask_bytes("a.pptx", fx.pptx_file(), MAPPINGS).data))


def test_attached_template_is_removed() -> None:
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats'
        '.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxml'
        'formats.org/officeDocument/2006/relationships/attachedTemplate" '
        'Target="file:///C:\\Users\\taro.yamada\\x.dotx" TargetMode="External"/></Relationships>'
    )
    data = fx.patch(
        _add_part(fx.docx_file(), "word/_rels/settings.xml.rels", rels),
        "word/settings.xml",
        lambda x: re.sub(
            r"(<w:settings[^>]*>)", r'\1<w:attachedTemplate r:id="rId1"/>', x, count=1
        ),
    )
    raw = _all_xml(mask_bytes("a.docx", data, MAPPINGS).data)
    assert "taro.yamada" not in raw and "attachedTemplate" not in raw
    Document(io.BytesIO(mask_bytes("a.docx", data, MAPPINGS).data))


def test_raw_check_reads_comments_and_cdata() -> None:
    for xml in (f"<x><!-- 担当: {fx.PERSON} --></x>", f"<x><![CDATA[{fx.PERSON}]]></x>"):
        data = _add_part(fx.docx_file(), "word/unknown.xml", xml)
        with pytest.raises(LeakError):
            mask_bytes("a.docx", data, MAPPINGS)


# --- 5周目のレビューの指摘


def test_split_field_codes_are_masked() -> None:
    user, domain = fx.EMAIL.split("@")
    field = (
        '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText> HYPERLINK "mailto:{user}</w:instrText></w:r>'
        f'<w:r><w:instrText>@{domain}" </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>連絡先</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
    )
    raw = _all_xml(mask_bytes("a.docx", _docx_with(field), MAPPINGS).data)
    assert f"mailto:{user}" not in raw
    assert "mailto:[EMAIL_001]" in raw


def test_split_words_in_unread_parts_are_found() -> None:
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    first, rest = fx.PERSON[:2], fx.PERSON[2:]
    xml = f"<x {a}><a:p><a:r><a:t>{first}</a:t></a:r><a:r><a:t>{rest}</a:t></a:r></a:p></x>"
    with pytest.raises(LeakError):
        mask_bytes("a.docx", _add_part(fx.docx_file(), "word/unknown.xml", xml), MAPPINGS)


def test_hex_ids_are_not_leaks() -> None:
    abc = [MappingEntry(token="[ORG_009]", original="ABC", type=T.ORG)]
    data = fx.patch(
        fx.docx_paragraphs("ABC社"),
        "word/document.xml",
        lambda x: (
            x.replace("<w:p>", '<w:p w:rsidR="00ABC123" w14:paraId="1ABCDE2F">', 1)
            if "xmlns:w14" in x
            else x.replace("<w:p>", '<w:p w:rsidR="00ABC123">', 1)
        ),
    )
    assert "00ABC123" in _all_xml(data)
    raw = _all_xml(mask_bytes("a.docx", data, abc).data)
    assert "[ORG_009]社" in raw


def test_row_numbers_are_not_leaks() -> None:
    twelve = [MappingEntry(token="[AMOUNT_009]", original="12", type=T.AMOUNT)]
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml",
        lambda x: x.replace(
            "</sheetData>",
            '<row r="12"><c r="A12" t="inlineStr"><is><t>数量 12 個</t></is></c></row></sheetData>',
        ),
    )
    raw = _all_xml(mask_bytes("a.xlsx", data, twelve).data)
    assert "数量 [AMOUNT_009] 個" in raw
    assert 'r="A12"' in raw


def test_pivot_records_part_is_removed() -> None:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    definition = (
        f'<pivotCacheDefinition {ns} {r} r:id="rId1" recordCount="1"><cacheFields count="1">'
        f'<cacheField name="担当"><sharedItems><s v="{fx.PERSON}"/></sharedItems></cacheField>'
        "</cacheFields></pivotCacheDefinition>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxml'
        'formats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas'
        '.openxmlformats.org/officeDocument/2006/relationships/pivotCacheRecords" '
        'Target="pivotCacheRecords1.xml"/></Relationships>'
    )
    records = f'<pivotCacheRecords {ns} count="1"><r><x v="0"/></r></pivotCacheRecords>'
    data = fx.xlsx_file()
    data = _add_part(data, "xl/pivotCache/pivotCacheDefinition1.xml", definition)
    data = _add_part(data, "xl/pivotCache/_rels/pivotCacheDefinition1.xml.rels", rels)
    data = _add_part(data, "xl/pivotCache/pivotCacheRecords1.xml", records)
    masked = zipfile.ZipFile(io.BytesIO(mask_bytes("a.xlsx", data, MAPPINGS).data))
    assert "xl/pivotCache/pivotCacheRecords1.xml" not in masked.namelist()
    assert (
        "pivotCacheRecords"
        not in masked.read("xl/pivotCache/_rels/pivotCacheDefinition1.xml.rels").decode()
    )
    root = etree.fromstring(masked.read("xl/pivotCache/pivotCacheDefinition1.xml"))
    assert root.get("saveData") == "0" and root.get("recordCount") is None
    assert not [k for k in root.attrib if str(k).endswith("}id")]


def _with_validation(validation: str) -> bytes:
    return _xlsx_with(
        "xl/worksheets/sheet3.xml",
        lambda x: x.replace("<pageMargins", validation + "<pageMargins", 1),
    )


def test_long_validation_messages_are_cut() -> None:
    names = [
        MappingEntry(token=f"[PERSON_{i:03}]", original=n, type=T.PERSON)
        for i, n in enumerate(("青木", "石井", "上田", "江口"), start=100)
    ]
    title = "".join(m.original for m in names)  # 8文字 → トークンで48文字
    data = _with_validation(
        '<dataValidations count="1"><dataValidation type="list" sqref="C1" '
        f'promptTitle="{title}" prompt="入力"><formula1>$A$1:$A$2</formula1>'
        "</dataValidation></dataValidations>"
    )
    masked = mask_bytes("a.xlsx", data, names)
    assert any("入力規則のメッセージ1件" in n for n in masked.notices)
    raw = _all_xml(masked.data)
    shown = re.search(r'promptTitle="([^"]*)"', raw)
    assert shown is not None
    assert len(shown[1]) <= 32 and shown[1].endswith("]")  # トークンの途中では切らない


def test_too_long_lists_are_refused() -> None:
    names = [
        MappingEntry(token=f"[PERSON_{i:03}]", original=f"名前{chr(0x4E00 + i)}", type=T.PERSON)
        for i in range(100, 130)
    ]
    items = ",".join(m.original for m in names)
    data = _with_validation(
        '<dataValidations count="1"><dataValidation type="list" sqref="C1">'
        f'<formula1>"{items}"</formula1></dataValidation></dataValidations>'
    )
    with pytest.raises(FormatError, match="文字数の上限"):
        mask_bytes("a.xlsx", data, names)


# --- 6周目のレビューの指摘


def test_office_boilerplate_is_not_a_leak() -> None:
    words = [
        MappingEntry(token=f"[ORG_{i:03}]", original=w, type=T.ORG)
        for i, w in enumerate(("Microsoft", "Office", "Calibri"), start=100)
    ]
    data = fx.docx_paragraphs("Microsoft と Office と Calibri")
    raw = _all_xml(mask_bytes("a.docx", data, words).data)
    assert "[ORG_100] と [ORG_101] と [ORG_102]" in raw


def test_conditional_format_text_is_masked() -> None:
    rule = (
        '<conditionalFormatting sqref="A1"><cfRule type="containsText" priority="1" '
        f'operator="containsText" text="{fx.PERSON}">'
        f'<formula>NOT(ISERROR(SEARCH("{fx.PERSON}",A1)))'
        "</formula></cfRule></conditionalFormatting>"
    )
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml", lambda x: x.replace("<pageMargins", rule + "<pageMargins", 1)
    )
    raw = _all_xml(mask_bytes("a.xlsx", data, MAPPINGS).data)
    assert fx.PERSON not in raw
    assert 'text="[PERSON_001]"' in raw


def test_pivot_numbers_are_masked() -> None:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    definition = (
        f'<pivotCacheDefinition {ns}><cacheFields count="1"><cacheField name="金額">'
        f'<sharedItems containsSemiMixedTypes="0" containsString="0" containsNumber="1">'
        f'<n v="{fx.AMOUNT}"/><n v="7"/></sharedItems></cacheField></cacheFields>'
        "</pivotCacheDefinition>"
    )
    data = _add_part(fx.xlsx_file(), "xl/pivotCache/pivotCacheDefinition1.xml", definition)
    masked = zipfile.ZipFile(io.BytesIO(mask_bytes("a.xlsx", data, MAPPINGS).data))
    xml = masked.read("xl/pivotCache/pivotCacheDefinition1.xml").decode()
    assert fx.AMOUNT not in xml
    assert '<s v="[AMOUNT_001]"/><n v="7"/>' in xml
    assert 'containsMixedTypes="1"' in xml


def test_ids_and_phone_numbers_in_unread_parts_are_leaks() -> None:
    code = [MappingEntry(token="[ID_001]", original="A0012345", type=T.ORG)]
    data = _add_part(fx.docx_file(), "word/unknown.xml", "<x><y>A0012345</y></x>")
    with pytest.raises(LeakError):
        mask_bytes("a.docx", data, code)
    data = _add_part(fx.docx_file(), "word/unknown.xml", f"<x><y>{fx.PHONE}</y></x>")
    with pytest.raises(LeakError):
        mask_bytes("a.docx", data, MAPPINGS)


def test_embedded_objects_are_refused() -> None:
    data = _add_part(fx.docx_file(), "word/embeddings/oleObject1.bin", "x")
    with pytest.raises(FormatError, match="埋め込みファイル"):
        mask_bytes("a.docx", data, MAPPINGS)


def test_chart_data_is_removed() -> None:
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    prs = Presentation(io.BytesIO(fx.pptx_file()))
    chart_data = CategoryChartData()  # type: ignore[no-untyped-call]
    chart_data.categories = ["春", "夏"]
    chart_data.add_series("件数", (1, 2))  # type: ignore[no-untyped-call]
    slide = prs.slides[0]
    slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1), Inches(4), Inches(3), chart_data
    )
    buf = io.BytesIO()
    prs.save(buf)
    masked = mask_bytes("a.pptx", buf.getvalue(), MAPPINGS)
    assert any("グラフのデータ" in n for n in masked.notices)
    z = zipfile.ZipFile(io.BytesIO(masked.data))
    assert not [n for n in z.namelist() if "/embeddings/" in n]
    raw = _all_xml(masked.data)
    assert "externalData" not in raw and "relationships/package" not in raw
    Presentation(io.BytesIO(masked.data))


def test_watermarks_and_form_fields_are_masked() -> None:
    v = 'xmlns:v="urn:schemas-microsoft-com:vml"'
    mark = (
        f'<w:p><w:r><w:pict><v:shape {v} alt="秘密 {fx.NOTE}">'
        f'<v:textpath string="社外秘 {fx.AUTHOR}"/></v:shape></w:pict></w:r></w:p>'
        "<w:sdt><w:sdtPr><w:dropDownList>"
        f'<w:listItem w:displayText="{fx.REVIEWER}" w:value="{fx.REVIEWER}"/>'
        "</w:dropDownList></w:sdtPr><w:sdtContent><w:p><w:r><w:t>a</w:t></w:r></w:p>"
        "</w:sdtContent></w:sdt>"
    )
    data = _docx_with(mark)
    text = extract_bytes("a.docx", data).text
    for word in (fx.NOTE, fx.AUTHOR, fx.REVIEWER):
        assert word in text
    raw = _all_xml(mask_bytes("a.docx", data, MAPPINGS).data)
    for word in (fx.NOTE, fx.AUTHOR, fx.REVIEWER):
        assert word not in raw


def test_restored_numbers_are_numbers_again() -> None:
    masked = mask_bytes("a.xlsx", fx.xlsx_file(), MAPPINGS).data
    restored, _ = restore_bytes("m.xlsx", masked, MAPPINGS)
    values = [
        c.value for ws in load_workbook(io.BytesIO(restored)) for row in ws.iter_rows() for c in row
    ]
    assert int(fx.AMOUNT) in values
    assert fx.AMOUNT not in values


# --- 7周目（最後）のレビューの指摘


def test_hex_ids_in_settings_are_not_leaks() -> None:
    abc = [MappingEntry(token="[ORG_009]", original="ABC", type=T.ORG)]
    data = fx.patch(
        fx.docx_paragraphs("ABC社"),
        "word/settings.xml",
        lambda x: x.replace(
            "</w:settings>", '<w:rsids><w:rsid w:val="00ABC123"/></w:rsids></w:settings>'
        ),
    )
    assert "00ABC123" in _all_xml(data)
    mask_bytes("a.docx", data, abc)


def test_number_formats_are_checked() -> None:
    fmt = (
        f'<numFmts count="1"><numFmt numFmtId="200" formatCode="#,##0&quot;円（{fx.PERSON}）'
        '&quot;"/></numFmts>'
    )
    data = _xlsx_with("xl/styles.xml", lambda x: re.sub(r"(<styleSheet[^>]*>)", r"\1" + fmt, x))
    with pytest.raises(LeakError):
        mask_bytes("a.xlsx", data, MAPPINGS)


def test_positions_and_string_indexes_are_not_leaks() -> None:
    number = [MappingEntry(token="[AMOUNT_009]", original="12345", type=T.AMOUNT)]
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml",
        lambda x: x.replace(
            "</sheetData>", '<row r="9"><c r="A9" t="s"><v>12345</v></c></row></sheetData>'
        ),
    )
    xdr = 'xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"'
    data = _add_part(
        data, "xl/drawings/unknown.xml", f"<x {xdr}><xdr:colOff>12345</xdr:colOff></x>"
    )
    mask_bytes("a.xlsx", data, number)


def test_new_chart_types_lose_their_data_link() -> None:
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    prs = Presentation(io.BytesIO(fx.pptx_file()))
    chart_data = CategoryChartData()  # type: ignore[no-untyped-call]
    chart_data.categories = ["春"]
    chart_data.add_series("件数", (1,))  # type: ignore[no-untyped-call]
    prs.slides[0].shapes.add_chart(
        XL_CHART_TYPE.PIE, Inches(1), Inches(1), Inches(3), Inches(3), chart_data
    )
    buf = io.BytesIO()
    prs.save(buf)
    cx = "http://schemas.microsoft.com/office/drawing/2014/chartex"
    # 新しいグラフ（chartEx）の cx:externalData を、同じ関係を指す形でまねる
    data = fx.patch(
        buf.getvalue(),
        next(n for n in zipfile.ZipFile(buf).namelist() if re.search(r"charts/chart\d+\.xml$", n)),
        lambda x: x.replace("<c:externalData", f'<cx:externalData xmlns:cx="{cx}"', 1).replace(
            "</c:externalData>", "</cx:externalData>", 1
        ),
    )
    raw = _all_xml(mask_bytes("a.pptx", data, MAPPINGS).data)
    assert "externalData" not in raw


def test_long_text_numbers_stay_text_after_restore() -> None:
    card = [MappingEntry(token="[ID_009]", original="4111111111111111", type=T.ORG)]
    data = _xlsx_with(
        "xl/worksheets/sheet3.xml",
        lambda x: x.replace(
            "</sheetData>",
            '<row r="9"><c r="A9" t="inlineStr"><is><t>4111111111111111</t></is></c></row>'
            "</sheetData>",
        ),
    )
    restored, _ = restore_bytes("m.xlsx", mask_bytes("a.xlsx", data, card).data, card)
    raw = _all_xml(restored)
    cell = re.search(r'<c r="A9"[^>]*>.*?</c>', raw)
    assert cell is not None
    assert 't="inlineStr"' in cell[0] and "4111111111111111</t>" in cell[0]


def test_too_long_headers_are_refused() -> None:
    names = [
        MappingEntry(token=f"[PERSON_{i:03}]", original=f"名前{chr(0x4E00 + i)}", type=T.PERSON)
        for i in range(100, 130)
    ]
    header = "&amp;C" + "、".join(m.original for m in names)  # 約120文字 → トークンで約390文字
    data = _xlsx_with(
        "xl/worksheets/sheet1.xml",
        lambda x: re.sub(r"<oddHeader>.*?</oddHeader>", f"<oddHeader>{header}</oddHeader>", x),
    )
    with pytest.raises(FormatError, match="ヘッダー・フッター"):
        mask_bytes("a.xlsx", data, names)
