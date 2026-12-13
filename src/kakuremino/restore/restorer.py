"""復元。対応表による置換だけを行い、LLMは使わない。"""

import re
from collections.abc import Iterator
from decimal import Decimal

from kakuremino.detect.regex_rules import detect_regex
from kakuremino.mask.numbers import format_scaled, parse_number
from kakuremino.models import EntityType, MappingEntry
from kakuremino.normalize import nfkc, normalize
from kakuremino.restore.report import Kind, RestoreReport, Segment
from kakuremino.tokens import FUZZY_TOKEN, find_tokens, token_id

# 「1億5,000万円」の中の「5,000万円」のような、大きな数の一部を見分けるため
UNITS = "十百千万億兆"


def _exact(token: str) -> str:
    """トークンそのものに一致する正規表現。数値の一部には一致させない。"""
    # AIは桁区切りのカンマをよく省くので、無くても一致させる
    body = re.escape(token).replace(",", ",?")
    left = rf"(?<![0-9{UNITS}])(?<![0-9][,.])" if token[0].isdigit() else ""
    right = rf"(?![0-9{UNITS}])(?![,.][0-9])" if token[-1].isdigit() else ""
    return left + body + right


def _matches(
    text: str, mappings: list[MappingEntry]
) -> Iterator[tuple[re.Match[str], MappingEntry | None]]:
    """トークンの出現を前から順に返す。対応表にないものは None。"""
    by_token: dict[str, MappingEntry] = {}
    by_id: dict[tuple[str, int], MappingEntry] = {}
    for m in mappings:
        by_token.setdefault(m.token.replace(",", ""), m)
        ids = list(find_tokens(m.token))
        if len(ids) == 1 and FUZZY_TOKEN.fullmatch(m.token):
            by_id.setdefault(ids[0], m)

    # 復元した語をもう一度置換しないよう、1回の走査ですべて置き換える
    exact = sorted((m.token for m in mappings), key=len, reverse=True)
    pattern = "|".join([*(f"(?:{_exact(t)})" for t in exact), FUZZY_TOKEN.pattern])
    for match in re.finditer(pattern, text):
        entry = by_token.get(match[0].replace(",", ""))
        if entry is None and match["type"] is not None:
            key = token_id(match)
            if key is None:
                continue
            entry = by_id.get(key)
        yield match, entry


def restore_edits(text: str, mappings: list[MappingEntry]) -> list[tuple[int, int, str]]:
    """元に戻せるトークンの位置と、元の語。ファイルの中の文字を書きもどすときに使う。"""
    return [
        (match.start(), match.end(), entry.original)
        for match, entry in _matches(text, mappings)
        if entry is not None and entry.restorable
    ]


def restore_text(
    text: str, mappings: list[MappingEntry], scale_factor: Decimal | None = None
) -> RestoreReport:
    report = RestoreReport()
    used: set[str] = set()
    pos = 0

    def plain(end: int) -> None:
        if end > pos:
            report.segments.append(Segment(text[pos:end], Kind.PLAIN))

    for match, entry in _matches(text, mappings):
        plain(match.start())
        pos = match.end()
        if entry is None:
            report.unknown.append(match[0])
            report.segments.append(Segment(match[0], Kind.UNKNOWN))
            continue
        used.add(entry.token)
        if not entry.restorable:
            report.irreversible.append(match[0])
            report.segments.append(Segment(match[0], Kind.UNKNOWN))
            continue
        report.restored += 1
        if match[0] != entry.token:
            report.fuzzy.append(match[0])
        report.segments.append(Segment(entry.original, Kind.RESTORED))
    plain(len(text))

    report.unknown = list(dict.fromkeys(report.unknown))
    report.irreversible = list(dict.fromkeys(report.irreversible))
    report.unused = list(dict.fromkeys(m.token for m in mappings if m.token not in used))
    if scale_factor is not None:
        rest = "\n".join(s.text for s in report.segments if s.kind is Kind.PLAIN)
        report.estimates = list(_estimates(rest, scale_factor))
    return report


def _estimates(text: str, factor: Decimal) -> Iterator[tuple[str, str]]:
    amounts = detect_regex(normalize(text), {EntityType.AMOUNT})
    for amount in dict.fromkeys(nfkc(s.text) for s in amounts):
        if p := parse_number(amount):
            yield amount, format_scaled(p, p.value / factor)
