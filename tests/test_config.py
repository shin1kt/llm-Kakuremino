import tomllib
from pathlib import Path

import pytest

from kakuremino import config
from kakuremino.config import Config, ConfigError, OllamaConfig, load_config

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"


def test_example_matches_defaults() -> None:
    assert load_config(EXAMPLE) == Config()


def test_example_lists_every_option() -> None:
    raw = tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))
    dumped = Config().model_dump()
    assert {k: set(v) for k, v in raw.items()} == {k: set(v) for k, v in dumped.items()}


def test_defaults_when_no_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "DEFAULT_CONFIG_PATH", tmp_path / "none.toml")
    assert load_config() == Config()


def test_home_is_expanded() -> None:
    assert Config().store.session_dir == Path.home() / ".kakuremino/sessions"


def test_partial_override(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text('[ollama]\nmodel = "gemma3:12b"\n', encoding="utf-8")
    cfg = load_config(path)
    assert cfg.ollama.model == "gemma3:12b"
    assert cfg.ollama.concurrency == 2


@pytest.mark.parametrize(
    "body", ["[ollama]\nmodle = 'x'", "[mask]\nnumbers_mode = 'x'", "not toml", None]
)
def test_invalid_config(tmp_path: Path, body: str | None) -> None:
    path = tmp_path / "c.toml"
    if body is not None:
        path.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://localhost:11434", True),
        ("localhost:11434", True),
        ("http://[::1]:11434", True),
        ("http://192.168.0.5:11434", False),
        ("http://localhost.example.com", False),
        ("http://localhost@example.com", False),
        ("http://[broken", False),
        ("", False),
    ],
)
def test_is_local(host: str, expected: bool) -> None:
    assert OllamaConfig(host=host).is_local is expected
