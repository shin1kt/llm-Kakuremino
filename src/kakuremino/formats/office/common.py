"""Word・Excel・PowerPoint に共通する部分（文書のプロパティ、リンク、図形の文字）。"""

import posixpath
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from lxml import etree

from kakuremino.formats.office.package import OFFICE_REL, REL_NS, Package
from kakuremino.formats.office.pieces import Piece, Slot, text_piece

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
CP = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
DC = "http://purl.org/dc/elements/1.1/"
EP = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
VT = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
VML = "urn:schemas-microsoft-com:vml"
VML_OFFICE = "urn:schemas-microsoft-com:office:office"

CORE_LABELS = {
    f"{{{DC}}}title": "タイトル",
    f"{{{DC}}}subject": "件名",
    f"{{{DC}}}creator": "作成者",
    f"{{{CP}}}keywords": "キーワード",
    f"{{{DC}}}description": "説明",
    f"{{{CP}}}lastModifiedBy": "最終更新者",
    f"{{{CP}}}category": "分類",
    f"{{{CP}}}contentStatus": "状態",
}
APP_LABELS = {f"{{{EP}}}Company": "会社", f"{{{EP}}}Manager": "管理者"}
# 人や組織を表すプロパティ。マスクしたファイルでは、検出の結果によらず空にする
PEOPLE = (f"{{{DC}}}creator", f"{{{CP}}}lastModifiedBy", f"{{{EP}}}Company", f"{{{EP}}}Manager")

EMBEDDED = (
    "グラフ・埋め込みファイル（ほかのファイルを貼りつけたもの）の中の文字は確かめていません。"
)
EMBEDDED_OBJECT = (
    "埋め込みファイル（ほかのファイルを貼りつけたもの）があります。その中の文字は置き換えられない"
    "ため、マスク済みファイルは作れません。埋め込みを消すか、図に変えてから読みこんでください。"
)
CHART_DATA = (
    "グラフのデータ（埋め込みの Excel）{n}件を消しました。元の値が入っているためです。"
    "グラフは表示されますが、データの編集はできません。"
)


def q(ns: str, name: str) -> str:
    return f"{{{ns}}}{name}"


@dataclass
class Content:
    """抽出した文字と、書きかえの対象。"""

    body: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    pieces: list[Piece] = field(default_factory=list)
    # マスク済みファイルを作れない理由（読めない部分があるときなど）
    cannot_mask: str = ""

    def extra(self, label: str, value: str) -> None:
        value = " ".join(value.split())
        item = f"{label}: {value}"
        if value and item not in self.extras:
            self.extras.append(item)

    def section(self, heading: str, lines: list[str]) -> None:
        lines = [ln for ln in dict.fromkeys(lines) if ln.strip()]
        if lines:
            self.body.append(f"<!-- {heading} -->")
            self.body.extend(lines)


def drawing_piece(p: etree._Element) -> Piece:
    """DrawingML の段落（a:p）。run と フィールドの文字を書きかえの対象にする。"""
    slots = []
    for child in p:
        if child.tag in (q(A, "r"), q(A, "fld")):
            t = child.find(q(A, "t"))
            if t is not None:
                slots.append(Slot(t))
        elif child.tag == q(A, "br"):
            slots.append(Slot(child, fixed="\n"))
    return Piece(slots)


def drawing_pieces(root: etree._Element) -> Iterator[Piece]:
    for p in root.iter(q(A, "p")):
        yield drawing_piece(p)


def under(element: etree._Element, tag: str) -> bool:
    """element が tag の要素の中にあるか。"""
    parent = element.getparent()
    while parent is not None:
        if parent.tag == tag:
            return True
        parent = parent.getparent()
    return False


def read_properties(pkg: Package, content: Content) -> None:
    if pkg.has("docProps/core.xml"):
        for el in pkg.xml("docProps/core.xml"):
            if label := CORE_LABELS.get(el.tag):
                content.extra(label, el.text or "")
                content.pieces.append(text_piece(el))
    if pkg.has("docProps/app.xml"):
        for el in pkg.xml("docProps/app.xml"):
            if label := APP_LABELS.get(el.tag):
                content.extra(label, el.text or "")
                content.pieces.append(text_piece(el))
    if pkg.has("docProps/custom.xml"):
        for prop in pkg.xml("docProps/custom.xml"):
            for value in prop:
                if value.tag in (q(VT, "lpwstr"), q(VT, "lpstr"), q(VT, "bstr")):
                    content.extra(
                        f"ユーザー設定のプロパティ（{prop.get('name', '')}）", value.text or ""
                    )
                    content.pieces.append(text_piece(value))


def read_links(pkg: Package, content: Content) -> None:
    """外部へのリンク（ハイパーリンクのURL・メールアドレス、リンクしたファイルの場所）。"""
    for name in pkg.names:
        if not name.endswith(".rels"):
            continue
        for rel in pkg.xml(name).iter(q(REL_NS, "Relationship")):
            if rel.get("TargetMode") == "External":
                # 日本語のフォルダ名などは %エスケープされているので、もどしてから検出する
                piece = Piece([Slot(rel, "Target", url="%" in rel.get("Target", ""))])
                content.extra("リンク", piece.text)
                content.pieces.append(piece)


# 図形・画像の名前と代替テキスト。「図 1」「Picture 2」のような自動の名前は本文以外の情報に出さない
_SHAPE_PROPS = ("cNvPr", "docPr")
_AUTO_NAME = re.compile(r".*\s\d+")


def read_shape_names(pkg: Package, content: Content) -> None:
    for name in pkg.names:
        if not name.endswith(".xml") or not name.startswith(("word/", "ppt/", "xl/drawings/")):
            continue
        for el in pkg.xml(name).iter():
            if not isinstance(el.tag, str):
                continue
            local = etree.QName(el).localname
            # VML の図形（透かし・ワードアート）の文字と代替テキスト
            for attr, label in (
                ("string", "透かし・ワードアートの文字"),
                ("alt", "代替テキスト"),
                (q(VML_OFFICE, "title"), "代替テキスト"),
            ):
                vml = el.tag.startswith(f"{{{VML}}}")
                if (vml or attr == q(VML_OFFICE, "title")) and el.get(attr):
                    content.pieces.append(text_piece(el, attr))
                    content.extra(label, el.get(attr, ""))
            if local in ("hlinkClick", "hlinkHover") and el.get("tooltip"):
                content.pieces.append(text_piece(el, "tooltip"))
                content.extra("リンクのヒント", el.get("tooltip", ""))
            if local not in _SHAPE_PROPS:
                continue
            for attr, label in (
                ("descr", "代替テキスト"),
                ("title", "代替テキスト"),
                ("name", "図形の名前"),
            ):
                value = el.get(attr)
                if not value:
                    continue
                content.pieces.append(text_piece(el, attr))
                if attr != "name" or not _AUTO_NAME.fullmatch(value):
                    content.extra(label, value)


def read_diagrams(pkg: Package, content: Content) -> None:
    """SmartArt の文字。drawing*.xml は data*.xml の表示用の写しなので、文字は data から読む。"""
    lines = []
    for name in pkg.names:
        folder, _, base = name.rpartition("/")
        if not folder.endswith("/diagrams") or not base.endswith(".xml"):
            continue
        for piece in drawing_pieces(pkg.xml(name)):
            content.pieces.append(piece)
            if base.startswith("data"):
                lines.append(piece.text)
    content.section("図（SmartArt）の文字", lines)


def _chart_data(pkg: Package) -> list[tuple[str, str, str]]:
    """グラフのデータの埋め込み Excel（グラフの部品, 関係の ID, 埋め込みの部品）。"""
    found = []
    for name in pkg.names:
        if "/charts/" in name and name.endswith(".xml") and "/_rels/" not in name:
            for rid, (typ, target, external) in pkg.rels(name).items():
                if typ.endswith("/package") and not external and pkg.has(target):
                    found.append((name, rid, target))
    return found


def check_embedded(pkg: Package, content: Content) -> None:
    if any("/charts/" in n or "/embeddings/" in n for n in pkg.names):
        content.notices.append(EMBEDDED)
    # グラフのデータ以外の埋め込みファイルは、中の文字を置き換えられないので、ファイルを作らない
    chart_data = {target for _, _, target in _chart_data(pkg)}
    if any("/embeddings/" in n and n not in chart_data for n in pkg.names):
        content.notices.append(EMBEDDED_OBJECT)
        content.cannot_mask = EMBEDDED_OBJECT


def drop_chart_data(pkg: Package) -> list[str]:
    """グラフのデータの埋め込み Excel を消す。グラフはキャッシュの値で表示される。"""
    found = _chart_data(pkg)
    for chart, rid, target in found:
        drop_part(pkg, target)
        drop_relationship(pkg, chart, rid)
        # 消した関係を指す要素（c:externalData・新しいグラフの cx:externalData）も消す
        root = pkg.xml(chart)
        for el in [e for e in root.iter() if e.get(q(OFFICE_REL, "id")) == rid]:
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)
    return [CHART_DATA.format(n=len(found))] if found else []


def clear_people(pkg: Package) -> None:
    """マスクしたファイルから、作成者などの人や組織のプロパティを消す。

    アプリが保存しなおすと作りなおされる、シート名やスライドの題名の一覧（TitlesOfParts）も消す。
    """
    for name in ("docProps/core.xml", "docProps/app.xml"):
        if not pkg.has(name):
            continue
        root = pkg.xml(name)
        for el in list(root):
            if el.tag in PEOPLE:
                el.text = ""
            elif el.tag in _DROPPED:
                root.remove(el)
    _drop_thumbnail(pkg)
    _drop_attached_template(pkg)
    # コメントの作成者のアカウント（「S::taro@example.com::…」のような ID）
    for name in pkg.names:
        if name.rsplit("/", 1)[-1] in _PEOPLE_PARTS or name.startswith("xl/persons/"):
            for el in pkg.xml(name).iter():
                for attr in list(el.attrib):
                    if etree.QName(attr).localname in ("userId", "providerId"):
                        el.set(attr, "")


_PEOPLE_PARTS = ("people.xml", "authors.xml", "commentAuthors.xml")
_CT = "http://schemas.openxmlformats.org/package/2006/content-types"


def _drop_relationships(pkg: Package, rels_part: str, kind: str) -> list[str]:
    """種類が kind の関係を消し、参照先（内部のもの）を返す。"""
    if not pkg.has(rels_part):
        return []
    root = pkg.xml(rels_part)
    targets = []
    for rel in list(root):
        if rel.get("Type", "").endswith(kind):
            if rel.get("TargetMode") != "External":
                targets.append(rel.get("Target", ""))
            root.remove(rel)
    return targets


def drop_part(pkg: Package, name: str) -> None:
    """部品と、[Content_Types].xml のその部品の行を消す。"""
    pkg.remove(name)
    if pkg.has("[Content_Types].xml"):
        types = pkg.xml("[Content_Types].xml")
        for override in list(types.iter(q(_CT, "Override"))):
            if override.get("PartName", "").lstrip("/") == name:
                types.remove(override)


def drop_relationship(pkg: Package, part: str, rid: str) -> None:
    """部品の関係のうち、ID が rid のものを消す。"""
    folder, base = posixpath.split(part)
    rels = posixpath.join(folder, "_rels", base + ".rels")
    if pkg.has(rels):
        root = pkg.xml(rels)
        for rel in list(root):
            if rel.get("Id") == rid:
                root.remove(rel)


def _drop_thumbnail(pkg: Package) -> None:
    """縮小画像（1枚目のスライドや1ページ目の絵）を消す。名前などがそのまま読めるため。"""
    for target in _drop_relationships(pkg, "_rels/.rels", "/thumbnail"):
        drop_part(pkg, target.lstrip("/"))


def _drop_attached_template(pkg: Package) -> None:
    """Word に添付したテンプレートの場所（ユーザー名を含むフォルダ）を消す。"""
    if not pkg.has("word/settings.xml"):
        return
    _drop_relationships(pkg, "word/_rels/settings.xml.rels", "/attachedTemplate")
    settings = pkg.xml("word/settings.xml")
    for el in list(settings):
        if isinstance(el.tag, str) and etree.QName(el).localname == "attachedTemplate":
            settings.remove(el)


# マスクしたファイルから消すもの。シート名・スライドの題名の一覧、リンク先の一覧、
# リンクの基準の場所、テンプレートの名前（アプリが保存しなおすと作りなおされる）
_DROPPED = tuple(
    q(EP, n) for n in ("TitlesOfParts", "HeadingPairs", "HLinks", "HyperlinkBase", "Template")
)


def read_custom_xml(pkg: Package, content: Content) -> None:
    """customXml の値（表紙の会社名・住所や、SharePoint の担当者など）。

    Word の内容コントロールはここの値と結びついていて、開いたときに本文へ書きもどされる。
    ID や日付・数字だけの値は、本文以外の情報には出さない（置き換えの対象にはする）。
    """
    for name in pkg.xml_parts("customXml/item"):
        if name.rsplit("/", 1)[-1].startswith("itemProps"):
            continue
        for el in pkg.xml(name).iter():
            if not isinstance(el.tag, str) or not (el.text or "").strip() or len(el):
                continue
            content.pieces.append(text_piece(el))
            if not _PLAIN_VALUE.fullmatch(el.text or ""):
                content.extra("埋め込みデータ", el.text or "")


# GUID・日時・真偽値・短い数字。電話番号などは出す
_PLAIN_VALUE = re.compile(
    r"\s*(?:\{?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\}?"
    r"|\d{4}-\d\d-\d\d(?:T[\d:.]+(?:Z|[+-]\d\d:\d\d)?)?|true|false|\d{1,4})?\s*",
    re.I,
)


def read_common(pkg: Package, content: Content) -> None:
    read_diagrams(pkg, content)
    read_shape_names(pkg, content)
    read_custom_xml(pkg, content)
    read_properties(pkg, content)
    read_links(pkg, content)
    check_embedded(pkg, content)
