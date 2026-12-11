"""データモデル。"""

from enum import Enum

from pydantic import BaseModel, ConfigDict


class EntityType(str, Enum):  # noqa: UP042  （実装計画 §4 の定義に合わせる）
    PERSON = "PERSON"
    ORG = "ORG"
    ADDRESS = "ADDRESS"
    PHONE = "PHONE"
    EMAIL = "EMAIL"
    POSTAL = "POSTAL"
    DATE = "DATE"
    AMOUNT = "AMOUNT"
    NUMBER = "NUMBER"
    ID = "ID"
    URL = "URL"
    PROJECT = "PROJECT"
    CUSTOM = "CUSTOM"


class Source(str, Enum):  # noqa: UP042
    DICTIONARY = "dictionary"
    REGEX = "regex"
    LLM = "llm"
    MANUAL = "manual"


TYPE_LABELS: dict[EntityType, str] = {
    EntityType.PERSON: "人名",
    EntityType.ORG: "会社・組織",
    EntityType.ADDRESS: "住所",
    EntityType.PHONE: "電話番号",
    EntityType.EMAIL: "メール",
    EntityType.POSTAL: "郵便番号",
    EntityType.DATE: "日付",
    EntityType.AMOUNT: "金額",
    EntityType.NUMBER: "数字",
    EntityType.ID: "ID・番号",
    EntityType.URL: "URL",
    EntityType.PROJECT: "案件名",
    EntityType.CUSTOM: "そのほか",
}

SOURCE_LABELS: dict[Source, str] = {
    Source.DICTIONARY: "辞書",
    Source.REGEX: "正規表現",
    Source.LLM: "LLM",
    Source.MANUAL: "手動",
}


class _Model(BaseModel):
    # 検証エラーの文面に原文が混ざらないようにする
    model_config = ConfigDict(hide_input_in_errors=True)


class Span(_Model):
    start: int
    end: int
    text: str
    type: EntityType
    source: Source
    confidence: float = 1.0
    enabled: bool = True


class MappingEntry(_Model):
    token: str
    original: str
    type: EntityType
    variants: list[str] = []
    # 桁だけ残すモードなど、複数の元の値が同じ表記になり元に戻せないものは False
    restorable: bool = True


class Session(_Model):
    session_id: str
    created_at: str
    source_files: list[str]
    mappings: list[MappingEntry]
    settings_snapshot: dict[str, str | float | bool | None]
