"""数値マスクのモード（係数を掛ける・桁だけ残す）。"""

import random
import re
from dataclasses import dataclass
from decimal import Decimal

from kakuremino.detect.regex_rules import CURRENCY, JNUM
from kakuremino.normalize import nfkc

_BIG = {"万": 10**4, "億": 10**8, "兆": 10**12}
_SMALL = {"十": 10, "百": 100, "千": 1000}
# 前後は通貨だけを許す。ほかの語が混ざったものを変換すると、その語が残ってしまう
_NUMBER = re.compile(rf"(?P<pre>[¥$€£]?\s*)(?P<num>{JNUM})(?P<suf>\s*{CURRENCY}?)", re.ASCII)


@dataclass(frozen=True)
class ParsedNumber:
    prefix: str  # ¥ など
    number: str  # 元の表記
    suffix: str  # 円 など
    value: Decimal


def parse_number(text: str) -> ParsedNumber | None:
    m = _NUMBER.fullmatch(nfkc(text))
    # 先頭が 0 の番号（007 など）は数量ではない
    if m is None or re.match(r"0[0-9]", m["num"]):
        return None
    # 小数点のあとが3けたのもの（9,999.000円・12.500円）は、OCR が3けたの区切りを「.」と
    # 読みまちがえたのかもしれず、値が分からない（#14）
    if re.search(r"\.[0-9]{3}(?![0-9])", m["num"]):
        return None
    total = section = Decimal(0)
    current: Decimal | None = None
    for tok in re.findall(r"[0-9,.]+|[十百千万億兆]", m["num"]):
        if tok in _SMALL:
            section += (1 if current is None else current) * _SMALL[tok]
            current = None
        elif tok in _BIG:
            section += current or 0
            total += (section or 1) * _BIG[tok]
            section, current = Decimal(0), None
        else:
            current = Decimal(tok.replace(",", ""))
    return ParsedNumber(m["pre"], m["num"], m["suf"], total + section + (current or 0))


def pick_factor() -> Decimal:
    """推測されにくいよう、きりのよくない係数を選ぶ。"""
    return Decimal(random.SystemRandom().randint(111, 989)) / 100


def format_scaled(p: ParsedNumber, value: Decimal) -> str:
    """value を、元の表記に近い形で書く。"""
    if any(unit in p.number for unit in _BIG):
        rest = int(value.to_integral_value())
        body = ""
        for unit, size in (("兆", _BIG["兆"]), ("億", _BIG["億"]), ("万", _BIG["万"]), ("", 1)):
            n, rest = divmod(rest, size)
            if n:
                body += f"{n:,}{unit}"
    else:
        exponent = p.value.as_tuple().exponent
        places = -exponent if isinstance(exponent, int) and exponent < 0 else 0
        comma = "," if "," in p.number else ""
        body = f"{value:{comma}.{places}f}"
    return f"{p.prefix}{body or '0'}{p.suffix}"


def scale(text: str, factor: Decimal) -> str | None:
    p = parse_number(text)
    if p is None or p.value == 0:
        return None
    return format_scaled(p, p.value * factor)


def magnitude(text: str) -> str | None:
    """「約1千万円台」のような、規模だけの表記にする。"""
    p = parse_number(text)
    if p is None or p.value < 1:
        return None
    digits = str(int(p.value))
    lead, power = digits[0], len(digits) - 1
    units = ["", "万", "億", "兆"]
    if power // 4 >= len(units):
        return None
    unit = units[power // 4]
    small = [lead, f"{lead}0", f"{lead}00", f"{lead}千" if unit else f"{lead},000"][power % 4]
    return f"約{p.prefix}{small}{unit}{p.suffix}台"
