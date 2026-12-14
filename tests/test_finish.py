"""フェーズ6（仕上げ）：対応表の自動削除・思わぬエラーの表示・動作環境の確認・README の手順。"""

import os
import re
import shlex
import stat
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from typer.testing import CliRunner

from kakuremino import cli
from kakuremino import config as config_module
from kakuremino.config import Config, DetectConfig, OllamaConfig, StoreConfig
from kakuremino.doctor import Status, check_store
from kakuremino.models import EntityType, MappingEntry
from kakuremino.store.session import SessionStore, expires_at, new_session
from kakuremino.ui import launch

ROOT = Path(__file__).resolve().parents[1]
MAPPINGS = [MappingEntry(token="[ORG_001]", original="山田商店", type=EntityType.ORG)]
runner = CliRunner()


def _saved(store: SessionStore, days_ago: float, now: datetime) -> str:
    session = new_session(MAPPINGS, [], {})
    created = (now - timedelta(days=days_ago)).isoformat(timespec="seconds")
    session = session.model_copy(update={"created_at": created})
    store.save(session, "合言葉")
    return session.session_id


# --- 対応表の自動削除


def test_purge_removes_only_old_sessions(tmp_path: Path) -> None:
    now = datetime.now().astimezone()
    store = SessionStore(tmp_path)
    old = _saved(store, 31, now)
    new = _saved(store, 29, now)
    (tmp_path / "broken.kmino").write_text("こわれたファイル", encoding="utf-8")
    assert store.purge(30, now) == 1
    assert [i.session_id for i in store.list()] == [new]
    assert old not in {p.stem for p in tmp_path.iterdir()}
    assert (tmp_path / "broken.kmino").exists()  # 読めないファイルは消さない


def test_purge_does_nothing_when_disabled(tmp_path: Path) -> None:
    now = datetime.now().astimezone()
    store = SessionStore(tmp_path)
    _saved(store, 1000, now)
    assert store.purge(0, now) == 0
    assert len(store.list()) == 1


def test_purge_without_folder(tmp_path: Path) -> None:
    assert SessionStore(tmp_path / "none").purge(30) == 0


def test_expires_at(tmp_path: Path) -> None:
    now = datetime.now().astimezone()
    store = SessionStore(tmp_path)
    _saved(store, 10, now)
    info = store.list()[0]
    assert abs(expires_at(info, 30) - (now + timedelta(days=20))) < timedelta(seconds=2)


def _config(tmp_path: Path, days: int) -> Path:
    path = tmp_path / "c.toml"
    path.write_text(
        f'[store]\nsession_dir = "{tmp_path}/s"\nauto_delete_days = {days}\n', encoding="utf-8"
    )
    return path


def test_cli_purges_old_sessions(tmp_path: Path) -> None:
    now = datetime.now().astimezone()
    store = SessionStore(tmp_path / "s")
    _saved(store, 40, now)
    new = _saved(store, 1, now)
    result = runner.invoke(cli.app, ["sessions", "list", "--config", str(_config(tmp_path, 30))])
    assert result.exit_code == 0, result.output
    assert "30日より前の対応表を1件、自動で削除しました" in result.output
    assert new in result.output
    assert [i.session_id for i in store.list()] == [new]


@pytest.fixture
def ui_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    cfg = Config(
        ollama=OllamaConfig(host="http://127.0.0.1:9"),
        detect=DetectConfig(dictionary_csv=tmp_path / "d.csv", exclude_csv=tmp_path / "x.csv"),
        store=StoreConfig(session_dir=tmp_path / "s", auto_delete_days=30),
    )
    now = datetime.now().astimezone()
    store = SessionStore(tmp_path / "s")
    _saved(store, 40, now)
    _saved(store, 10, now)
    monkeypatch.setattr(config_module, "load_config", lambda _: cfg)
    monkeypatch.setattr("streamlit.get_option", lambda _: "127.0.0.1")
    return AppTest.from_file(str(Path(launch.__file__).with_name("app.py")), default_timeout=30)


def test_ui_purges_once_and_shows_it(ui_app: AppTest, tmp_path: Path) -> None:
    ui_app.run()
    assert not ui_app.exception
    assert ui_app.session_state.purged == 1
    assert len(SessionStore(tmp_path / "s").list()) == 1
    assert any("1件、自動で削除しました" in i.value for i in ui_app.info)
    assert any("あと20日で自動削除" in t.value for t in ui_app.text)
    assert any("30日たった対応表は" in c.value for c in ui_app.caption)
    ui_app.run()
    assert ui_app.session_state.purged == 1  # 2回目は消さない


# --- 思わぬエラー


def test_cli_hides_unexpected_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom() -> None:
        raise RuntimeError("山田商店")  # 原文を含む例外

    monkeypatch.setattr(cli, "app", boom)
    monkeypatch.delenv("KAKUREMINO_DEBUG", raising=False)
    with pytest.raises(SystemExit) as e:
        cli.run()
    assert e.value.code == 1
    err = capsys.readouterr().err
    assert "思わぬエラーで止まりました（RuntimeError）" in err
    assert "山田商店" not in err
    monkeypatch.setenv("KAKUREMINO_DEBUG", "1")
    with pytest.raises(RuntimeError):
        cli.run()


def test_ui_hides_unexpected_errors(ui_app: AppTest, monkeypatch: pytest.MonkeyPatch) -> None:
    from kakuremino.ui import restore_tab

    def boom(_: Config) -> None:
        raise RuntimeError("山田商店")

    monkeypatch.setattr(restore_tab, "render", boom)
    ui_app.run()
    assert not ui_app.exception
    errors = [e.value for e in ui_app.error]
    assert any("思わぬエラーが起きました（RuntimeError）" in e for e in errors)
    assert not any("山田商店" in e for e in errors)
    assert ui_app.tabs[0].button  # ほかのタブは表示される


# --- 動作環境の確認


def test_store_check(tmp_path: Path) -> None:
    ok = check_store(StoreConfig(session_dir=tmp_path / "a" / "b", auto_delete_days=7))
    assert ok.status is Status.OK and "はじめて保存する" in ok.detail and "7日" in ok.detail
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        if os.access(locked, os.W_OK):
            pytest.skip("root では書きこみを禁止できない")
        assert check_store(StoreConfig(session_dir=locked / "s")).status is Status.NG
    finally:
        locked.chmod(stat.S_IRWXU)


# --- README の手順


def _readme_commands() -> list[list[str]]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    commands = []
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        for line in block.splitlines():
            line = line.split("#", 1)[0].strip()
            if line.startswith("uv run kakuremino "):
                commands.append(shlex.split(line)[3:])
    return commands


def test_readme_has_commands() -> None:
    names = {c[0] for c in _readme_commands()}
    assert {"doctor", "ui", "mask", "restore", "sessions"} <= names


@pytest.mark.parametrize("args", _readme_commands(), ids=" ".join)
def test_readme_commands_are_valid(args: list[str]) -> None:
    """README のコマンドの、サブコマンドとオプションが実在すること（--help で止める）。"""
    result = runner.invoke(cli.app, [*args, "--help"])
    assert result.exit_code == 0, result.output


# --- 1周目のレビューの指摘


def test_restore_keeps_the_session_it_uses(tmp_path: Path) -> None:
    now = datetime.now().astimezone()
    store = SessionStore(tmp_path / "s")
    old = _saved(store, 40, now)
    reply = tmp_path / "reply.md"
    reply.write_text("[ORG_001]の件", encoding="utf-8")
    args = ["restore", str(reply), "--session", old, "--out", str(tmp_path / "r.md")]
    args += ["--session-pass-env", "KP", "--config", str(_config(tmp_path, 30))]
    result = runner.invoke(cli.app, args, env={"KP": "合言葉"})
    assert result.exit_code == 0, result.output
    assert (tmp_path / "r.md").read_text(encoding="utf-8").startswith("山田商店")


def _naive_and_aware(tmp_path: Path) -> SessionStore:
    store = SessionStore(tmp_path / "s")
    now = datetime.now().astimezone()
    _saved(store, 40, now)
    path = next((tmp_path / "s").iterdir())
    data = path.read_text(encoding="utf-8")
    created = re.search(r'"created_at":"([^"]+)"', data)
    assert created
    path.write_text(data.replace(created.group(1), "2020-01-01T00:00:00"), encoding="utf-8")
    _saved(store, 1, now)
    return store


def test_naive_dates_are_listed_and_purged(tmp_path: Path) -> None:
    store = _naive_and_aware(tmp_path)
    assert len(store.list()) == 2
    assert store.purge(30) == 1  # 時差のない古い日時のファイルも、古ければ消す
    assert len(store.list()) == 1


def test_purge_failure_does_not_stop_the_ui(
    ui_app: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(self: SessionStore, days: int, **_: object) -> int:
        raise TypeError("x")

    monkeypatch.setattr(SessionStore, "purge", boom)
    ui_app.run()
    assert not ui_app.exception
    assert ui_app.session_state.purged == -1
    assert any("自動で削除できませんでした" in w.value for w in ui_app.warning)


def test_far_expiry_does_not_overflow(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    _saved(store, 1, datetime.now().astimezone())
    info = store.list()[0]
    assert expires_at(info, 999_999_999).year == 9999
    assert store.purge(36500) == 0
    with pytest.raises(ValueError):
        StoreConfig(auto_delete_days=36501)


# --- 2周目のレビューの指摘


def test_naive_dated_session_can_still_be_opened(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    session = new_session(MAPPINGS, [], {}).model_copy(update={"created_at": "2020-01-01T00:00:00"})
    store.save(session, "合言葉")
    assert store.load(session.session_id, "合言葉").mappings == MAPPINGS


def test_purge_skips_files_it_cannot_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now().astimezone()
    store = SessionStore(tmp_path)
    ids = [_saved(store, 40 + i, now) for i in range(3)]
    stuck = tmp_path / f"{ids[1]}.kmino"
    original = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self == stuck:
            raise PermissionError("消せない")
        original(self, missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    assert store.purge(30, now) == 2
    assert [i.session_id for i in store.list()] == [ids[1]]


def test_store_check_with_unreadable_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(self: Path, **_: object) -> bool:
        raise PermissionError("見られない")

    monkeypatch.setattr(Path, "exists", denied)
    assert check_store(StoreConfig(session_dir=tmp_path / "s")).status is Status.NG
