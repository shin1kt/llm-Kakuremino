"""Excel（.xlsx）。実装計画 §8.6。"""

import re
from dataclasses import dataclass, field

from lxml import etree

from kakuremino.formats.base import FormatError
from kakuremino.formats.office.common import (
    Content,
    drawing_pieces,
    drop_part,
    drop_relationship,
    q,
    read_common,
)
from kakuremino.formats.office.package import BROKEN, OFFICE_REL, Package
from kakuremino.formats.office.pieces import (
    LITERAL,
    Piece,
    Slot,
    coded_piece,
    literal_piece,
    piece_changed,
    text_piece,
)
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
NUMBER_TO_TEXT = (
    "数値・日付のセル{n}件を、トークンにしたため文字列にしました。計算に使っているセルでは、"
    "数式の結果が変わります。"
)
EXTERNAL = "ほかのブックへのリンクがあります。リンク先の値（キャッシュ）は確かめていません。"
SHEET_CUT = (
    "シート名{n}件が、トークンにすると31文字を超えたため、後ろを切りました。"
    "切った部分は復元でもどりません。"
)


# Excel の文字数の上限。トークンは元の語より長いので、マスクすると超えることがある
TEXT_MAX = 255
MESSAGE_LIMITS = {"promptTitle": 32, "errorTitle": 32, "prompt": TEXT_MAX, "error": TEXT_MAX}
MESSAGE_CUT = (
    "入力規則のメッセージ{n}件が、トークンにすると Excel の文字数の上限を超えたため、"
    "後ろを切りました。切った部分は復元でもどりません。"
)
TOO_LONG = (
    "{what}が、トークンにすると Excel の文字数の上限（{limit}文字）を超えるため、"
    "マスク済みファイルを作れません。元のファイルで{what}を短くしてください"
)


@dataclass
class Book:
    """書きかえのあとで、シート名の変更や数値のセルの扱いを直すための情報。"""

    workbook: str
    sheets: dict[str, etree._Element] = field(default_factory=dict)
    old_names: list[str] = field(default_factory=list)
    # 数値・日付のセル（セル, 値の部分, 種類 "n" か "d"）
    cells: list[tuple[etree._Element, Piece, str]] = field(default_factory=list)
    # セル内の文字列（セル, 値の部分, 書きかえる前の文字）。復元で数値・日付にもどすため
    inline: list[tuple[etree._Element, Piece, str]] = field(default_factory=list)
    # ピボットテーブルのキャッシュの数値・日付の項目
    pivot_items: list[tuple[etree._Element, Piece]] = field(default_factory=list)
    # テーブルの列（テーブルの名前と表示名, 列の要素, 書きかえる前の列名）
    columns: list[tuple[tuple[str, ...], etree._Element, str]] = field(default_factory=list)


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


def read(pkg: Package, refs: bool = True) -> tuple[Content, Book]:
    """refs が False なら、セル番地（A12 など）を書かない。もれチェックで、番地の数字が
    マスクした数値に当たらないようにするため。"""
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
        content.body.append(_read_sheet(pkg, target, strings, content, book, refs))
    _read_other(pkg, content, book)
    _read_formulas(pkg, content, book)
    read_common(pkg, content)
    if any(n.startswith("xl/externalLinks/") for n in pkg.names):
        content.notices.append(EXTERNAL)
    return content, book


def _read_sheet(
    pkg: Package, part: str, strings: list[str], content: Content, book: Book, refs: bool = True
) -> str:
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
            book.inline.append((c, piece, piece.text))
            value = piece.text
        elif kind in ("n", "str", "d") and v is not None:
            value = v.text or ""
            if kind in ("n", "d") and f is None:
                piece = text_piece(v)
                content.pieces.append(piece)
                book.cells.append((c, piece, kind))
            elif kind == "str" and f is None:
                # 配列数式の結果が入ったセル（数式は左上のセルにだけある）
                content.pieces.append(text_piece(v))
        if value.strip():
            shown = " ".join(value.split())
            # 番地を書かないときも、行の頭に記号を置き、別々のセルにまたがって語ができないようにする
            lines.append(f"{ref}: {shown}" if refs else f"- {shown}")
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
    for rule in root.iter(q(S, "cfRule"), q(X14, "cfRule")):
        if rule.get("text"):
            content.pieces.append(text_piece(rule, "text"))
            content.extra("条件付き書式の文字", rule.get("text", ""))
    for link in root.iter(q(S, "hyperlink")):
        for attr, label in (("display", "リンクの表示"), ("tooltip", "リンクのヒント")):
            if link.get(attr):
                content.pieces.append(text_piece(link, attr))
                content.extra(label, link.get(attr, ""))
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
                    content.extra(_comment_label(comment, refs), piece.text)
        elif typ.endswith("/threadedComment"):
            for comment in pkg.xml(target).iter(q(TC, "threadedComment")):
                body = comment.find(q(TC, "text"))
                if body is not None:
                    content.pieces.append(text_piece(body))
                    content.extra(_comment_label(comment, refs), body.text or "")
    return "\n".join(lines)


def _comment_label(comment: etree._Element, refs: bool) -> str:
    return f"コメント（{comment.get('ref', '')}）" if refs else "コメント"


def _read_filters(root: etree._Element, content: Content) -> None:
    """フィルターで選んだ値。セルの値の写しが入っている。"""
    for el in root.iter(q(S, "filter"), q(S, "customFilter")):
        if el.get("val"):
            content.pieces.append(text_piece(el, "val"))
            content.extra("フィルターの値", el.get("val", ""))


def _read_formulas(pkg: Package, content: Content, book: Book) -> None:
    """数式の中の文字列（「"山田"&A1」や、入力規則の選択肢の一覧）。

    「"」で囲んだ部分だけを書きかえの対象にする。参照や数字は書きかえない。
    """
    formulas = _formulas(pkg, book) + list(pkg.xml(book.workbook).iter(q(S, "definedName")))
    for el in formulas:
        if '"' not in (el.text or ""):
            continue
        piece = literal_piece(el)
        content.pieces.append(piece)
        for slot in piece.slots:
            if slot.fixed is None and any(c.isalpha() for c in slot.text):
                content.extra("数式の中の文字列", slot.text.replace('""', '"'))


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
        names = tuple(n for n in (table.get("name"), table.get("displayName")) if n)
        for col in table.iter(q(S, "tableColumn")):
            # 見出しに改行があると、列名には「_x000a_」の形で入る
            content.pieces.append(Piece([Slot(col, "name", x_escaped=True)]))
            book.columns.append((names, col, col.get("name", "")))
        _read_filters(table, content)
    # ピボットテーブルの項目名
    for name in pkg.xml_parts("xl/pivotTables/"):
        pivot = pkg.xml(name)
        for el, attr in [
            *((e, "n") for e in pivot.iter(q(S, "item"))),
            *((e, "name") for e in pivot.iter(q(S, "pivotField"), q(S, "dataField"))),
        ]:
            if el.get(attr):
                content.pieces.append(text_piece(el, attr))
                content.extra("ピボットテーブルの項目名", el.get(attr, ""))
    # ピボットテーブルのキャッシュには、元のセルの値の写しが入っている
    for name in pkg.xml_parts("xl/pivotCache/"):
        for el in pkg.xml(name).iter(q(S, "s")):
            content.pieces.append(text_piece(el, "v"))
        for el in pkg.xml(name).iter(q(S, "n"), q(S, "d")):
            parent = el.getparent()
            if parent is not None and parent.tag == q(S, "sharedItems"):
                piece = text_piece(el, "v")
                content.pieces.append(piece)
                book.pivot_items.append((el, piece))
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


def _rename_references(pkg: Package, book: Book, renames: dict[str, str]) -> None:
    if not renames:
        return
    # すべての名前を1回の置き換えで変える（ある変更の結果を、別の変更がまた変えないように）
    olds = sorted(renames, key=len, reverse=True)
    quoted = "|".join(re.escape(o.replace("'", "''")) for o in olds)
    bare = "|".join(re.escape(o) for o in olds)
    pattern = re.compile(rf"(?:'(?P<q>{quoted})'|(?<![\w.'\]])(?P<b>{bare}))!")

    def repl(m: re.Match[str]) -> str:
        old = m["q"].replace("''", "'") if m["q"] is not None else m["b"]
        return "'" + renames[old].replace("'", "''") + "'!"

    def fix(text: str) -> str:
        return pattern.sub(repl, text)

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
        (tables, _escape_column(old), _escape_column(col.get("name", "")))
        for tables, col, old in book.columns
        if col.get("name", "") != old
    ]
    if not renames:
        return
    for el in _formulas(pkg, book):
        text = el.text or ""
        for tables, old, new in renames:
            near = any(t in text for t in tables)
            if not near and "[@" not in text and "[#This Row]" not in text:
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
    for cell, piece, kind in book.cells:
        v = piece.slots[0].element
        if v.getparent() is None or not piece_changed(piece):
            continue
        value = v.text or ""
        if kind == "n" and (number := _number(value)) is not None:
            v.text = number
            continue
        # 数値・日付をトークンにしたセルは、文字列のセルにする
        converted += 1
        cell.remove(v)
        cell.set("t", "inlineStr")
        inline = etree.SubElement(cell, q(S, "is"))
        etree.SubElement(inline, q(S, "t")).text = value
    if converted and masking:
        notices.append(NUMBER_TO_TEXT.format(n=converted))
    if not masking:
        _restore_numbers(book)
    if masking:
        notices += _check_limits(pkg, book)
    # 数式の結果（キャッシュ）は、元の文字（マスクのとき）やトークン（復元のとき）の写しなので
    # 消して、開いたときに計算しなおさせる
    _drop_formula_results(pkg, book)
    if masking:
        _drop_copies(pkg, book)
    return notices


_CANONICAL_NUMBER = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[Ee][+-]?\d+)?")
# Excel が数値として正しく持てるけた数。カード番号のような長い番号は文字列のままにする
_NUMBER_DIGITS = 15


def _restore_numbers(book: Book) -> None:
    """マスクで文字列にした数値のセルを、復元したら数値のセルにもどす。

    トークンだけが入っていたセルで、もどした文字が Excel の書く数値の形のものに限る
    （「0312…」のような先頭が 0 の番号や、16けた以上の番号は文字列のままにする）。
    Excel の日付は数値のセルなので、これでもどる。"""
    for cell, piece, before in book.inline:
        inline = cell.find(q(S, "is"))
        if inline is None or not piece_changed(piece):
            continue
        if not FUZZY_TOKEN.fullmatch(before.strip()):
            continue
        value = piece.text.strip()
        digits = sum(c.isdigit() for c in re.split("[Ee]", value)[0])
        if not _CANONICAL_NUMBER.fullmatch(value) or digits > _NUMBER_DIGITS:
            continue
        cell.attrib.pop("t", "")
        v = etree.Element(q(S, "v"))
        v.text = value
        inline.addprevious(v)
        cell.remove(inline)


def _check_limits(pkg: Package, book: Book) -> list[str]:
    """Excel の文字数の上限を確かめる。超えると、Excel が開くときに修復を求めて消してしまう。

    入力規則のメッセージは後ろを切る。数式の中の文字列（入力規則の選択肢の一覧を含む）と
    ヘッダー・フッターは、切ると意味が変わるので、ファイルを作らない。"""
    for el in _formulas(pkg, book) + list(pkg.xml(book.workbook).iter(q(S, "definedName"))):
        for m in LITERAL.finditer(el.text or ""):
            if len(m[1].replace('""', '"')) > TEXT_MAX:
                raise FormatError(
                    TOO_LONG.format(what="数式や入力規則の中の文字列", limit=TEXT_MAX)
                )
    cut = 0
    for root in book.sheets.values():
        for hf in root.iter(q(S, "headerFooter")):
            if any(len(el.text or "") > TEXT_MAX for el in hf):
                raise FormatError(TOO_LONG.format(what="ヘッダー・フッター", limit=TEXT_MAX))
        for validation in root.iter(q(S, "dataValidation"), q(X14, "dataValidation")):
            for attr, limit in MESSAGE_LIMITS.items():
                value = validation.get(attr) or ""
                if len(value) > limit:
                    validation.set(attr, _cut(value, limit))
                    cut += 1
    return [MESSAGE_CUT.format(n=cut)] if cut else []


def _drop_formula_results(pkg: Package, book: Book) -> None:
    for root in book.sheets.values():
        for cell in root.iter(q(S, "c")):
            if cell.find(q(S, "f")) is None:
                continue
            v = cell.find(q(S, "v"))
            if v is not None:
                cell.remove(v)
            if "t" in cell.attrib:
                del cell.attrib["t"]
    _recalculate_on_load(pkg.xml(book.workbook))


def _drop_copies(pkg: Package, book: Book) -> None:
    """ふりがな・PC のフォルダの場所・ピボットテーブルのデータの写しを消す。"""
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
    _drop_local_info(pkg.xml(book.workbook))
    # ピボットテーブルは、開いたときに元のセルから作りなおさせる。数値・日付の写しは
    # トークンに置き換えられないので、データの写し（records）の部品と最小・最大の値を消し、
    # 定義も「データを保存していない」形にする（件数が食いちがうと Excel が修復を求めるため）
    for name in pkg.xml_parts("xl/pivotCache/pivotCacheDefinition"):
        definition = pkg.xml(name)
        definition.set("refreshOnLoad", "1")
        definition.set("saveData", "0")
        definition.attrib.pop("recordCount", "")
        for rid, (typ, target, external) in pkg.rels(name).items():
            if typ.endswith("/pivotCacheRecords") and not external:
                drop_part(pkg, target)
                drop_relationship(pkg, name, rid)
        definition.attrib.pop(q(OFFICE_REL, "id"), "")
        for items in definition.iter(q(S, "sharedItems")):
            for attr in ("minValue", "maxValue", "minDate", "maxDate"):
                items.attrib.pop(attr, "")
    # 数値・日付の項目をトークンにしたものは、文字列の項目にする（順番は変えない。
    # ピボットテーブルは項目を番号で指すため）
    for el, piece in book.pivot_items:
        if piece_changed(piece) and _number(piece.text) is None:
            el.tag = q(S, "s")
            shared = el.getparent()
            if shared is not None:
                for attr in ("containsSemiMixedTypes", "containsString", "containsNonDate"):
                    shared.attrib.pop(attr, "")
                if any(c.tag in (q(S, "n"), q(S, "d")) for c in shared):
                    shared.set("containsMixedTypes", "1")
    # 定義から参照されていない records が残っていれば、それも消す
    for name in pkg.xml_parts("xl/pivotCache/pivotCacheRecords"):
        drop_part(pkg, name)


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
