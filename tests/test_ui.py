from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from kakuremino import config as config_module
from kakuremino.config import Config, DetectConfig, OllamaConfig, StoreConfig
from kakuremino.ui import launch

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
