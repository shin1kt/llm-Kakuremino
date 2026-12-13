"""ファイル形式ごとの処理で共通に使うもの（実装計画 §8.1）。"""

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from kakuremino.models import MappingEntry
from kakuremino.restore.report import RestoreReport

# 本文以外の情報（メタデータ・注釈など）を、本文のあとにまとめるときの見出し
EXTRAS_HEADING = "<!-- 本文以外の情報（メタデータ・注釈など） -->"


class FormatError(Exception):
    """ファイルを読めない。文面は利用者にそのまま見せる（原文を含めない）。"""


@dataclass(frozen=True)
class MaskedFile:
    """マスク済みファイル（入力と同じ形式）。"""

    data: bytes
    # 書き出したときの注意（数値のセルを文字列にしたなど）。原文は含めない
    notices: list[str]


class LeakError(FormatError):
    """マスクしたファイルに、元の語が残っている。"""

    def __init__(
        self,
        tokens: list[str],
        parts: list[str] | None = None,
        hint: str = "語が段落やセルをまたいでいるおそれがあります。",
    ) -> None:
        self.tokens = tokens
        self.parts = parts or []
        more = " など" if len(self.parts) > 3 else ""
        where = (
            f"置き換えられない場所（{'、'.join(self.parts[:3])}{more}）に残っています。"
            if self.parts
            else hint
        )
        super().__init__(
            f"マスクしたファイルに、{len(tokens)}種類の元の語が残っています"
            f"（{'、'.join(tokens)}）。{where}ファイルは作りませんでした。"
        )


@dataclass(frozen=True)
class ExtractedDoc:
    body: str
    # 本文以外の情報。「作成者: 山田太郎」のような1項目ずつ
    extras: list[str] = field(default_factory=list)
    # 利用者への注意（OCR が必要なページなど）。原文は含めない
    notices: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        """検出・マスクに使う全文。本文以外の情報は末尾にまとめる。"""
        if not self.extras:
            return self.body
        items = "\n".join(f"- {e}" for e in self.extras)
        return f"{self.body.rstrip()}\n\n{EXTRAS_HEADING}\n{items}\n"

    @property
    def extras_start(self) -> int | None:
        """全文のうち、本文以外の情報が始まる位置。"""
        if not self.extras:
            return None
        return len(self.body.rstrip()) + 2


class DocumentHandler(Protocol):
    """形式ごとの処理。"""

    def extract_text(self, path: Path) -> ExtractedDoc: ...


class RewritableHandler(DocumentHandler, Protocol):
    """マスク・復元を、元の書式のままファイルに書きもどせる形式（Word・Excel・PowerPoint）。"""

    def apply_mask(self, path: Path, mappings: list[MappingEntry], out: Path) -> list[str]:
        """マスクしたファイルを書き出し、利用者への注意を返す。"""
        ...

    def apply_restore(
        self,
        path: Path,
        mappings: list[MappingEntry],
        out: Path,
        scale_factor: Decimal | None = None,
    ) -> RestoreReport: ...
