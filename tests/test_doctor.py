import shutil
import socket
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kakuremino import cli
from kakuremino.config import OllamaConfig
from kakuremino.doctor import Check, Status, check_ollama, check_tesseract

runner = CliRunner()


def statuses(checks: list[Check]) -> list[Status]:
    return [c.status for c in checks]


def test_model_found() -> None:
    assert statuses(check_ollama(OllamaConfig(), lambda _: ["qwen3:8b"])) == [Status.OK, Status.OK]


def test_model_without_tag_means_latest() -> None:
    checks = check_ollama(OllamaConfig(model="foo"), lambda _: ["foo:latest"])
    assert statuses(checks) == [Status.OK, Status.OK]


def test_model_missing() -> None:
    checks = check_ollama(OllamaConfig(), lambda _: ["qwen3:14b"])
    assert statuses(checks) == [Status.OK, Status.NG]
    assert "ollama pull qwen3:8b" in checks[1].detail


def test_ollama_not_running() -> None:
    # 空いているポートを選び、本物のクライアントで接続に失敗させる
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    assert statuses(check_ollama(OllamaConfig(host=f"http://127.0.0.1:{port}"))) == [Status.NG]


def test_remote_host_is_never_contacted() -> None:
    def fetch(_: OllamaConfig) -> list[str]:
        raise AssertionError("接続してはいけない")

    assert statuses(check_ollama(OllamaConfig(host="http://192.0.2.1:11434"), fetch)) == [Status.NG]


def test_remote_host_warns_when_allowed() -> None:
    cfg = OllamaConfig(host="http://192.0.2.1:11434", allow_remote=True)
    assert statuses(check_ollama(cfg, lambda _: ["qwen3:8b"])) == [Status.WARN, Status.OK]


def test_tesseract_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _: None)
    assert check_tesseract().status is Status.WARN


@pytest.mark.parametrize(("status", "code"), [(Status.OK, 0), (Status.WARN, 0), (Status.NG, 1)])
def test_doctor_exit_code(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, status: Status, code: int
) -> None:
    path = tmp_path / "c.toml"
    path.touch()
    monkeypatch.setattr(cli, "run_checks", lambda _: [Check("項目", status, "詳細")])
    result = runner.invoke(cli.app, ["doctor", "--config", str(path)])
    assert result.exit_code == code
    assert f"[{status.value}] 項目: 詳細" in result.output


def test_doctor_bad_config(tmp_path: Path) -> None:
    result = runner.invoke(cli.app, ["doctor", "--config", str(tmp_path / "none.toml")])
    assert result.exit_code == 2
