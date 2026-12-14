"""マスクタブ。"""

import io
import zipfile
from pathlib import Path

import streamlit as st

from kakuremino import bundle, workflow
from kakuremino.config import Config
from kakuremino.detect import detect_all, find_everywhere
from kakuremino.detect.dictionary import load_dictionary, load_excludes
from kakuremino.files import DecodeError
from kakuremino.formats import SUFFIXES, can_mask_file, mask_file, read_document
from kakuremino.formats.base import EXTRAS_HEADING, ExtractedDoc, FormatError
from kakuremino.formats.pdf.ocr import choose as choose_ocr
from kakuremino.mask.masker import MaskResult, instruction, mask_text, maskable
from kakuremino.models import SOURCE_LABELS, TYPE_LABELS, EntityType, Source
from kakuremino.normalize import word_key, word_pattern
from kakuremino.review import Review, review
from kakuremino.store.session import SessionError
from kakuremino.ui import components, settings_tab, state
from kakuremino.verify.leak_check import find_leaks

NUMBER_MODES = {
    "token": "トークンに",
    "scale": "比率だけ残す",
    "magnitude": "桁だけ残す",
    "keep": "そのまま",
}


def render(config: Config) -> None:
    stage = state.mask().stage
    if stage == "input":
        _render_input(config)
    elif stage == "review":
        _render_review(config)
    else:
        _render_result(config)


def _settings_panel(config: Config) -> None:
    with components.card("mask1"):
        st.markdown("**さがす設定**")
        settings_tab.model_select(config, key="set_model_mask")
        st.radio(
            "数字のあつかい",
            list(NUMBER_MODES),
            format_func=NUMBER_MODES.__getitem__,
            key="set_numbers",
        )
        if st.session_state.set_numbers == "magnitude":
            st.caption("「桁だけ残す」にした数字は、あとで元に戻せません。")
        st.caption("色の見かた")
        components.pills(components.LEGEND)


def _load_upload(config: Config) -> None:
    """読みこんだファイル（いくつでも）を、1つの文章にまとめる。読めないファイルは飛ばす。"""
    uploads = st.session_state.upload or []
    st.session_state.input_doc = None
    st.session_state.input_bundle = None
    if not uploads:
        return
    parts, errors = [], []
    pdf = any(u.name.lower().endswith(".pdf") for u in uploads)
    with st.spinner(
        "読み取っています…（スキャンしたページは OCR します）" if pdf else "読み取っています…"
    ):
        for upload in uploads:
            is_pdf = upload.name.lower().endswith(".pdf")
            data = upload.getvalue()
            try:
                doc = read_document(
                    upload.name, data, config.pdf, choose_ocr(config) if is_pdf else None
                )
            except FormatError as e:
                errors.append(f"{upload.name}：{e}" if len(uploads) > 1 else str(e))
                continue
            parts.append(
                bundle.Part(upload.name, doc, data if can_mask_file(upload.name) else None)
            )
    if errors:
        st.session_state.upload_error = "\n\n".join(errors)
    if not parts:
        return
    combined = bundle.combine(parts)
    st.session_state.input_text = combined.text
    st.session_state.input_file = combined.label
    st.session_state.input_doc = ExtractedDoc(combined.text, notices=combined.notices)
    st.session_state.input_bundle = combined


def _loaded_doc(text: str) -> ExtractedDoc | None:
    """最後に読みこんだファイル。いまの文章がそのファイルから来たものでなければ None。

    少し書きかえただけなら、ファイルの注意（OCR が必要など）は残す。
    文章の行の半分以上が残っていれば、そのファイルから来たものとみなす。
    """
    doc = st.session_state.get("input_doc")
    if not isinstance(doc, ExtractedDoc):
        return None
    lines = {ln.strip() for ln in doc.text.splitlines() if ln.strip()}
    now = {ln.strip() for ln in text.splitlines()}
    return doc if lines and len(lines & now) * 2 >= len(lines) else None


def _loaded_bundle() -> bundle.Bundle | None:
    value = st.session_state.get("input_bundle")
    return value if isinstance(value, bundle.Bundle) else None


def _has_files(loaded: bundle.Bundle | None) -> bool:
    return loaded is not None and any(p.data is not None for p in loaded.parts)


def _source_bundle(text: str) -> bundle.Bundle | None:
    """読みこんだファイル（PDF・Office を含むもの）。読んだあとで文章を書きかえていたら None。

    書きかえた文章で検出すると、消した段落などが検出されないまま、元のファイルに残るため。
    """
    loaded = _loaded_bundle()
    if not _has_files(loaded):
        return None
    assert loaded is not None
    return loaded if _same(loaded.text, text) else None


def _same(a: str, b: str) -> bool:
    return a.replace("\r\n", "\n").strip() == b.replace("\r\n", "\n").strip()


def _extras_start(text: str) -> int | None:
    """本文以外の情報が始まる位置（見出しの行）。"""
    pos = text.rfind(f"\n{EXTRAS_HEADING}\n")
    return pos + 1 if pos >= 0 else None


def _render_input(config: Config) -> None:
    components.steps(1)
    side, main = st.columns([1, 3], gap="medium")
    with side:
        _settings_panel(config)
    with main, components.card("mask2"):
        st.markdown("#### どの資料にミノをかぶせますか？")
        st.file_uploader(
            f"ファイルからよむ（{' / '.join(sorted(SUFFIXES))}。いくつでも）",
            type=[s.lstrip(".") for s in sorted(SUFFIXES)],
            accept_multiple_files=True,
            key="upload",
            on_change=_load_upload,
            args=(config,),
        )
        if error := st.session_state.pop("upload_error", None):
            st.error(error)
        loaded = _loaded_bundle()
        if loaded is not None and len(loaded.parts) > 1:
            st.caption(
                f"{len(loaded.parts)}つのファイルを、ファイルごとに見出しを付けて1つにまとめました。"
                "同じ語には、どのファイルでも同じトークンを付けます。"
            )
        text = st.text_area("または、文章をはりつける", height=320, key="input_text")
        if doc := _loaded_doc(text):
            for notice in doc.notices:
                st.warning(notice, icon="⚠️")
            if _has_files(_loaded_bundle()) and _source_bundle(text) is None:
                st.caption(
                    "文章を書きかえたので、マスク済みファイルは作りません（テキストだけをマスクします）。"
                )
        if st.button("かくす言葉をさがす", type="primary", disabled=not text.strip()):
            name = st.session_state.get("input_file", "")
            _detect(text, name, config)


def _detect(text: str, file_name: str, config: Config) -> None:
    bar = st.progress(0.0, text="さがしています…")

    def progress(done: int, total: int) -> None:
        bar.progress(done / total, text=f"さがしています…（{done}/{total}）")

    try:
        dictionary = load_dictionary(config.detect.dictionary_csv)
        excludes = load_excludes(config.detect.exclude_csv)
    except (OSError, DecodeError):
        st.error("辞書を読めません。「辞書・設定」で確認してください。")
        return
    detection = detect_all(text, config, dictionary, excludes, progress=progress)
    # 同じ文章なら、手動での追加と ON/OFF を引きつぐ
    old = state.mask()
    same = old.text == text
    manual = [s for s in old.spans if same and s.source is Source.MANUAL]
    doc = _loaded_doc(text)
    source = _source_bundle(text)
    loaded = _loaded_bundle() if doc else None
    single = loaded is None or len(loaded.parts) == 1
    if single:
        locked = []
    elif loaded is not None and loaded.text == text:
        locked = loaded.locked  # まとめたときの見出しの位置
    else:
        # 書きかえた文章では、見出しの形の行をさがす（マスク済みファイルは作らない）
        locked = bundle.locked_ranges(text)
    st.session_state.mask_state = state.MaskState(
        stage="review",
        text=text,
        file_name=file_name,
        sources=[p.name for p in loaded.parts] if loaded else [],
        spans=bundle.spread(text, detection.spans, locked) + manual,
        disabled=old.disabled if same else set(),
        warnings=detection.warnings,
        notices=doc.notices if doc else [],
        extras_start=_extras_start(text) if single else None,
        files=[
            state.FileJob(p.name, p.data, number, p.doc.text)
            for number, p in enumerate(source.parts if source else [], start=1)
            if p.data is not None
        ],
        file_skipped=_has_files(loaded) and source is None,
        locked=locked,
    )
    st.rerun()


def _toggle(key: str) -> None:
    state.mask().disabled ^= {key}


def _add(word: str) -> None:
    ms = state.mask()
    word = word.strip()
    if word_pattern(word) is None:
        st.session_state.add_error = "文字を1つ以上入れてください。"
        return
    found = bundle.spread(
        ms.text,
        find_everywhere(ms.text, {word: (st.session_state.add_type, Source.MANUAL)}),
        ms.locked,
    )
    if not found:
        st.session_state.add_error = "その言葉は本文に見つかりません。"
        return
    # 手動で指定された種別を優先するため、同じ語の古い検出は置きかえる
    keys = {word_key(s.text) for s in found}
    ms.spans = [s for s in ms.spans if word_key(s.text) not in keys] + found
    ms.disabled -= keys


def _add_from_input() -> None:
    _add(st.session_state.add_word)


def _back_to_input() -> None:
    ms = state.mask()
    st.session_state.input_text = ms.text
    ms.stage = "input"


def _render_review(config: Config) -> None:
    ms = state.mask()
    components.steps(3)
    for warning in ms.warnings:
        st.error(warning, icon="⚠️")
    for notice in ms.notices:
        st.warning(notice, icon="⚠️")
    reviewed = review(ms.text, maskable(ms.spans, config.mask), ms.disabled)

    side, main, found = st.columns([2, 5, 3], gap="medium")
    with side:
        with components.card("mask3"):
            st.markdown("**読みこんだ資料**")
            st.caption(f"{ms.file_name or 'はりつけた文章'} · {len(ms.text):,}文字")
            st.button("資料をえらびなおす", on_click=_back_to_input, width="stretch")
            again = st.button("もう一度さがす", width="stretch")
        _settings_panel(config)
        if again:
            _detect(ms.text, ms.file_name, config)
    with main, components.card("mask4"):
        st.markdown("#### いっしょにたしかめましょう")
        st.caption("色つきの言葉をクリックでON/OFF · 文字をえらぶと追加できます")
        components.review_text(ms.text, reviewed.spans, _toggle, _add, end=ms.extras_start)
    if ms.extras_start is not None:
        with main, components.card("mask8"):
            st.markdown("**本文以外の情報**（メタデータ・注釈・しおり・フォームの値）")
            st.caption("ここもさがす対象です。クラウドAIにわたすテキストの末尾にも入ります。")
            components.review_text(
                ms.text, reviewed.spans, _toggle, _add, start=ms.extras_start, name="review_extras"
            )
    with main:
        st.caption(
            "見落としがないか、最後にもう一度だけ見てね。ここでOFFにした語はクラウドに届きます。"
        )
        if st.button(f"ミノをかぶせる（{reviewed.enabled_count}種類）", type="primary"):
            result = mask_text(ms.text, bundle.unlocked(reviewed.spans, ms.locked), config.mask)
            ms.result = result
            _mask_files(ms, result, config)
            ms.session = workflow.make_session(result, config, ms.sources)
            ms.saved = False
            state.sessions()[ms.session.session_id] = ms.session
            ms.stage = "result"
            st.rerun()
    with found, components.card("mask5"):
        _candidate_list(reviewed)


def _mask_files(ms: state.MaskState, result: MaskResult, config: Config) -> None:
    """ファイルごとに、同じ対応表でマスク済みファイルを作る。"""
    for job in ms.files:
        job.masked, job.error = None, ""
        suffix = Path(job.name).suffix.lower()
        if len(ms.sources) > 1:
            name = bundle.masked_name(job.name, result.mappings)
            job.out_name = bundle.download_name(job.number, name, suffix)
        else:
            job.out_name = f"masked{suffix}"
        pdf = suffix == ".pdf"
        try:
            with st.spinner(f"マスク済みファイルを作っています…（{job.number}）"):
                job.masked = mask_file(
                    job.name,
                    job.data,
                    result.mappings,
                    config.pdf,
                    choose_ocr(config) if pdf else None,
                    job.text,
                )
        except FormatError as e:
            job.error = str(e)


def _candidate_list(reviewed: Review) -> None:
    total = len(reviewed.candidates)
    st.markdown(f"**見つけたもの**　{total}種類中 {reviewed.enabled_count}種類ON")
    with st.container(height=400, border=False, key="found"):
        if not total:
            st.caption("何も見つかりませんでした。本文をよく確かめてください。")
        for c in reviewed.candidates:
            widget = f"on_{components.widget_id(c.key)}"
            st.session_state[widget] = c.enabled
            note = f"{TYPE_LABELS[c.type]} · {SOURCE_LABELS[c.source]} · {c.count}か所"
            left, right = st.columns([5, 1], vertical_alignment="center")
            left.text(f"{c.text}\n{note}" if c.enabled else f"{c.text}\n{note} · OFFにしました")
            right.toggle(
                f"{c.text}をマスク",
                key=widget,
                on_change=_toggle,
                args=(c.key,),
                label_visibility="collapsed",
            )
    st.markdown("**＋ 自分で追加する**")
    st.selectbox(
        "種類（本文でえらんで追加するときも使います）",
        list(EntityType),
        format_func=TYPE_LABELS.__getitem__,
        key="add_type",
    )
    st.text_input("言葉", key="add_word")
    st.button("追加する", on_click=_add_from_input, width="stretch")
    if error := st.session_state.pop("add_error", None):
        st.warning(error)


def _back_to_review() -> None:
    state.mask().stage = "review"


def _start_over() -> None:
    st.session_state.mask_state = state.MaskState()
    st.session_state.input_text = ""
    st.session_state.input_file = ""
    st.session_state.input_doc = None
    st.session_state.input_bundle = None


def _render_result(config: Config) -> None:
    ms = state.mask()
    result = ms.result
    assert result is not None
    components.steps(4)
    checked = bundle.without_headings(result.text) if ms.locked else result.text
    leaks = find_leaks(checked, result.mappings)
    if leaks:
        st.error(
            f"もれチェックに失敗しました。{len(leaks)}種類の元の語が、本文に残っています。"
            "このままクラウドAIに渡さず、レビューにもどって確かめてください。",
            icon="🚨",
        )
        st.markdown("残っている語（マスクした別の場所では次のトークンになっています）：")
        for m in leaks:
            st.text(f"{m.original} → {m.token}")
    else:
        st.success(
            f"ミノをかぶせました（{len(result.mappings)}種類）。"
            "もれチェック：マスクした語は1件も残っていません。"
        )

    main, side = st.columns([5, 3], gap="medium")
    with main, components.card("mask6"):
        st.markdown("#### クラウドAIにわたすテキスト")
        st.checkbox("先頭に「トークンはそのまま残してね」という注意書きをつける", key="set_header")
        header = instruction(config.mask) if st.session_state.set_header else ""
        text = header + result.text
        st.code(text, language=None, wrap_lines=True, height=420)
        st.caption("右上のボタンでコピーできます。")
        st.download_button(
            "マスク済みテキスト（.md）でもらう",
            text.encode(),
            file_name="masked.md",
            mime="text/markdown",
            on_click="ignore",
        )
    if ms.files:
        with main, components.card("mask9"):
            _file_downloads(ms, text)
    elif ms.file_skipped:
        main.caption("読みこんだあとで文章を書きかえたので、マスク済みファイルは作っていません。")
    with side:
        with components.card("mask7"):
            _save_form(config)
        with st.expander("対応表のなかみ"):
            show = st.toggle("元の語を見る")
            st.dataframe(
                [
                    {"トークン": m.token, "元の語": m.original if show else "●●●●"}
                    for m in result.mappings
                ],
                hide_index=True,
            )
    left, right = st.columns(2)
    left.button("← レビューにもどる", on_click=_back_to_review)
    if ms.saved:
        right.button("つぎの資料へ", on_click=_start_over)
    else:
        with right.popover("つぎの資料へ"):
            st.warning("対応表がまだ保存されていません。画面を閉じると、元に戻せなくなります。")
            st.button("保存せずにつぎへ", on_click=_start_over)


def _file_downloads(ms: state.MaskState, text: str) -> None:
    st.markdown("#### マスク済みファイル")
    if any(j.name.lower().endswith(".pdf") for j in ms.files):
        st.caption(
            "PDF：マスクした語の文字を消して、トークンを書きこみました。"
            "メタデータ・注釈・しおり・添付ファイル・フォームは消してあります。"
        )
    if any(not j.name.lower().endswith(".pdf") for j in ms.files):
        st.caption(
            "Word・Excel・PowerPoint：元のファイルの書式のまま、マスクした語をトークンに"
            "置きかえました。作成者・会社などのプロパティは消してあります。"
        )
    many = len(ms.sources) > 1
    for i, job in enumerate(ms.files):
        suffix = Path(job.name).suffix.lower().lstrip(".")
        if many:
            # 画面に出すだけなので、元のファイル名を出す
            st.markdown(f"**{job.name}** → `{job.out_name}`")
        if job.error:
            st.error(job.error, icon="🚨")
            continue
        assert job.masked is not None
        for notice in job.masked.notices:
            st.warning(notice, icon="⚠️")
        st.download_button(
            f"マスク済みファイル（.{suffix}）でもらう",
            job.masked.data,
            file_name=job.out_name,
            mime="application/pdf" if suffix == "pdf" else "application/octet-stream",
            on_click="ignore",
            key=f"download_file_{i}",
        )
    done = [j for j in ms.files if j.masked is not None]
    if many and len(done) > 1:
        st.download_button(
            "まとめてもらう（.zip。マスク済みテキストも入れます）",
            _zip(done, text),
            file_name="masked.zip",
            mime="application/zip",
            on_click="ignore",
        )


def _zip(jobs: list[state.FileJob], text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("masked.md", text)
        for job in jobs:
            assert job.masked is not None
            z.writestr(job.out_name, job.masked.data)
    return buf.getvalue()


def _save_form(config: Config) -> None:
    ms = state.mask()
    st.markdown("**ミノの対応表をしまう**")
    if ms.saved:
        st.success("対応表を保存しました。「復元」で使えます。")
        return
    st.caption("あとで元に戻すための鍵です。このPCの中に、暗号化して保存します。")
    with st.form("save_form", clear_on_submit=True, border=False):
        password = st.text_input("合言葉（パスワード）", type="password")
        confirm = st.text_input("合言葉をもう一度", type="password")
        memo = st.text_input("メモ（どの作業か）")
        st.caption("メモは暗号化されません。秘密の言葉は書かないでください。")
        submitted = st.form_submit_button("対応表を保存", type="primary", width="stretch")
    st.caption("合言葉を忘れると、元に戻せなくなります。")
    if not submitted:
        return
    if not password:
        st.error("合言葉を入れてください。")
    elif password != confirm:
        st.error("合言葉が一致しません。")
    else:
        assert ms.session is not None
        try:
            state.store(config).save(ms.session, password, memo.strip())
        except (OSError, SessionError):
            st.error("対応表を保存できませんでした。")
            return
        ms.saved = True
        st.rerun()
