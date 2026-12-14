"""複数のファイルをまとめてマスクする（bundle）。"""

import io
import zipfile
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from typer.testing import CliRunner

from kakuremino import bundle
from kakuremino.cli import app
from kakuremino.formats.base import ExtractedDoc
from kakuremino.formats.office import extract_bytes as office_text
from kakuremino.models import EntityType, Source, Span
from tests.fixtures import make_office
from tests.test_ui import DOCX, at, click  # noqa: F401  (at はフィクスチャ)

runner = CliRunner()


def _part(name: str, text: str, data: bytes | None = None) -> bundle.Part:
    return bundle.Part(name, ExtractedDoc(text, notices=[f"{name}の注意"]), data)


def test_single_file_is_unchanged() -> None:
    one = bundle.combine([_part("a.md", "本文\n")])
    assert one.text == "本文\n"
    assert one.notices == ["a.mdの注意"]
    assert one.label == "a.md"


def test_files_are_joined_with_headings() -> None:
    joined = bundle.combine([_part("a.md", "一つめ\n"), _part("b  c.docx", "二つめ")])
    assert joined.text == "## ファイル1：a.md\n\n一つめ\n\n## ファイル2：b c.docx\n\n二つめ\n"
    assert joined.notices == ["a.md：a.mdの注意", "b  c.docx：b  c.docxの注意"]
    assert joined.label.startswith("2つのファイル")
    assert [joined.text[s:e] for s, e in bundle.locked_ranges(joined.text)] == [
        "## ファイル1：",
        "## ファイル2：",
    ]


def test_spans_on_headings_are_dropped() -> None:
    text = "## ファイル1：山田商店.md\n\nファイル1の本文"
    locked = bundle.locked_ranges(text)
    spans = [
        Span(start=3, end=8, text="ファイル1", type=EntityType.ID, source=Source.REGEX),
        Span(start=9, end=13, text="山田商店", type=EntityType.ORG, source=Source.DICTIONARY),
    ]
    assert [s.text for s in bundle.unlocked(spans, locked)] == ["山田商店"]


def test_masked_names_and_download_names() -> None:
    from kakuremino.models import MappingEntry

    mappings = [
        MappingEntry(
            token="[ORG_001]", original="山田商店", type=EntityType.ORG, variants=["山田 商店"]
        ),
        MappingEntry(token="[ORG_002]", original="山田", type=EntityType.ORG),
    ]
    assert bundle.masked_name("山田商店の見積.pdf", mappings) == "[ORG_001]の見積.pdf"
    assert bundle.masked_name("山田 商店と山田.pdf", mappings) == "[ORG_001]と[ORG_002].pdf"
    assert bundle.download_name(1, "[ORG_001]の見積.pdf", ".pdf") == "masked_1_[ORG_001]の見積.pdf"
    assert bundle.download_name(2, "a/b:c", ".docx") == "masked_2_a_b_c.docx"
    assert bundle.download_name(3, " . ", ".pdf") == "masked_3_ファイル3.pdf"


# --- 画面


def test_ui_masks_several_files_with_one_table(at: AppTest) -> None:  # noqa: F811
    first = make_office.docx_paragraphs("山田商店の資料", "連絡先 sato@example.com")
    second = make_office.docx_paragraphs("山田商店へ送る", "担当 sato@example.com")
    at.file_uploader[0].set_value(
        [
            ("山田商店_資料.docx", first, DOCX),
            ("メモ.md", "山田商店に電話する".encode(), "text/markdown"),
            ("送り状.docx", second, DOCX),
        ]
    ).run()
    text = at.text_area(key="input_text").value or ""
    assert text.startswith("## ファイル1：山田商店_資料.docx")
    assert "## ファイル3：送り状.docx" in text
    assert any("3つのファイル" in c.value for c in at.caption)
    click(at, "かくす言葉をさがす")
    click(at, "ミノをかぶせる")
    ms = at.session_state.mask_state
    assert ms.sources == ["山田商店_資料.docx", "メモ.md", "送り状.docx"]
    assert ms.session.source_files == ms.sources
    assert [j.number for j in ms.files] == [1, 3]
    assert [j.out_name for j in ms.files] == [
        "masked_1_[ORG_001]_資料.docx",
        "masked_3_送り状.docx",
    ]
    for job in ms.files:
        body = office_text("m.docx", job.masked.data).text
        assert "山田商店" not in body and "[ORG_001]" in body and "[EMAIL_001]" in body
    assert "## ファイル1：[ORG_001]_資料.docx" in ms.result.text
    zipped = next(b for b in at.get("download_button") if "まとめて" in b.proto.label)
    assert zipped
    names = [b.proto.label for b in at.get("download_button")]
    assert sum("マスク済みファイル（.docx）" in n for n in names) == 2


def test_ui_skips_unreadable_files(at: AppTest) -> None:  # noqa: F811
    at.file_uploader[0].set_value(
        [
            ("a.md", "山田商店".encode(), "text/markdown"),
            ("b.pdf", b"%PDF broken", "application/pdf"),
        ]
    ).run()
    assert any("b.pdf：" in e.value for e in at.error)
    assert at.text_area(key="input_text").value == "山田商店"  # 読めたのは1つだけ


def test_zip_contains_files_and_text() -> None:
    from kakuremino.formats.base import MaskedFile
    from kakuremino.ui import mask_tab, state

    jobs = [
        state.FileJob("a.docx", b"", 1, "", "masked_1_a.docx", MaskedFile(b"A", [])),
        state.FileJob("b.pdf", b"", 2, "", "masked_2_b.pdf", MaskedFile(b"B", [])),
    ]
    with zipfile.ZipFile(io.BytesIO(mask_tab._zip(jobs, "テキスト"))) as z:
        assert sorted(z.namelist()) == ["masked.md", "masked_1_a.docx", "masked_2_b.pdf"]
        assert z.read("masked.md").decode() == "テキスト"


# --- CLI


@pytest.fixture
def work(tmp_path: Path) -> Path:
    (tmp_path / "c.toml").write_text(
        f'[store]\nsession_dir = "{tmp_path}/s"\n'
        f'[detect]\ndictionary_csv = "{tmp_path}/d.csv"\nexclude_csv = "{tmp_path}/x.csv"\n',
        encoding="utf-8",
    )
    (tmp_path / "d.csv").write_text("山田商店,ORG\n", encoding="utf-8")
    (tmp_path / "山田商店_資料.docx").write_bytes(
        make_office.docx_paragraphs("山田商店の資料", "sato@example.com")
    )
    (tmp_path / "メモ.md").write_text("山田商店に sato@example.com で連絡", encoding="utf-8")
    return tmp_path


def _mask(work: Path, *args: str) -> str:
    result = runner.invoke(
        app,
        [
            *["mask", *args, "--out", str(work / "out.md"), "--session-pass-env", "KP"],
            *["--no-llm", "--yes", "--config", str(work / "c.toml")],
        ],
        env={"KP": "pw"},
    )
    assert result.exit_code == 0, result.output
    return result.output


def test_cli_masks_several_files(work: Path) -> None:
    docx, md = str(work / "山田商店_資料.docx"), str(work / "メモ.md")
    output = _mask(work, docx, md, "--file-out-dir", str(work / "o"))
    text = (work / "out.md").read_text(encoding="utf-8")
    assert "## ファイル1：[ORG_001]_資料.docx" in text and "## ファイル2：メモ.md" in text
    assert "山田商店" not in text and text.count("[EMAIL_001]") == 2
    assert [p.name for p in (work / "o").iterdir()] == ["masked_1_[ORG_001]_資料.docx"]
    body = office_text("m.docx", (work / "o" / "masked_1_[ORG_001]_資料.docx").read_bytes()).text
    assert "[ORG_001]の資料" in body
    assert "マスク済みファイル:" in output


def test_cli_single_file_with_dir(work: Path) -> None:
    _mask(work, str(work / "山田商店_資料.docx"), "--file-out-dir", str(work / "o"))
    assert [p.name for p in (work / "o").iterdir()] == ["masked.docx"]
    assert "## ファイル" not in (work / "out.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--file-out", "x.docx"], "--file-out-dir を使って"),
        (["--file-out", "x.docx", "--file-out-dir", "o"], "どちらか1つ"),
    ],
)
def test_cli_file_out_options(work: Path, extra: list[str], message: str) -> None:
    result = runner.invoke(
        app,
        [
            *["mask", str(work / "山田商店_資料.docx"), str(work / "メモ.md"), "--out", "o.md"],
            *[*extra, "--config", str(work / "c.toml")],
        ],
    )
    assert result.exit_code == 2
    assert message in result.output


def test_cli_dir_needs_a_maskable_file(work: Path) -> None:
    result = runner.invoke(
        app,
        [
            *["mask", str(work / "メモ.md"), "--out", "o.md", "--file-out-dir", "o"],
            *["--config", str(work / "c.toml")],
        ],
    )
    assert result.exit_code == 2


# --- 1周目のレビューの指摘


def test_heading_numbers_are_not_leaks(work: Path) -> None:
    (work / "d.csv").write_text("山田商店,ORG\n1,ID\n", encoding="utf-8")
    (work / "a.md").write_text("第1回 山田商店", encoding="utf-8")
    (work / "b.md").write_text("連絡します", encoding="utf-8")
    _mask(work, str(work / "a.md"), str(work / "b.md"))
    text = (work / "out.md").read_text(encoding="utf-8")
    assert "## ファイル1：a.md" in text and "第[ID_001]回" in text


def test_spans_running_into_file_names_are_trimmed() -> None:
    text = "## ファイル1：山田商店_見積.docx\n\n本文"
    locked = bundle.locked_ranges(text)
    span = Span(start=3, end=13, text="ファイル1：山田商店", type=EntityType.ORG, source=Source.LLM)
    assert text[3:13] == span.text
    (kept,) = bundle.unlocked([span], locked)
    assert (kept.start, kept.end, kept.text) == (9, 13, "山田商店")
    assert text[kept.start : kept.end] == kept.text
    before = Span(start=0, end=4, text="前\n##", type=EntityType.ORG, source=Source.LLM)
    shifted = "前\n## ファイル1：x"
    assert [s.text for s in bundle.unlocked([before], bundle.locked_ranges(shifted))] == ["前"]


def test_long_names_are_cut() -> None:
    name = bundle.download_name(12, "[ORG_001]" + "あ" * 120 + ".docx", ".docx")
    assert len(name.encode()) <= 200
    assert name.startswith("masked_12_[ORG_001]あ") and name.endswith("あ.docx")


def test_cli_refuses_to_overwrite_an_input(work: Path) -> None:
    out = work / "o"
    out.mkdir()
    src = out / "masked.docx"
    src.write_bytes(make_office.docx_paragraphs("山田商店の資料"))
    result = runner.invoke(
        app,
        [
            *["mask", str(src), "--out", str(work / "m.md"), "--file-out-dir", str(out)],
            *["--session-pass-env", "KP", "--no-llm", "--yes", "--config", str(work / "c.toml")],
        ],
        env={"KP": "pw"},
    )
    assert result.exit_code == 2
    assert "入力やほかの出力と同じ" in result.output
    assert "山田商店の資料" in office_text("a.docx", src.read_bytes()).text
    assert not (work / "m.md").exists() and not list((work / "s").glob("*"))


# --- 2周目のレビューの指摘


def test_spans_on_both_sides_keep_both_parts() -> None:
    text = "山田商店\n\n## ファイル2：山田商店_見積.docx"
    span = Span(start=0, end=len(text), text=text, type=EntityType.ORG, source=Source.LLM)
    kept = bundle.unlocked([span], bundle.locked_ranges(text))
    assert [k.text for k in kept] == ["山田商店", "山田商店_見積.docx"]
    assert all(text[k.start : k.end] == k.text for k in kept)


def test_ui_uses_recorded_headings(at: AppTest) -> None:  # noqa: F811
    """本文に見出しと同じ形の行がある（前にまとめてマスクした文章など）。"""
    earlier = "## ファイル1：x.md\n\n山田商店\n\n## ファイル2：y.md\n\n本文"
    second = make_office.docx_paragraphs("山田商店の資料")
    at.file_uploader[0].set_value(
        [("前回.md", earlier.encode(), "text/markdown"), ("新しい資料.docx", second, DOCX)]
    ).run()
    click(at, "かくす言葉をさがす")
    ms = at.session_state.mask_state
    assert len(ms.locked) == 2  # 本文の中の見出しの形の行は、固定しない
    click(at, "ミノをかぶせる")
    assert [j.out_name for j in ms.files] == ["masked_2_新しい資料.docx"]


def test_ui_edited_bundle_keeps_extras_in_the_body(at: AppTest) -> None:  # noqa: F811
    from tests.fixtures import make_fixtures

    at.file_uploader[0].set_value(
        [
            ("a.pdf", make_fixtures.with_extras(), "application/pdf"),
            ("b.docx", make_office.docx_paragraphs("山田商店の資料"), DOCX),
        ]
    ).run()
    text = at.text_area(key="input_text").value or ""
    at.text_area(key="input_text").set_value(text + "\n追記").run()
    click(at, "かくす言葉をさがす")
    ms = at.session_state.mask_state
    assert ms.extras_start is None
    assert not any("本文以外の情報" in m.value for m in at.markdown)
    assert ms.file_skipped and ms.files == []


# --- 3周目のレビューの指摘


def test_cut_words_are_found_in_the_body() -> None:
    text = "## ファイル1：山田商店.md\n\n山田商店へ連絡\n\n## ファイル2：b.md\n\n山田商店"
    locked = bundle.locked_ranges(text)
    llm = Span(start=3, end=13, text="ファイル1：山田商店", type=EntityType.ORG, source=Source.LLM)
    spans = bundle.spread(text, [llm], locked)
    starts = [i for i in range(len(text)) if text.startswith("山田商店", i)]
    assert sorted(s.start for s in spans) == starts and len(starts) == 3
    assert all(s.text == "山田商店" and text[s.start : s.end] == s.text for s in spans)


def test_ui_manual_add_across_a_heading_keeps_body_words(at: AppTest) -> None:  # noqa: F811
    at.file_uploader[0].set_value(
        [
            ("山田商店.md", "山田商店へ連絡".encode(), "text/markdown"),
            ("b.md", "本文".encode(), "text/markdown"),
        ]
    ).run()
    click(at, "かくす言葉をさがす")
    ms = at.session_state.mask_state
    ms.spans = [s for s in ms.spans if s.text != "山田商店"]  # 辞書で見つからなかったことにする
    at.session_state["add_type"] = EntityType.ORG
    at.session_state["add_word"] = "ファイル1：山田商店"
    at.run()
    next(b for b in at.button if b.label == "追加する").click().run()
    texts = [s.text for s in at.session_state.mask_state.spans if s.source is Source.MANUAL]
    assert texts.count("山田商店") == 2  # 見出しと本文の両方
    click(at, "ミノをかぶせる")
    assert "山田商店" not in at.session_state.mask_state.result.text


# --- 4周目のレビューの指摘


def test_spread_is_fast_for_many_spans() -> None:
    import time

    text = "山田商店 " * 5000
    spans = [
        Span(
            start=i * 5,
            end=i * 5 + 4,
            text="山田商店",
            type=EntityType.ORG,
            source=Source.DICTIONARY,
        )
        for i in range(5000)
    ]
    began = time.perf_counter()
    assert bundle.spread(text, spans, []) == spans
    locked_text = "## ファイル1：a\n\n" + text
    shifted = [s.model_copy(update={"start": s.start + 14, "end": s.end + 14}) for s in spans]
    assert len(bundle.spread(locked_text, shifted, bundle.locked_ranges(locked_text))) == 5000
    assert time.perf_counter() - began < 2
