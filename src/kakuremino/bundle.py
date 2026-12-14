"""複数のファイルを、1つの文章にまとめてマスクする（画面と CLI で共通）。

ファイルごとに見出し「## ファイル1：名前」を付けて1つの文章にまとめ、検出・レビュー・マスクを
1回で行う。同じ語には、どのファイルでも同じトークンが付き、対応表も1つになる。
見出しの名前もマスクの対象（ファイル名に社名などが入ることがあるため）。見出しの
「## ファイル1：」の部分はマスクしない（あとでファイルごとに分けるのに使うため）。

ファイルが1つだけのときは、見出しを付けず、これまでどおりそのファイルの文章だけにする。
"""

import re
from dataclasses import dataclass, field

from kakuremino.detect import find_everywhere
from kakuremino.formats.base import ExtractedDoc
from kakuremino.models import MappingEntry, Span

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
    """見出しの「## ファイル1：」の部分にかかる語を、その部分の外だけにする。

    「ファイル1：山田商店」のように、ファイル名まで続く語は「山田商店」にする（除いてしまうと、
    ファイル名の語がマスクされずに残るため）。前後の両方にかかる語は、両方の部分を残す。
    すっかり中に入る語は除く。"""
    pieces = list(spans)
    for start, end in locked:
        next_pieces: list[Span] = []
        for span in pieces:
            if not (span.start < end and start < span.end):
                next_pieces.append(span)
                continue
            for a, b in ((span.start, start), (end, span.end)):
                if a < b and (cut := _cut(span, a, b)) is not None:
                    next_pieces.append(cut)
        pieces = next_pieces
    return pieces


def spread(text: str, spans: list[Span], locked: list[tuple[int, int]]) -> list[Span]:
    """unlocked のうえ、縮めた語を文章全体でさがしなおして加える。

    「ファイル1：山田商店」を「山田商店」に縮めても、もとの語は見出しにしかないので、
    本文の「山田商店」は見つかっていない。縮めた語として、本文でもマスクするため。"""
    if not locked:
        return list(spans)
    kept = unlocked(spans, locked)
    # 縮めた語は新しく作ったもの。元のままの語は同じもの（is）なので、id で見分ける
    original = {id(s) for s in spans}
    cut = {s.text: (s.type, s.source) for s in kept if id(s) not in original}
    if not cut:
        return kept
    seen = {(s.start, s.end) for s in kept}
    found = unlocked(find_everywhere(text, cut), locked)
    return kept + [s for s in found if (s.start, s.end) not in seen]


def _cut(span: Span, start: int, end: int) -> Span | None:
    text = span.text[start - span.start : end - span.start]
    # 前後の空白は語に入れない
    lead = len(text) - len(text.lstrip())
    text = text.strip()
    if not text:
        return None
    begin = start + lead
    return span.model_copy(update={"start": begin, "end": begin + len(text), "text": text})


def without_headings(text: str) -> str:
    """もれチェック用。見出しの「## ファイル1：」の部分を除いた文章。

    その部分はマスクしないので、数字の「1」などをマスクしたときに、もれとまちがえないように。"""
    return _HEADINGS.sub("## ：", text)


def masked_name(name: str, mappings: list[MappingEntry]) -> str:
    """ファイル名に、対応表の置き換えをかけた名前（見出しのファイル名と同じ語がトークンになる）。

    マスク済みの文章から見出しをさがすと、本文に同じ形の行があるときに取りちがえるので、
    元のファイル名から作る。長い語から置き換える。"""
    words = sorted(
        ((w, m.token) for m in mappings for w in {m.original, *m.variants} if w),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
    out = _one_line(name)
    for word, token in words:
        out = out.replace(word, token)
    return out


# ファイル名の長さの上限（バイト）。多くのファイルシステムの上限 255 より少なくする
_MAX_NAME_BYTES = 200


def download_name(n: int, masked_name: str, suffix: str) -> str:
    """マスク済みファイルの保存名。元のファイル名は使わない（社名などが入ることがあるため）。

    トークンは元の語より長いことが多いので、長すぎる名前は、拡張子を残して切りつめる。"""
    stem = _UNSAFE.sub("_", masked_name).strip(" .") or f"ファイル{n}"
    if stem.lower().endswith(suffix.lower()):
        stem = stem[: len(stem) - len(suffix)]
    prefix = f"masked_{n}_"
    room = _MAX_NAME_BYTES - len(prefix.encode()) - len(suffix.encode())
    while len(stem.encode()) > room:
        stem = stem[:-1]
    return f"{prefix}{stem.rstrip(' .') or f'ファイル{n}'}{suffix}"
