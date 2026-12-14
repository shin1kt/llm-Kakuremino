"""マスク済みPDFから、本文以外の情報を消す（実装計画 §8.3 の6）。PyMuPDF を直接使う。"""

import pymupdf

from kakuremino.formats.pdf.scan import strip_keys

# 文字が入る、構造の情報・マーク付きの内容のキー（代替テキスト・置きかえの文字・略語の展開）
TEXT_KEYS = (b"ActualText", b"Alt", b"E", b"T", b"Lang")


def expose_layers(doc: pymupdf.Document) -> bool:
    """非表示のレイヤー（OCG）の設定を消して、すべて表示にする。消したら True。

    非表示のレイヤーの文字は読み取れないので、マスクの前にすべて見えるようにする。
    読みなおすまで、文字の読み取りには反映されない。"""
    catalog = doc.pdf_catalog()
    if doc.xref_get_key(catalog, "OCProperties")[0] == "null":
        return False
    doc.xref_set_key(catalog, "OCProperties", "null")
    return True


def _strip_structure(doc: pymupdf.Document) -> None:
    """タグ付きPDFの構造の情報と、マーク付きの内容の代替テキストなどを消す。"""
    catalog = doc.pdf_catalog()
    for key in ("StructTreeRoot", "MarkInfo"):
        doc.xref_set_key(catalog, key, "null")
    object_keys = tuple(k for k in TEXT_KEYS if k != b"T")  # /T はほかの意味でも使われる
    for xref in range(1, doc.xref_length()):
        try:
            if doc.xref_is_stream(xref):
                if doc.xref_get_key(xref, "Subtype")[1] == "/Form":
                    doc.update_stream(xref, strip_keys(doc.xref_stream(xref) or b"", TEXT_KEYS))
                for name in (k.decode() for k in object_keys):
                    if doc.xref_get_key(xref, name)[0] != "null":
                        doc.xref_set_key(xref, name, "null")
                continue
            # 入れ子の辞書（ページの /Resources の /Properties など）の中のキーも消す
            obj = doc.xref_object(xref, compressed=True)
            raw = obj.encode("utf-8", "surrogateescape")
            stripped = strip_keys(raw, object_keys)
            if stripped != raw:
                doc.update_object(xref, stripped.decode("utf-8", "surrogateescape"))
        except Exception:  # 壊れた・空のオブジェクト
            continue
    for page in doc.pages():
        for xref in page.get_contents():
            doc.update_stream(xref, strip_keys(doc.xref_stream(xref) or b"", TEXT_KEYS))


def sanitize(doc: pymupdf.Document) -> None:
    """メタデータ・しおり・注釈・フォーム・リンク・添付ファイル・JavaScript などを消す。"""
    doc.set_metadata({})
    doc.del_xml_metadata()
    doc.set_toc([])
    for page in doc.pages():
        for widget in list(page.widgets()):
            page.delete_widget(widget)
        while (annot := page.first_annot) is not None:
            page.delete_annot(annot)
        for link in page.get_links():
            page.delete_link(link)
    for name in doc.embfile_names():
        doc.embfile_del(name)
    # 画像だけに作りなおしたページのフォームは、ページから消えても文書のフォームの一覧に残る
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "null")
    _strip_structure(doc)
    doc.scrub(
        attached_files=True,
        clean_pages=True,
        embedded_files=True,
        # 見えない文字（スキャンPDFの OCR の層など）は、置き換えたうえで残す。
        # 残った元の語は、保存したあとのもれチェックで見つける
        hidden_text=False,
        javascript=True,
        metadata=True,
        redactions=True,
        redact_images=0,
        remove_links=True,
        reset_fields=True,
        reset_responses=True,
        thumbnails=True,
        xml_metadata=True,
    )
    # ページ番号の表示（「表紙」「i」など）にも文字が入りうる
    if doc.get_page_labels():
        doc.set_page_labels([])
