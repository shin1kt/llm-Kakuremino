"""PowerPoint（.pptx）。実装計画 §8.7。"""

from collections.abc import Iterator

from lxml import etree

from kakuremino.formats.base import FormatError
from kakuremino.formats.office.common import A, Content, drawing_piece, q, read_common
from kakuremino.formats.office.package import BROKEN, OFFICE_REL, Package
from kakuremino.formats.office.pieces import text_piece

PML = "http://schemas.openxmlformats.org/presentationml/2006/main"
P188 = "http://schemas.microsoft.com/office/powerpoint/2018/8/main"

# マスター・レイアウトで、スライドに文字がそのまま出るプレースホルダー（フッター）
_SHOWN_PLACEHOLDERS = {"ftr"}
_AUTHOR_PARTS = ("commentAuthors.xml", "authors.xml")
_MASTER_FOLDERS = ("ppt/slideMasters", "ppt/slideLayouts", "ppt/notesMasters", "ppt/handoutMasters")


def _lines(root: etree._Element) -> Iterator[str]:
    """図形の段落を順に。表は Markdown の表にする。"""
    for el in root.iter(q(A, "p"), q(A, "tbl")):
        if el.tag == q(A, "tbl"):
            yield _table(el)
        elif not _in_table(el):
            yield drawing_piece(el).text


def _in_table(el: etree._Element) -> bool:
    parent = el.getparent()
    while parent is not None:
        if parent.tag == q(A, "tbl"):
            return True
        parent = parent.getparent()
    return False


def _table(tbl: etree._Element) -> str:
    rows = []
    for tr in tbl.iter(q(A, "tr")):
        cells = []
        for tc in tr.iter(q(A, "tc")):
            text = " ".join(drawing_piece(p).text for p in tc.iter(q(A, "p")))
            cells.append(" ".join(text.split()).replace("|", "｜"))
        rows.append(cells)
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    out = ["| " + " | ".join(r + [""] * (width - len(r))) + " |" for r in rows]
    out.insert(1, "| " + " | ".join(["---"] * width) + " |")
    return "\n".join(out)


def _placeholder(p: etree._Element) -> str | None:
    """段落を含む図形がプレースホルダーなら、その種類（種類の指定がなければ "body"）。"""
    parent = p.getparent()
    while parent is not None and parent.tag != q(PML, "sp"):
        parent = parent.getparent()
    if parent is None:
        return None
    ph = parent.find(f"{q(PML, 'nvSpPr')}/{q(PML, 'nvPr')}/{q(PML, 'ph')}")
    return None if ph is None else ph.get("type", "body")


def read(pkg: Package) -> Content:
    content = Content()
    main = next(
        (t for typ, t, ext in pkg.rels("").values() if typ.endswith("/officeDocument") and not ext),
        "ppt/presentation.xml",
    )
    if not pkg.has(main):
        raise FormatError(BROKEN)
    rels = pkg.rels(main)
    slides = []
    for sld in pkg.xml(main).iter(q(PML, "sldId")):
        _typ, target, _ = rels.get(sld.get(q(OFFICE_REL, "id"), ""), ("", "", False))
        if pkg.has(target):
            slides.append(target)

    notes_parts: list[str] = []
    comment_parts: set[str] = set()
    for number, slide in enumerate(slides, 1):
        content.body.append(f"<!-- slide {number} -->")
        content.body.extend(ln for ln in _lines(pkg.xml(slide)) if ln.strip())
        for typ, target, ext in pkg.rels(slide).values():
            if ext or not pkg.has(target):
                continue
            if typ.endswith("/notesSlide"):
                notes_parts.append(target)
                notes = [ln for ln in _lines(pkg.xml(target)) if ln.strip()]
                if notes:
                    content.body.append("（ノート）")
                    content.body.extend(notes)
            elif typ.endswith("/comments") and target not in comment_parts:
                comment_parts.add(target)
                _read_comments(pkg.xml(target), content)

    masters = [
        n for n in pkg.names if n.rsplit("/", 1)[0] in _MASTER_FOLDERS and n.endswith(".xml")
    ]
    lines = []
    for name in masters:
        for p in pkg.xml(name).iter(q(A, "p")):
            if _placeholder(p) in (None, *_SHOWN_PLACEHOLDERS):
                lines.append(drawing_piece(p).text)
    content.section("スライドマスター・レイアウトの文字", lines)

    # 文字の入る部品は、本文に出さないものも含めてすべて書きかえの対象にする
    for name in dict.fromkeys([*slides, *notes_parts, *masters]):
        for p in pkg.xml(name).iter(q(A, "p")):
            content.pieces.append(drawing_piece(p))
    for name in pkg.names:
        if name.startswith("ppt/comments/") and name.endswith(".xml"):
            if name not in comment_parts:
                _read_comments(pkg.xml(name), content)
        elif name.startswith("ppt/") and name.rsplit("/", 1)[-1] in _AUTHOR_PARTS:
            _read_authors(pkg.xml(name), content)
    # セクション名と、目的別スライドショーの名前
    for el in pkg.xml(main).iter():
        named = isinstance(el.tag, str) and etree.QName(el).localname in ("section", "custShow")
        if named and el.get("name"):
            content.pieces.append(text_piece(el, "name"))
            content.extra("セクション名", el.get("name", ""))
    read_common(pkg, content)
    return content


def _read_comments(root: etree._Element, content: Content) -> None:
    # 古い形式のコメント（p:text）
    for text in root.iter(q(PML, "text")):
        content.pieces.append(text_piece(text))
        content.extra("コメント", text.text or "")
    # 新しい形式のコメント（段落）
    for cm in root.iter(q(P188, "cm")):
        texts = []
        for p in cm.iter(q(A, "p")):
            piece = drawing_piece(p)
            content.pieces.append(piece)
            texts.append(piece.text)
        content.extra("コメント", " ".join(texts))


def _read_authors(root: etree._Element, content: Content) -> None:
    for author in [*root.iter(q(PML, "cmAuthor")), *root.iter(q(P188, "author"))]:
        content.extra("コメントの作成者", author.get("name", ""))
        if author.get("name") is not None:
            content.pieces.append(text_piece(author, "name"))


def after_mask(pkg: Package) -> None:
    for name in pkg.names:
        if name.startswith("ppt/") and name.rsplit("/", 1)[-1] in _AUTHOR_PARTS:
            for el in pkg.xml(name).iter():
                if el.get("initials"):
                    el.set("initials", "")
