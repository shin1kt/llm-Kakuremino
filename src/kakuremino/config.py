"""設定の読み込み（TOML）。"""

import tomllib
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

from kakuremino.models import EntityType

DEFAULT_CONFIG_PATH = Path("~/.kakuremino/config.toml")
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

UserPath = Annotated[Path, AfterValidator(Path.expanduser), Field(validate_default=True)]


class ConfigError(Exception):
    """設定ファイルが読めない、または内容が正しくない。"""


def check_token_format(value: str) -> str:
    try:
        tokens = {
            value.format(type=t.value, num=n) for t in EntityType for n in (1, 2, 10, 11, 100, 1000)
        }
    except (LookupError, ValueError, AttributeError) as e:
        raise ValueError("使えるのは {type} と {num} だけです") from e
    if len(tokens) != len(EntityType) * 6:
        raise ValueError("{type} と {num} の両方を入れてください")
    if any(c.isspace() for t in tokens for c in t):
        raise ValueError("空白や改行は使えません")
    return value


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
    types: list[EntityType] = [
        EntityType.PERSON,
        EntityType.ORG,
        EntityType.ADDRESS,
        EntityType.PHONE,
        EntityType.EMAIL,
        EntityType.POSTAL,
        EntityType.AMOUNT,
        EntityType.ID,
        EntityType.URL,
        EntityType.PROJECT,
    ]
    prompt_file: str = ""
    chunk_chars: int = Field(default=1500, gt=0)
    chunk_overlap: int = Field(default=200, ge=0)
    dictionary_csv: UserPath = Path("~/.kakuremino/dictionary.csv")
    exclude_csv: UserPath = Path("~/.kakuremino/exclude.csv")

    @model_validator(mode="after")
    def _check_overlap(self) -> Self:
        if self.chunk_overlap * 2 > self.chunk_chars:
            raise ValueError("chunk_overlap は chunk_chars の半分以下にしてください")
        return self


class MaskConfig(_Section):
    token_format: Annotated[str, AfterValidator(check_token_format)] = "[{type}_{num:03d}]"
    numbers_mode: Literal["token", "scale", "magnitude", "keep"] = "token"
    add_instruction_header: bool = True


class PdfConfig(_Section):
    scan_text_threshold: int = Field(default=20, ge=0)
    # スキャンしたページを OCR するか
    ocr: bool = True
    ocr_engine: Literal["tesseract", "ollama_vision"] = "tesseract"
    ocr_vision_model: str = "qwen2.5vl:7b"
    min_font_size: float = Field(default=4, gt=0)


class StoreConfig(_Section):
    session_dir: UserPath = Path("~/.kakuremino/sessions")
    # 0 = 自動削除しない。上限は100年（日時の計算があふれないように）
    auto_delete_days: int = Field(default=0, ge=0, le=36500)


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
