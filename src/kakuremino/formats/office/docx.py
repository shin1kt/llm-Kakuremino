"""Word（.docx）。実装計画 §8.5。"""

from collections.abc import Iterator

from lxml import etree

from kakuremino.formats.base import FormatError
from kakuremino.formats.office.common import MC, Content, q, read_common, under
from kakuremino.formats.office.package import BROKEN, Package
from kakuremino.formats.office.pieces import Piece, Slot, text_piece

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W15 = "http://schemas.microsoft.com/office/word/2012/wordml"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

P, T, TBL, TR, TC = (q(W, n) for n in ("p", "t", "tbl", "tr", "tc"))
_SEPARATORS = {q(W, "tab"): "\t", q(W, "br"): "\n", q(W, "cr"): "\n"}
_AUTHORS = (q(W, "author"), q(W15, "author"))
# 属性に入る文字（コンテンツコントロールの選択肢、古い形式のフォームの選択肢・初期値・説明）
_FORM_TEXT = {
    q(W, "listItem"): (q(W, "displayText"), q(W, "value")),
    q(W, "listEntry"): (q(W, "val"),),
    q(W, "default"): (q(W, "val"),),
    q(W, "helpText"): (q(W, "val"),),
    q(W, "statusText"): (q(W, "val"),),
}
_PARTS = {
    "header": "ヘッダー・フッター",
    "footer": "ヘッダー・フッター",
    "footnotes": "脚注",
    "endnotes": "文末脚注",
}
TRACKED = (
    "変更履歴（削除した文字など）が残っています。削除した文字も「本文以外の情報」に出して"
    "置き換えますが、Wordで変更履歴をすべて承諾してから読みこむと確実です。"
)
ALT_CHUNK = (
    "ほかの文書をはめこんだ部分（altChunk）があります。その中の文字は読めないため、"
    "マスク済みファイルは作れません。Wordで開いて保存しなおしてから読みこんでください。"
)


def _nearest_p(element: etree._Element) -> etree._Element | None:
    """element を含むいちばん内側の段落。テキストボックスの中なら、その中の段落になる。"""
    parent = element.getparent()
    while parent is not None and parent.tag != P:
        parent = parent.getparent()
    return parent


def paragraph_piece(p: etree._Element) -> Piece:
    slots = []
    for el in p.iter(T, *_SEPARATORS):
        if _nearest_p(el) is not p:
            continue
        parent = el.getparent()
        # 段落の書式のタブ位置（w:pPr/w:tabs/w:tab）は文字ではない
        if el.tag != T and (parent is None or parent.tag != q(W, "r")):
            continue
        # ふりがな（w:rt）は読まない。マスクしたファイルでは消す
        if el.tag == T and under(el, q(W, "rt")):
            continue
        if el.tag == T:
            slots.append(Slot(el, preserve=True))
        else:
            slots.append(Slot(el, fixed=_SEPARATORS[el.tag]))
    return Piece(slots)


def _shown(p: etree._Element) -> bool:
    # テキストボックスは、新しい形式（mc:Choice）と古い形式（mc:Fallback）の両方に入っている
    return not under(p, q(MC, "Fallback"))


def _paragraphs(p: etree._Element) -> Iterator[str]:
    """段落の文字と、その中のテキストボックスの段落の文字。"""
    yield paragraph_piece(p).text
    for inner in p.iter(P):
        if inner is not p and _shown(inner) and _nearest_p(inner) is p:
            yield from _paragraphs(inner)


def _nearest(element: etree._Element, tag: str) -> etree._Element | None:
    parent = element.getparent()
    while parent is not None and parent.tag != tag:
        parent = parent.getparent()
    return parent


def _cell_text(tc: etree._Element) -> str:
    texts: list[str] = []
    for el in tc:
        texts.extend(_block_lines(el))
    return " ".join(" ".join(t.split()) for t in texts if t.strip()).replace("|", "｜")


def _block_lines(el: etree._Element) -> Iterator[str]:
    if el.tag == P:
        yield from _paragraphs(el)
    elif el.tag == TBL:
        # 行やセルが内容コントロール（w:sdt）に包まれていることがある。入れ子の表の行は除く
        rows = [
            [_cell_text(tc) for tc in tr.iter(TC) if _nearest(tc, TR) is tr]
            for tr in el.iter(TR)
            if _nearest(tr, TBL) is el
        ]
        rows = [r for r in rows if any(r)]
        if rows:
            width = max(len(r) for r in rows)
            out = ["| " + " | ".join(r + [""] * (width - len(r))) + " |" for r in rows]
            out.insert(1, "| " + " | ".join(["---"] * width) + " |")
            yield "\n".join(out)
    else:
        # 内容コントロール（w:sdt）など、段落や表を包む要素
        for child in el:
            yield from _block_lines(child)


def _lines(root: etree._Element) -> list[str]:
    body = root.find(q(W, "body"))
    container = body if body is not None else root
    lines: list[str] = []
    for el in container:
        lines.extend(_block_lines(el))
    return lines


def _join(lines: list[str]) -> str:
    return "\n\n".join(ln for ln in lines if ln.strip())


def _field_codes(root: etree._Element) -> list[Piece]:
    """フィールドのコード。Word は1つのコードを複数の run に分けて書くことがあるので、
    フィールドの始まり（begin）から区切り（separate）までのコードを1つにまとめる。"""
    pieces: list[Piece] = []
    stack: list[list[Slot]] = []
    for el in root.iter(q(W, "fldChar"), q(W, "instrText")):
        if el.tag == q(W, "instrText"):
            if stack:
                stack[-1].append(Slot(el))
            else:
                pieces.append(text_piece(el))
            continue
        kind = el.get(q(W, "fldCharType"))
        if kind == "begin":
            stack.append([])
        elif kind in ("separate", "end") and stack:
            slots = stack[-1]
            if slots:
                pieces.append(Piece(list(slots)))
                slots.clear()
            if kind == "end":
                stack.pop()
    pieces += [Piece(slots) for slots in stack if slots]
    return pieces


def read(pkg: Package) -> Content:
    content = Content()
    main = next(
        (t for typ, t, ext in pkg.rels("").values() if typ.endswith("/officeDocument") and not ext),
        "word/document.xml",
    )
    if not pkg.has(main):
        raise FormatError(BROKEN)
    parts = [main]
    sections: dict[str, list[str]] = {}
    comments = people = None
    for typ, target, external in pkg.rels(main).values():
        kind = typ.rsplit("/", 1)[-1]
        if external or not pkg.has(target):
            continue
        if kind in _PARTS:
            parts.append(target)
            lines = _lines(pkg.xml(target))
            sections.setdefault(_PARTS[kind], []).extend(lines)
        elif kind == "comments":
            comments = target
        elif kind == "people":
            people = target
        elif kind == "aFChunk":
            content.notices.append(ALT_CHUNK)
            content.cannot_mask = ALT_CHUNK

    if people is None and pkg.has("word/people.xml"):
        people = "word/people.xml"
    content.body.append(_join(_lines(pkg.xml(main))))
    for heading, lines in sections.items():
        content.section(heading, lines)

    tracked = False
    for name in parts + [n for n in (comments, people) if n]:
        root = pkg.xml(name)
        for p in root.iter(P):
            content.pieces.append(paragraph_piece(p))
        # フィールドのコード。ハイパーリンクのURL・メールアドレスが入ることがある
        codes = _field_codes(root)
        codes += [text_piece(el, q(W, "instr")) for el in root.iter(q(W, "fldSimple"))]
        for code in codes:
            content.pieces.append(code)
            if "@" in code.text or "://" in code.text:
                content.extra("フィールド", code.text)
        for p in root.iter(P):
            # 変更履歴で削除した文字
            deleted = [Slot(t) for t in p.iter(q(W, "delText")) if _nearest_p(t) is p]
            if deleted:
                piece = Piece(deleted)
                content.pieces.append(piece)
                content.extra("変更履歴で削除した文字", piece.text)
        for link in root.iter(q(W, "hyperlink")):
            if link.get(q(W, "tooltip")):
                content.pieces.append(text_piece(link, q(W, "tooltip")))
                content.extra("リンクのヒント", link.get(q(W, "tooltip"), ""))
        for el in root.iter():
            for attr in _FORM_TEXT.get(el.tag, ()):
                if el.get(attr):
                    content.extra("入力欄・選択肢の文字", el.get(attr) or "")
                    content.pieces.append(text_piece(el, attr))
            for attr in _AUTHORS:
                if el.get(attr) is not None:
                    content.extra("作成者（コメント・変更履歴）", el.get(attr) or "")
                    content.pieces.append(text_piece(el, attr))
            if el.tag in (q(W, "delText"), q(W, "moveFrom")):
                tracked = True
    if comments:
        for comment in pkg.xml(comments).iter(q(W, "comment")):
            text = " ".join(t for p in comment.iter(P) if (t := paragraph_piece(p).text).strip())
            content.extra("コメント", text)
    if tracked:
        content.notices.append(TRACKED)
    read_common(pkg, content)
    return content


def after_mask(pkg: Package, content: Content) -> list[str]:
    # コメント・変更履歴の作成者のイニシャルは、名前から作られるので消す。ふりがなも消す
    for name in pkg.names:
        if name.startswith("word/") and name.endswith(".xml"):
            for el in pkg.xml(name).iter():
                if el.get(q(W, "initials")):
                    el.set(q(W, "initials"), "")
            for rt in pkg.xml(name).iter(q(W, "rt")):
                for t in rt.iter(T):
                    t.text = ""
    return []
