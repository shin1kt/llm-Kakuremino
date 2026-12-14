from datetime import datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from kakuremino import config as config_module
from kakuremino.config import Config, DetectConfig, OllamaConfig, StoreConfig
from kakuremino.store.session import SessionInfo
from kakuremino.ui import launch
from kakuremino.ui.restore_tab import session_label
from tests.fixtures import make_fixtures, make_office

APP = Path(launch.__file__).with_name("app.py")
TEXT = "山田商店 sato@example.com 合計1,000円"


@pytest.fixture
def at(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    cfg = Config(
        # つながらない接続先。LLM なしの動きを確かめる
        ollama=OllamaConfig(host="http://127.0.0.1:9"),
        detect=DetectConfig(dictionary_csv=tmp_path / "d.csv", exclude_csv=tmp_path / "x.csv"),
        store=StoreConfig(session_dir=tmp_path / "s"),
    )
    (tmp_path / "d.csv").write_text("山田商店,ORG\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "load_config", lambda _: cfg)
    monkeypatch.setattr("streamlit.get_option", lambda _: "127.0.0.1")
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def click(at: AppTest, label: str) -> None:
    next(b for b in at.button if b.label.startswith(label)).click().run()
    assert not at.exception, at.exception


def detect(at: AppTest) -> None:
    at.text_area(key="input_text").set_value(TEXT).run()
    click(at, "かくす言葉をさがす")


def test_whole_flow(at: AppTest, tmp_path: Path) -> None:
    detect(at)
    assert any("LLMでさがせませんでした" in e.value for e in at.error)

    click(at, "ミノをかぶせる（3種類）")
    assert any(c.value.endswith("[ORG_001] [EMAIL_001] 合計[AMOUNT_001]") for c in at.code)

    for label in ("合言葉（パスワード）", "合言葉をもう一度"):
        next(t for t in at.text_input if t.label == label).set_value("pw")
    click(at, "対応表を保存")
    assert len(list((tmp_path / "s").iterdir())) == 1

    at.text_area(key="reply_text").set_value("【ORG_001】と[ORG_009]").run()
    click(at, "ミノを脱がせる")
    assert any(c.value == "山田商店と[ORG_009]" for c in at.code)


def test_toggle_off_and_manual_add(at: AppTest) -> None:
    detect(at)
    next(t for t in at.toggle if t.label.startswith("山田商店")).set_value(False).run()
    at.selectbox(key="add_type").set_value(at.selectbox(key="add_type").options[0])
    at.text_input(key="add_word").set_value("合計").run()
    click(at, "追加する")
    click(at, "ミノをかぶせる（3種類）")
    assert any(c.value.endswith("山田商店 [EMAIL_001] [PERSON_001][AMOUNT_001]") for c in at.code)


def test_settings_survive_stage_changes(at: AppTest) -> None:
    detect(at)
    at.radio(key="set_numbers").set_value("keep").run()
    click(at, "ミノをかぶせる")
    assert any(c.value.endswith("合計1,000円") for c in at.code)
    click(at, "← レビューにもどる")
    assert at.radio(key="set_numbers").value == "keep"
    click(at, "資料をえらびなおす")
    assert at.text_area(key="input_text").value == TEXT


def test_password_mismatch_is_not_saved(at: AppTest, tmp_path: Path) -> None:
    detect(at)
    click(at, "ミノをかぶせる")
    next(t for t in at.text_input if t.label == "合言葉（パスワード）").set_value("a")
    next(t for t in at.text_input if t.label == "合言葉をもう一度").set_value("b")
    click(at, "対応表を保存")
    assert any("一致しません" in e.value for e in at.error)
    assert not (tmp_path / "s").exists()


def test_launch_options_keep_app_local() -> None:
    cmd = launch.command(None, 8501)
    assert "--server.address=127.0.0.1" in cmd
    assert "--browser.gatherUsageStats=false" in cmd


def test_detecting_again_keeps_manual_choices(at: AppTest) -> None:
    detect(at)
    next(t for t in at.toggle if t.label.startswith("山田商店")).set_value(False).run()
    at.text_input(key="add_word").set_value("合計").run()
    click(at, "追加する")
    click(at, "もう一度さがす")
    click(at, "ミノをかぶせる（3種類）")
    assert any("山田商店 [EMAIL_001] [PERSON_001]" in c.value for c in at.code)


def test_unsaved_session_can_still_be_restored(at: AppTest) -> None:
    detect(at)
    click(at, "ミノをかぶせる")
    click(at, "保存せずにつぎへ")
    at.text_area(key="reply_text").set_value("[ORG_001]").run()
    click(at, "ミノを脱がせる")
    assert any(c.value == "山田商店" for c in at.code)


def test_saving_excludes_keeps_dictionary_editor(at: AppTest) -> None:
    at.text_area(key="exclude_0").set_value("東京").run()
    click(at, "かくさない言葉を保存")
    assert at.session_state.dict_version == 0
    assert at.text_area(key="exclude_1").value == "東京"


def test_session_labels_are_distinct() -> None:
    now = datetime.now().astimezone()
    infos = [SessionInfo(session_id=i * 8, created_at=now, count=1) for i in "ab"]
    assert len({session_label(i) for i in infos}) == 2


def test_pdf_upload_shows_notices_and_extras(at: AppTest) -> None:
    at.file_uploader[0].upload("a.pdf", make_fixtures.with_extras(), "application/pdf").run()
    assert not at.exception
    assert "作成者: 鈴木一郎" in (at.text_area(key="input_text").value or "")
    assert any("添付ファイル" in w.value for w in at.warning)
    assert any("人の目でもよく確かめてください" in w.value for w in at.warning)
    click(at, "かくす言葉をさがす")
    assert any("添付ファイル" in w.value for w in at.warning)
    assert any("本文以外の情報" in m.value for m in at.markdown)


def test_scanned_pdf_needs_ocr(at: AppTest) -> None:
    at.file_uploader[0].upload("s.pdf", make_fixtures.scanned(), "application/pdf").run()
    # Tesseract があれば OCR する（この画像には文字がない）。なければ OCR が必要と出す
    assert any("2ページ" in w.value and "OCR" in w.value for w in at.warning)


def test_broken_pdf_shows_error(at: AppTest) -> None:
    at.file_uploader[0].upload("b.pdf", b"%PDF broken", "application/pdf").run()
    assert any("PDFとして読めません" in e.value for e in at.error)


def test_notices_and_extras_survive_editing(at: AppTest) -> None:
    at.file_uploader[0].upload("s.pdf", make_fixtures.scanned(), "application/pdf").run()
    scanned = at.text_area(key="input_text").value or ""
    at.text_area(key="input_text").set_value(scanned + "\n書きたした文章").run()
    click(at, "かくす言葉をさがす")
    assert any("2ページ" in w.value and "OCR" in w.value for w in at.warning)

    click(at, "資料をえらびなおす")
    at.file_uploader[0].upload("a.pdf", make_fixtures.with_extras(), "application/pdf").run()
    text = at.text_area(key="input_text").value or ""
    at.text_area(key="input_text").set_value("追記\n" + text.replace("\r", "")).run()
    click(at, "かくす言葉をさがす")
    assert any("本文以外の情報" in m.value for m in at.markdown)
    assert not any("OCR" in w.value for w in at.warning)


def test_notices_are_dropped_for_unrelated_text(at: AppTest) -> None:
    at.file_uploader[0].upload("s.pdf", make_fixtures.scanned(), "application/pdf").run()
    at.text_area(key="input_text").set_value(TEXT).run()
    assert not any("OCR" in w.value for w in at.warning)
    click(at, "かくす言葉をさがす")
    assert not any("OCR" in w.value for w in at.warning)


def test_failed_upload_drops_previous_notices(at: AppTest) -> None:
    at.file_uploader[0].upload("s.pdf", make_fixtures.scanned(), "application/pdf").run()
    at.file_uploader[0].upload("b.pdf", b"%PDF broken", "application/pdf").run()
    assert not any("OCR" in w.value for w in at.warning)


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_docx_upload_gives_masked_file_and_restores_it(at: AppTest) -> None:
    from kakuremino.formats.office import extract_bytes

    data = make_office.docx_paragraphs("山田商店の資料", "連絡先 sato@example.com")
    at.file_uploader[0].upload("a.docx", data, DOCX).run()
    assert not at.exception
    assert "山田商店の資料" in (at.text_area(key="input_text").value or "")
    click(at, "かくす言葉をさがす")
    click(at, "ミノをかぶせる")
    buttons = [b for b in at.get("download_button") if "マスク済みファイル" in b.proto.label]
    assert buttons
    masked = at.session_state.mask_state.files[0].masked.data
    assert "山田商店" not in extract_bytes("m.docx", masked).text

    click(at, "保存せずにつぎへ")
    at.file_uploader[1].upload("m.docx", masked, DOCX).run()
    click(at, "ミノを脱がせる")
    restored = at.session_state.restore_state.restored_file
    assert restored is not None
    assert extract_bytes("r.docx", restored[1]).body == extract_bytes("a.docx", data).body
    assert any("ファイル（.docx）で保存" in b.proto.label for b in at.get("download_button"))


def test_masked_file_leak_is_reported(at: AppTest) -> None:
    data = make_office.docx_paragraphs("担当 山田", "商店 です")
    at.file_uploader[0].upload("a.docx", data, DOCX).run()
    click(at, "かくす言葉をさがす")
    click(at, "ミノをかぶせる")
    assert any("ファイルは作りませんでした" in e.value for e in at.error)


def test_edited_reply_is_restored_as_text(at: AppTest) -> None:
    detect(at)
    click(at, "ミノをかぶせる")
    click(at, "保存せずにつぎへ")
    data = make_office.docx_paragraphs("[ORG_001] へ")
    at.file_uploader[1].upload("m.docx", data, DOCX).run()
    at.text_area(key="reply_text").set_value("[ORG_001] さま").run()
    assert any("テキストだけをもどします" in c.value for c in at.caption)
    click(at, "ミノを脱がせる")
    assert at.session_state.restore_state.restored_file is None
    assert any(c.value == "山田商店 さま" for c in at.code)


def test_edited_upload_gives_no_masked_file(at: AppTest) -> None:
    data = make_office.docx_paragraphs("山田商店の資料", "消す段落")
    at.file_uploader[0].upload("a.docx", data, DOCX).run()
    text = at.text_area(key="input_text").value or ""
    at.text_area(key="input_text").set_value(text.replace("消す段落", "")).run()
    assert any("マスク済みファイルは作りません" in c.value for c in at.caption)
    click(at, "かくす言葉をさがす")
    click(at, "ミノをかぶせる")
    assert at.session_state.mask_state.files == []
    assert not [b for b in at.get("download_button") if "マスク済みファイル" in b.proto.label]


def test_pdf_upload_gives_masked_pdf(at: AppTest, tmp_path: Path) -> None:
    from kakuremino.config import PdfConfig
    from kakuremino.formats.pdf.extract import extract_bytes

    (tmp_path / "d.csv").write_text(f"{make_fixtures.REDACT_NAME},PERSON\n", encoding="utf-8")
    at.file_uploader[0].upload("a.pdf", make_fixtures.to_redact(), "application/pdf").run()
    click(at, "かくす言葉をさがす")
    click(at, "ミノをかぶせる")
    assert any("マスク済みファイル（.pdf）" in b.proto.label for b in at.get("download_button"))
    masked = at.session_state.mask_state.files[0].masked.data
    assert make_fixtures.REDACT_NAME not in extract_bytes(masked, PdfConfig()).text
