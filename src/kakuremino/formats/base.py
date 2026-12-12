"""ファイル形式ごとの処理で共通に使うもの（実装計画 §8.1）。"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

# 本文以外の情報（メタデータ・注釈など）を、本文のあとにまとめるときの見出し
EXTRAS_HEADING = "<!-- 本文以外の情報（メタデータ・注釈など） -->"


class FormatError(Exception):
    """ファイルを読めない。文面は利用者にそのまま見せる（原文を含めない）。"""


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
    """形式ごとの処理。マスク・復元をファイルに書き戻す処理はフェーズ4で加える。"""

    def extract_text(self, path: Path) -> ExtractedDoc: ...
