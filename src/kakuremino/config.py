"""設定の読み込み（TOML）。"""

import tomllib
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

DEFAULT_CONFIG_PATH = Path("~/.kakuremino/config.toml")
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

UserPath = Annotated[Path, AfterValidator(Path.expanduser), Field(validate_default=True)]


class ConfigError(Exception):
    """設定ファイルが読めない、または内容が正しくない。"""


class _Section(BaseModel):
    # 項目名の書き間違いに気づけるよう、未知の項目はエラーにする
    model_config = ConfigDict(extra="forbid")


class OllamaConfig(_Section):
    host: str = "http://127.0.0.1:11434"
    allow_remote: bool = False
    model: str = "qwen3:8b"
    think: bool = False
    concurrency: int = Field(default=2, ge=1)
    timeout_sec: float = Field(default=120, gt=0)

    @property
    def is_local(self) -> bool:
        host = self.host if "://" in self.host else f"http://{self.host}"
        try:
            return urlsplit(host).hostname in LOCAL_HOSTS
        except ValueError:
            return False


class DetectConfig(_Section):
    types: list[str] = [
        "PERSON",
        "ORG",
        "ADDRESS",
        "PHONE",
        "EMAIL",
        "POSTAL",
        "AMOUNT",
        "ID",
        "URL",
        "PROJECT",
    ]
    chunk_chars: int = Field(default=1500, gt=0)
    chunk_overlap: int = Field(default=200, ge=0)
    dictionary_csv: UserPath = Path("~/.kakuremino/dictionary.csv")
    exclude_csv: UserPath = Path("~/.kakuremino/exclude.csv")


class MaskConfig(_Section):
    token_format: str = "[{type}_{num:03d}]"
    numbers_mode: Literal["token", "scale", "magnitude", "keep"] = "token"
    add_instruction_header: bool = True


class PdfConfig(_Section):
    scan_text_threshold: int = Field(default=20, ge=0)
    ocr_engine: Literal["tesseract", "ollama_vision"] = "tesseract"
    ocr_vision_model: str = "qwen2.5vl:7b"
    min_font_size: float = Field(default=4, gt=0)


class StoreConfig(_Section):
    session_dir: UserPath = Path("~/.kakuremino/sessions")
    auto_delete_days: int = Field(default=0, ge=0)


class Config(_Section):
    ollama: OllamaConfig = OllamaConfig()
    detect: DetectConfig = DetectConfig()
    mask: MaskConfig = MaskConfig()
    pdf: PdfConfig = PdfConfig()
    store: StoreConfig = StoreConfig()


def load_config(path: Path | None = None) -> Config:
    """設定を読み込む。path を省略し、既定の場所にも無ければ既定値を返す。"""
    target = (path or DEFAULT_CONFIG_PATH).expanduser()
    if path is None and not target.exists():
        return Config()
    try:
        return Config.model_validate(tomllib.loads(target.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"設定ファイルを読めません: {target}（{e}）") from e
    except ValidationError as e:
        details = "\n".join(
            f"  - {'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()
        )
        raise ConfigError(f"設定ファイルの内容が正しくありません: {target}\n{details}") from e
