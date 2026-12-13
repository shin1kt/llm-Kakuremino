"""Word・Excel・PowerPoint の読み取りと、マスク・復元の書きもどし（実装計画 §8.5〜8.7）。

検出は抽出した文字に対して行い、ファイルへの書きもどしは「元の語 → トークン」の置き換えで
行う（§8.1）。同じ語は、検出された場所にかぎらずファイルのどこにあっても置き換える。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from kakuremino import log
from kakuremino.files import write_private
from kakuremino.formats.base import ExtractedDoc, FormatError
from kakuremino.formats.office import docx, pptx, xlsx
from kakuremino.formats.office.common import Content, clear_people, drop_chart_data
from kakuremino.formats.office.package import BROKEN, Package
from kakuremino.formats.office.pieces import Masker, apply_all
from kakuremino.formats.office.scan import find_raw_leaks
from kakuremino.models import MappingEntry
from kakuremino.restore.report import RestoreReport
from kakuremino.restore.restorer import restore_edits, restore_text
from kakuremino.verify.leak_check import find_leaks

SUFFIXES = frozenset({".docx", ".xlsx", ".pptx"})


@dataclass(frozen=True)
class MaskedFile:
    data: bytes
    # 書きもどしたときの注意（数値のセルを文字列にしたなど）。原文は含めない
    notices: list[str]


class LeakError(FormatError):
    """マスクしたファイルに、元の語が残っている。"""

    def __init__(self, tokens: list[str], parts: list[str] | None = None) -> None:
        self.tokens = tokens
        self.parts = parts or []
        more = " など" if len(self.parts) > 3 else ""
        where = (
            f"置き換えられない場所（{'、'.join(self.parts[:3])}{more}）に残っています。"
            if self.parts
            else "語が段落やセルをまたいでいるおそれがあります。"
        )
        super().__init__(
            f"マスクしたファイルに、{len(tokens)}種類の元の語が残っています"
            f"（{'、'.join(tokens)}）。{where}ファイルは作りませんでした。"
        )


@dataclass
class _Opened:
    suffix: str
    pkg: Package
    content: Content
    book: xlsx.Book | None = None


@contextmanager
def _broken_as_format_error() -> Iterator[None]:
    """形の崩れたファイルで、想定していない例外が起きたら「読めません」にする。"""
    try:
        yield
    except FormatError:
        raise
    except Exception as e:
        raise FormatError(BROKEN) from e


def _open(name: str, data: bytes, refs: bool = True) -> _Opened:
    suffix = Path(name).suffix.lower()
    if suffix not in SUFFIXES:
        raise FormatError(f"読めるのは {', '.join(sorted(SUFFIXES))} だけです")
    with _broken_as_format_error():
        pkg = Package(data)
        _refuse_strict(pkg)
        if suffix == ".docx":
            return _Opened(suffix, pkg, docx.read(pkg))
        if suffix == ".pptx":
            return _Opened(suffix, pkg, pptx.read(pkg))
        content, book = xlsx.read(pkg, refs)
        return _Opened(suffix, pkg, content, book)


STRICT = (
    "Strict Open XML 形式のファイルには対応していません。"
    "通常の形式（Word文書・Excelブック・PowerPointプレゼンテーション）で保存しなおしてください"
)


def _refuse_strict(pkg: Package) -> None:
    """Strict 形式は名前空間がちがい、本文を読めないまま元の語が残るので読まない。"""
    for _typ, target, external in pkg.rels("").values():
        readable = not external and pkg.has(target) and target.endswith(".xml")
        if readable and "purl.oclc.org/ooxml" in pkg.xml(target).tag:
            raise FormatError(STRICT)


def _document(opened: _Opened) -> ExtractedDoc:
    c = opened.content
    body = "\n\n".join(part for part in c.body if part.strip()) + "\n"
    return ExtractedDoc(body=body, extras=c.extras, notices=c.notices)


def extract_bytes(name: str, data: bytes) -> ExtractedDoc:
    opened = _open(name, data)
    log.event(
        "office_extract", pieces=len(opened.content.pieces), extras=len(opened.content.extras)
    )
    return _document(opened)


def _after_edit(opened: _Opened, masking: bool) -> list[str]:
    if opened.book is not None:
        return xlsx.after_edit(opened.pkg, opened.content, opened.book, masking)
    return []


def mask_bytes(name: str, data: bytes, mappings: list[MappingEntry]) -> MaskedFile:
    """元の語をトークンに置き換えたファイルを作る。元の語が残ったら LeakError。"""
    opened = _open(name, data)
    if opened.content.cannot_mask:
        raise FormatError(opened.content.cannot_mask)
    with _broken_as_format_error():
        changed = apply_all(opened.content.pieces, Masker(mappings).edits)
        notices = _after_edit(opened, masking=True)
        notices += drop_chart_data(opened.pkg)
        clear_people(opened.pkg)
        if opened.suffix == ".docx":
            docx.after_mask(opened.pkg, opened.content)
        elif opened.suffix == ".pptx":
            pptx.after_mask(opened.pkg)
        out = opened.pkg.save()

    # 書き出したファイルを読みなおして、元の語が残っていないか確かめる（§9.3）。
    # Excel のセル番地（A12 など）の数字はマスクした数値に当たるので、番地なしで読む
    # 段落をまたぐ語も、もれとみなす。本当に分かれた語（「山田」｜「太郎」）と、偶然の並び
    # （「富士山」｜「田中」）を見分けられないので、もれを防ぐほうを選ぶ
    check = _document(_open(name, out, refs=False)).text
    if leaks := find_leaks(check, mappings):
        raise LeakError([m.token for m in leaks])
    # 読み取っていない場所も含めて、ファイルの中のすべての文字を調べる
    if raw := find_raw_leaks(Package(out), mappings):
        tokens = list(dict.fromkeys(t for found in raw.values() for t in found))
        raise LeakError(tokens, list(raw))
    log.event("office_mask", changed=len(changed))
    return MaskedFile(out, notices)


def restore_bytes(
    name: str, data: bytes, mappings: list[MappingEntry], scale_factor: Decimal | None = None
) -> tuple[bytes, RestoreReport]:
    """トークンを元の語にもどしたファイルと、復元のレポート（ファイルの文字全体のもの）。"""
    opened = _open(name, data)
    report = restore_text(_document(opened).text, mappings, scale_factor)
    with _broken_as_format_error():
        changed = apply_all(opened.content.pieces, lambda text: restore_edits(text, mappings))
        _after_edit(opened, masking=False)
        out = opened.pkg.save()
    log.event("office_restore", changed=len(changed))
    return out, report


class OfficeHandler:
    """ファイルの場所で扱う窓口（実装計画 §8.1 の DocumentHandler）。"""

    def extract_text(self, path: Path) -> ExtractedDoc:
        return extract_bytes(path.name, path.read_bytes())

    def apply_mask(self, path: Path, mappings: list[MappingEntry], out: Path) -> list[str]:
        masked = mask_bytes(path.name, path.read_bytes(), mappings)
        write_private(out, masked.data)
        return masked.notices

    def apply_restore(
        self,
        path: Path,
        mappings: list[MappingEntry],
        out: Path,
        scale_factor: Decimal | None = None,
    ) -> RestoreReport:
        data, report = restore_bytes(path.name, path.read_bytes(), mappings, scale_factor)
        write_private(out, data)
        return report
