"""マスク済みPDFから、本文以外の情報を消す（実装計画 §8.3 の6）。PyMuPDF を直接使う。"""

import pymupdf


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
