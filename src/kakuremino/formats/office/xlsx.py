"""Excel（.xlsx）。実装計画 §8.6。"""

import re
from dataclasses import dataclass, field

from lxml import etree

from kakuremino.formats.base import FormatError
from kakuremino.formats.office.common import Content, drawing_pieces, q, read_common
from kakuremino.formats.office.package import BROKEN, OFFICE_REL, Package
from kakuremino.formats.office.pieces import Piece, Slot, coded_piece, text_piece
from kakuremino.tokens import FUZZY_TOKEN

S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
TC = "http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments"
X15AC = "http://schemas.microsoft.com/office/spreadsheetml/2010/11/ac"
X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
XM = "http://schemas.microsoft.com/office/excel/2006/main"

# ヘッダー・フッターの書式コード（&L・&"フォント名"・&12 など）
HEADER_CODE = re.compile(r'&(?:"[^"]*"|\d+|K[0-9A-Fa-f]{6}|K\d\d[+-]\d{3}|.)', re.S)
# シート名に使えない文字は、全角にする
_SHEET_CHARS = str.maketrans({c: chr(ord(c) + 0xFEE0) for c in "[]:*?/\\"})
SHEET_NAME_MAX = 31
_LITERAL = re.compile(r'"((?:[^"]|"")+)"')

NUMBER_TO_TEXT = (
    "数値のセル{n}件を、トークンにしたため文字列にしました。計算に使っているセルでは、"
    "数式の結果が変わります。"
)
FORMULA_TEXT = (
    "数式の中に文字列が{n}件あります。数式の中はマスクしません。秘匿情報が入っていないか"
    "確かめてください。"
)
EXTERNAL = "ほかのブックへのリンクがあります。リンク先の値（キャッシュ）は確かめていません。"
SHEET_CUT = (
    "シート名{n}件が、トークンにすると31文字を超えたため、後ろを切りました。"
    "切った部分は復元でもどりません。"
)


@dataclass
class Book:
    """書きかえのあとで、シート名の変更や数値のセルの扱いを直すための情報。"""

    workbook: str
    sheets: dict[str, etree._Element] = field(default_factory=dict)
    old_names: list[str] = field(default_factory=list)
    numbers: list[tuple[etree._Element, Piece]] = field(default_factory=list)
    # テーブルの列（テーブル名, 列の要素, 書きかえる前の列名）
    columns: list[tuple[str, etree._Element, str]] = field(default_factory=list)


def _string_piece(si: etree._Element) -> Piece:
    """共有文字列（si）やセル内の文字列（is）。ふりがな（rPh）は対象にしない。"""
    slots = []
    for el in si:
        if el.tag == q(S, "t"):
            slots.append(Slot(el, preserve=True))
        elif el.tag == q(S, "r"):
            t = el.find(q(S, "t"))
            if t is not None:
                slots.append(Slot(t, preserve=True))
    return Piece(slots)


def _column(ref: str) -> str:
    return "".join(c for c in ref if c.isalpha())


def read(pkg: Package) -> tuple[Content, Book]:
    content = Content()
    workbook = next(
        (t for typ, t, ext in pkg.rels("").values() if typ.endswith("/officeDocument") and not ext),
        "xl/workbook.xml",
    )
    if not pkg.has(workbook):
        raise FormatError(BROKEN)
    book = Book(workbook)
    rels = pkg.rels(workbook)
    strings: list[str] = []
    for typ, target, _ in rels.values():
        if typ.endswith("/sharedStrings") and pkg.has(target):
            for si in pkg.xml(target).iter(q(S, "si")):
                piece = _string_piece(si)
                strings.append(piece.text)
                content.pieces.append(piece)
        elif typ.endswith("/person") and pkg.has(target):
            for person in pkg.xml(target).iter(q(TC, "person")):
                content.extra("コメントの作成者", person.get("displayName", ""))
                content.pieces.append(text_piece(person, "displayName"))

    for sheet in pkg.xml(workbook).iter(q(S, "sheet")):
        name = sheet.get("name", "")
        book.old_names.append(name)
        content.pieces.append(text_piece(sheet, "name"))
        _typ, target, _ = rels.get(sheet.get(q(OFFICE_REL, "id"), ""), ("", "", False))
        if not target.endswith(".xml") or not pkg.has(target) or "worksheet" not in _typ:
            content.body.append(f"## {name}")
            continue
        book.sheets[name] = pkg.xml(target)
        content.body.append(f"## {name}")
        content.body.append(_read_sheet(pkg, target, strings, content, book))
    _read_other(pkg, content, book)
    read_common(pkg, content)
    if any(n.startswith("xl/externalLinks/") for n in pkg.names):
        content.notices.append(EXTERNAL)
    return content, book


def _read_sheet(pkg: Package, part: str, strings: list[str], content: Content, book: Book) -> str:
    root = pkg.xml(part)
    lines = []
    for c in root.iter(q(S, "c")):
        kind, ref = c.get("t", "n"), c.get("r", "")
        v, f, inline = c.find(q(S, "v")), c.find(q(S, "f")), c.find(q(S, "is"))
        value = ""
        if kind == "s" and v is not None and (v.text or "").strip().isdigit():
            index = int(v.text or "")
            value = strings[index] if index < len(strings) else ""
        elif kind == "inlineStr" and inline is not None:
            piece = _string_piece(inline)
            content.pieces.append(piece)
            value = piece.text
        elif kind in ("n", "str", "d") and v is not None:
            value = v.text or ""
            if kind == "n" and f is None:
                piece = text_piece(v)
                content.pieces.append(piece)
                book.numbers.append((c, piece))
            elif kind == "str" and f is None:
                # 配列数式の結果が入ったセル（数式は左上のセルにだけある）
                content.pieces.append(text_piece(v))
        if value.strip():
            lines.append(f"{ref}: {' '.join(value.split())}")
    for hf in root.iter(q(S, "headerFooter")):
        for el in hf:
            piece = coded_piece(el, HEADER_CODE)
            content.pieces.append(piece)
            shown = " ".join(s.text for s in piece.slots if s.fixed is None)
            content.extra("ヘッダー・フッター", shown)
    _read_filters(root, content)
    for validation in root.iter(q(S, "dataValidation"), q(X14, "dataValidation")):
        for attr in ("promptTitle", "prompt", "errorTitle", "error"):
            if validation.get(attr):
                content.pieces.append(text_piece(validation, attr))
                content.extra("入力規則のメッセージ", validation.get(attr, ""))
        for formula in validation.iter(q(S, "formula1"), q(XM, "f")):
            _read_literal(formula, "入力規則の選択肢", content)
    for typ, target, ext in pkg.rels(part).values():
        if ext or not pkg.has(target):
            continue
        if typ.endswith("/comments"):
            comments = pkg.xml(target)
            for author in comments.iter(q(S, "author")):
                content.extra("コメントの作成者", author.text or "")
                content.pieces.append(text_piece(author))
            for comment in comments.iter(q(S, "comment")):
                body = comment.find(q(S, "text"))
                if body is not None:
                    piece = _string_piece(body)
                    content.pieces.append(piece)
                    content.extra(f"コメント（{comment.get('ref', '')}）", piece.text)
        elif typ.endswith("/threadedComment"):
            for comment in pkg.xml(target).iter(q(TC, "threadedComment")):
                body = comment.find(q(TC, "text"))
                if body is not None:
                    content.pieces.append(text_piece(body))
                    content.extra(f"コメント（{comment.get('ref', '')}）", body.text or "")
    return "\n".join(lines)


def _read_filters(root: etree._Element, content: Content) -> None:
    """フィルターで選んだ値。セルの値の写しが入っている。"""
    for el in root.iter(q(S, "filter"), q(S, "customFilter")):
        if el.get("val"):
            content.pieces.append(text_piece(el, "val"))
            content.extra("フィルターの値", el.get("val", ""))


def _read_literal(el: etree._Element, label: str, content: Content) -> None:
    """数式が文字列だけ（「"山田,鈴木"」のような選択肢の一覧）なら、書きかえの対象にする。

    参照（「$A$1」）を含む数式は、数字の置き換えで壊れるので対象にしない。
    """
    text = (el.text or "").strip()
    if len(text) >= 2 and text[0] == text[-1] == '"' and '"' not in text[1:-1].replace('""', ""):
        content.pieces.append(text_piece(el))
        content.extra(label, text[1:-1])


def _read_other(pkg: Package, content: Content, book: Book) -> None:
    lines = []
    for name in pkg.xml_parts("xl/drawings/drawing"):
        for piece in drawing_pieces(pkg.xml(name)):
            content.pieces.append(piece)
            lines.append(piece.text)
    content.section("図形の文字", lines)
    # テーブルの列名は見出しのセルと同じでないといけないので、セルといっしょに書きかえる
    for name in pkg.xml_parts("xl/tables/"):
        table = pkg.xml(name)
        for col in table.iter(q(S, "tableColumn")):
            content.pieces.append(text_piece(col, "name"))
            book.columns.append((table.get("name", ""), col, col.get("name", "")))
        _read_filters(table, content)
    # ピボットテーブルの項目名
    for name in pkg.xml_parts("xl/pivotTables/"):
        for item in pkg.xml(name).iter(q(S, "item")):
            if item.get("n"):
                content.pieces.append(text_piece(item, "n"))
                content.extra("ピボットテーブルの項目名", item.get("n", ""))
    # ピボットテーブルのキャッシュには、元のセルの値の写しが入っている
    for name in pkg.xml_parts("xl/pivotCache/"):
        for el in pkg.xml(name).iter(q(S, "s")):
            content.pieces.append(text_piece(el, "v"))
        for el in pkg.xml(name).iter(q(S, "cacheField")):
            content.pieces.append(text_piece(el, "name"))


def _cut(name: str, limit: int) -> str:
    """limit 文字までに切る。トークンの途中では切らない（復元できなくなるため）。"""
    if len(name) <= limit:
        return name
    cut = limit
    for m in FUZZY_TOKEN.finditer(name):
        if m.start() < cut < m.end():
            cut = m.start()
    return name[:cut]


def _sheet_name(name: str, used: set[str]) -> tuple[str, bool]:
    """シート名に使える形にする。後ろを切ったら True も返す。"""
    clean = name.translate(_SHEET_CHARS).strip("'")
    new = _cut(clean, SHEET_NAME_MAX) or "Sheet"
    n = 2
    while new.lower() in used:
        suffix = f"({n})"
        new = _cut(clean, SHEET_NAME_MAX - len(suffix)) + suffix
        n += 1
    used.add(new.lower())
    return new, len(new) < len(clean)


def _ref_pattern(name: str) -> re.Pattern[str]:
    quoted = re.escape(name.replace("'", "''"))
    return re.compile(rf"(?:'{quoted}'|(?<![\w.'\]]){re.escape(name)})!")


def _rename_references(pkg: Package, book: Book, renames: dict[str, str]) -> None:
    if not renames:
        return
    patterns = [
        (_ref_pattern(old), "'" + new.replace("'", "''") + "'!") for old, new in renames.items()
    ]

    def fix(text: str) -> str:
        for pattern, repl in patterns:
            # 新しい名前の「\」を、グループの参照と解釈させない
            text = pattern.sub(repl.replace("\\", "\\\\"), text)
        return text

    formulas = _formulas(pkg, book)
    formulas.extend(pkg.xml(book.workbook).iter(q(S, "definedName")))
    for name in pkg.xml_parts("xl/charts/"):
        formulas.extend(pkg.xml(name).iter(q(C, "f")))
    for el in formulas:
        if el.text:
            el.text = fix(el.text)
    # シートの中のリンク（「目次」シートから各シートへのリンクなど）
    for root in book.sheets.values():
        for link in root.iter(q(S, "hyperlink")):
            if location := link.get("location"):
                link.set("location", fix(location))
    for name in pkg.xml_parts("xl/pivotCache/pivotCacheDefinition"):
        for src in pkg.xml(name).iter(q(S, "worksheetSource")):
            if src.get("sheet") in renames:
                src.set("sheet", renames[src.get("sheet", "")])


def _formulas(pkg: Package, book: Book) -> list[etree._Element]:
    """数式の入る要素（セル・名前の定義・入力規則・条件付き書式・グラフ・テーブルの列）。"""
    formulas: list[etree._Element] = []
    for root in book.sheets.values():
        formulas.extend(
            root.iter(q(S, "f"), q(S, "formula"), q(S, "formula1"), q(S, "formula2"), q(XM, "f"))
        )
    for name in pkg.xml_parts("xl/tables/"):
        formulas.extend(
            pkg.xml(name).iter(q(S, "calculatedColumnFormula"), q(S, "totalsRowFormula"))
        )
    return formulas


def _escape_column(name: str) -> str:
    """構造化参照の列名で、記号の前に「'」をつける。"""
    return re.sub(r"(['#\[\]])", r"'\1", name)


def _rename_columns(pkg: Package, book: Book) -> None:
    """テーブルの列名を変えたら、数式の構造化参照（Table1[列名]・[@列名]）も書きかえる。"""
    renames = [
        (table, _escape_column(old), _escape_column(col.get("name", "")))
        for table, col, old in book.columns
        if col.get("name", "") != old
    ]
    if not renames:
        return
    for el in _formulas(pkg, book):
        text = el.text or ""
        for table, old, new in renames:
            if table not in text and "[@" not in text and "[#This Row]" not in text:
                continue
            text = text.replace(f"[@{old}]", f"[@[{new}]]").replace(f"[{old}]", f"[{new}]")
        el.text = text or el.text


def _number(text: str) -> str | None:
    plain = text.replace(",", "").strip()
    try:
        float(plain)
    except ValueError:
        return None
    return plain


def after_edit(pkg: Package, content: Content, book: Book, masking: bool) -> list[str]:
    notices: list[str] = []
    sheets = list(pkg.xml(book.workbook).iter(q(S, "sheet")))
    pairs = list(zip(sheets, book.old_names, strict=True))
    used = {old.lower() for sheet, old in pairs if sheet.get("name") == old}
    renames: dict[str, str] = {}
    cut = 0
    for sheet, old in pairs:
        if sheet.get("name") != old:
            new, shortened = _sheet_name(sheet.get("name", ""), used)
            cut += shortened
            sheet.set("name", new)
            renames[old] = new
    if cut and masking:
        notices.append(SHEET_CUT.format(n=cut))
    _rename_references(pkg, book, renames)
    _rename_columns(pkg, book)

    converted = 0
    for cell, piece in book.numbers:
        v = piece.slots[0].element
        if v.getparent() is None:
            continue
        value = v.text or ""
        if (number := _number(value)) is not None:
            v.text = number
            continue
        # 数値をトークンにしたセルは、文字列のセルにする
        converted += 1
        cell.remove(v)
        cell.set("t", "inlineStr")
        inline = etree.SubElement(cell, q(S, "is"))
        etree.SubElement(inline, q(S, "t")).text = value
    if converted and masking:
        notices.append(NUMBER_TO_TEXT.format(n=converted))
    if masking:
        notices.extend(_drop_caches(pkg, book))
    return notices


def _drop_caches(pkg: Package, book: Book) -> list[str]:
    """数式の結果（キャッシュ）とふりがなを消す。どちらも元の文字の写しが入っている。"""
    literals = 0
    for root in book.sheets.values():
        for cell in root.iter(q(S, "c")):
            f = cell.find(q(S, "f"))
            if f is None:
                continue
            if any(m[1].strip() for m in _LITERAL.finditer(f.text or "")):
                literals += 1
            v = cell.find(q(S, "v"))
            if v is not None:
                cell.remove(v)
            if "t" in cell.attrib:
                del cell.attrib["t"]
    roots = [*book.sheets.values()]
    roots += [
        pkg.xml(t)
        for typ, t, _ in pkg.rels(book.workbook).values()
        if typ.endswith("/sharedStrings") and pkg.has(t)
    ]
    for root in roots:
        for rph in list(root.iter(q(S, "rPh"))):
            parent = rph.getparent()
            if parent is not None:
                parent.remove(rph)
    _recalculate_on_load(pkg.xml(book.workbook))
    _drop_local_info(pkg.xml(book.workbook))
    for name in pkg.xml_parts("xl/pivotCache/pivotCacheDefinition"):
        pkg.xml(name).set("refreshOnLoad", "1")
    return [FORMULA_TEXT.format(n=literals)] if literals else []


def _drop_local_info(workbook: etree._Element) -> None:
    """保存した PC のフォルダの場所（ユーザー名を含む）と、共有の設定のユーザー名を消す。"""
    for path in list(workbook.iter(q(X15AC, "absPath"))):
        node = path
        # mc:AlternateContent に包まれているので、包みごと消す
        while (parent := node.getparent()) is not None and parent is not workbook:
            node = parent
        if node.getparent() is workbook:
            workbook.remove(node)
    for sharing in workbook.iter(q(S, "fileSharing")):
        if sharing.get("userName") is not None:
            sharing.set("userName", "")


# workbook.xml の子要素の順番（calcPr はこれらのあと）
_BEFORE_CALC = ("sheets", "functionGroups", "externalReferences", "definedNames")


def _recalculate_on_load(workbook: etree._Element) -> None:
    calc = workbook.find(q(S, "calcPr"))
    if calc is None:
        calc = etree.Element(q(S, "calcPr"))
        index = max(
            (i for i, el in enumerate(workbook) if el.tag in {q(S, n) for n in _BEFORE_CALC}),
            default=len(workbook) - 1,
        )
        workbook.insert(index + 1, calc)
    calc.set("fullCalcOnLoad", "1")
