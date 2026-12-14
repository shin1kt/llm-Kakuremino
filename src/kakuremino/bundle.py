"""複数のファイルを、1つの文章にまとめてマスクする（画面と CLI で共通）。

ファイルごとに見出し「## ファイル1：名前」を付けて1つの文章にまとめ、検出・レビュー・マスクを
1回で行う。同じ語には、どのファイルでも同じトークンが付き、対応表も1つになる。
見出しの名前もマスクの対象（ファイル名に社名などが入ることがあるため）。見出しの
「## ファイル1：」の部分はマスクしない（あとでファイルごとに分けるのに使うため）。

ファイルが1つだけのときは、見出しを付けず、これまでどおりそのファイルの文章だけにする。
"""

import re
from dataclasses import dataclass, field

from kakuremino.formats.base import ExtractedDoc
from kakuremino.models import Span

_HEADING = "## ファイル{n}："
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


@dataclass(frozen=True)
class Part:
    """読みこんだファイル1つ。"""

    name: str
    doc: ExtractedDoc
    # マスク済みファイルを作れる形式（PDF・Office）なら、元のファイル
    data: bytes | None = None


@dataclass(frozen=True)
class Bundle:
    text: str
    parts: list[Part]
    # マスクしない範囲（見出しの「## ファイル1：」の部分）
    locked: list[tuple[int, int]] = field(default_factory=list)

    @property
    def notices(self) -> list[str]:
        if len(self.parts) == 1:
            return list(self.parts[0].doc.notices)
        return [f"{p.name}：{n}" for p in self.parts for n in p.doc.notices]

    @property
    def label(self) -> str:
        """画面に出す名前（原文のファイル名。クラウドAIにはわたさない）。"""
        if len(self.parts) == 1:
            return self.parts[0].name
        return f"{len(self.parts)}つのファイル（{'、'.join(p.name for p in self.parts)}）"


def combine(parts: list[Part]) -> Bundle:
    if len(parts) == 1:
        return Bundle(parts[0].doc.text, parts)
    text, locked = "", []
    for n, part in enumerate(parts, start=1):
        if text:
            text += "\n\n"
        heading = _HEADING.format(n=n)
        locked.append((len(text), len(text) + len(heading)))
        text += f"{heading}{_one_line(part.name)}\n\n{part.doc.text.strip()}"
    return Bundle(text + "\n", parts, locked)


def _one_line(name: str) -> str:
    return " ".join(name.split())


_HEADINGS = re.compile(r"(?m)^## ファイル\d+：")


def locked_ranges(text: str) -> list[tuple[int, int]]:
    """文章の中の見出しの「## ファイル1：」の部分。書きかえた文章でも、いまの位置をさがす。"""
    return [(m.start(), m.end()) for m in _HEADINGS.finditer(text)]


def unlocked(spans: list[Span], locked: list[tuple[int, int]]) -> list[Span]:
    """見出しの「## ファイル1：」の部分にかかる語を除く。"""
    return [s for s in spans if not any(s.start < end and start < s.end for start, end in locked)]


def masked_names(masked_text: str, count: int) -> list[str]:
    """マスク済みの文章の見出しから、ファイルごとのマスク済みの名前を取り出す。

    見つからないときは「ファイル1」のような名前にする。"""
    if count == 1:
        return []
    names, pos = [], 0
    for n in range(1, count + 1):
        heading = "\n" + _HEADING.format(n=n) if n > 1 else _HEADING.format(n=n)
        at = masked_text.find(heading, pos)
        if at < 0 or (n == 1 and at != 0):
            names.append(f"ファイル{n}")
            continue
        start = at + len(heading)
        end = masked_text.find("\n", start)
        names.append(masked_text[start : end if end >= 0 else None].strip() or f"ファイル{n}")
        pos = start
    return names


def download_name(n: int, masked_name: str, suffix: str) -> str:
    """マスク済みファイルの保存名。元のファイル名は使わない（社名などが入ることがあるため）。"""
    stem = _UNSAFE.sub("_", masked_name).strip(" .") or f"ファイル{n}"
    if not stem.lower().endswith(suffix.lower()):
        stem += suffix
    return f"masked_{n}_{stem}"
