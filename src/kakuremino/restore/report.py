"""復元の結果。"""

from dataclasses import dataclass, field
from enum import Enum


class Kind(Enum):
    PLAIN = "plain"
    RESTORED = "restored"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Segment:
    """復元後のテキストの一部。画面での色分けに使う。"""

    text: str
    kind: Kind


@dataclass
class RestoreReport:
    segments: list[Segment] = field(default_factory=list)
    restored: int = 0
    # 書き方が崩れていたが復元できたもの（AIの出力での表記）
    fuzzy: list[str] = field(default_factory=list)
    # 対応表にないトークン
    unknown: list[str] = field(default_factory=list)
    # 一度も出てこなかったトークン
    unused: list[str] = field(default_factory=list)
    # マスクのしかた上、元に戻せない表記（桁だけ残すモード）
    irreversible: list[str] = field(default_factory=list)
    # 係数を掛けるモードで対応表にない金額と、係数で割り戻した参考値
    estimates: list[tuple[str, str]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(s.text for s in self.segments)
