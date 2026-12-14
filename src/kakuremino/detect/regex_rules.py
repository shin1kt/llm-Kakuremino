"""正規表現による検出。NFKC正規化済みのテキストに対して適用する。"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from kakuremino.models import EntityType, Source, Span
from kakuremino.normalize import NormalizedText

_HY = "[-‐‑‒–—−ー]"
_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
# 1億2千万、12.5億、1,250万 など
JNUM = rf"{_NUM}(?:[十百千万億兆]+(?:{_NUM})?)*"
# 金額の数字。3けたごとの区切りが「.」や「,.」になっていてもよい。OCR は「9,999,000円」を
# 「9.999.000円」、「2,990円」を「2,.990円」と読みまちがえることがある（文字の層のある
# スキャンのPDFや、ほかのツールで OCR した文書でも起きる）。金額の一部だけを検出すると、
# 残りの数字が見えたまま残るので、全体を1つの金額にする。区切りのまわりの空白は許さない
# （「1. 300万円」の番号や「10, 100円」の並べた数字、表の行の数量までつながるため）。
# 先頭のまとまりが4けた以上のもの（「12345,.990円」）や、小数点の前の「,」（「1,234,.56円」）
# も、読みまちがいとして全体を1つにする。
# 「1.111」は区切りとも小数とも読めるので、数字ごとに読みかたを1つに決める（(?>…)）。
# 決めないと、数字がたくさん並んだ文字で、ためす組み合わせが倍々に増えて止まってしまう。
# 区切りとして読むのは、3けたのまとまりのあとに数字が続かないときだけ（「151.2345円」は小数）
_AMOUNT_NUM = r"(?>(?:\d+(?:[,.]{1,2}\d{3})+(?!\d)|\d+)(?:,?\.\d+)?)"
_AMOUNT_JNUM = rf"{_AMOUNT_NUM}(?:[十百千万億兆]+(?:{_AMOUNT_NUM})?)*"
_LEFT = r"(?<!\d)(?<!\d[,.])"
_KANJI_NUM = "[一二三四五六七八九〇零壱弐参十百千万億兆]"
CURRENCY = "(?:円|米?ドル|ユーロ|ポンド|人民元|ウォン|USD|JPY|EUR)"
_PREF = r"(?:東京都|北海道|京都府|大阪府|[一-龥]{2,3}県)"
_MONTH_DAY = r"\d{1,2}月(?:\d{1,2}日)?"


def _digits(s: str) -> str:
    return "".join(c for c in s if c.isdigit())


def is_my_number(s: str) -> bool:
    d = [int(c) for c in _digits(s)]
    if len(d) != 12:
        return False
    total = sum(
        digit * (n + 1 if n <= 6 else n - 5) for n, digit in enumerate(reversed(d[:11]), start=1)
    )
    rest = total % 11
    return d[11] == (0 if rest <= 1 else 11 - rest)


def is_card_number(s: str) -> bool:
    d = [int(c) for c in _digits(s)]
    if not 13 <= len(d) <= 19 or len(set(d)) == 1:
        return False
    total = sum(
        x if i % 2 == 0 else (x * 2 - 9 if x * 2 > 9 else x * 2) for i, x in enumerate(reversed(d))
    )
    return total % 10 == 0


def _is_phone(s: str) -> bool:
    return len(_digits(s)) in (10, 11)


@dataclass(frozen=True)
class Rule:
    type: EntityType
    pattern: re.Pattern[str]
    check: Callable[[str], bool] = lambda _: True


def _rule(type_: EntityType, pattern: str, check: Callable[[str], bool] | None = None) -> Rule:
    # \d を ASCII の数字だけにする（全角数字や全角空白は NFKC で変換済み）
    compiled = re.compile(pattern, re.ASCII)
    return Rule(type_, compiled, check) if check else Rule(type_, compiled)


_T = EntityType
# パターンに名前付きグループ v があれば、その部分だけを対象にする
RULES: list[Rule] = [
    _rule(
        _T.EMAIL,
        r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+",
    ),
    _rule(_T.URL, r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]*[A-Za-z0-9/=&#%_~\-]"),
    # 電話番号
    _rule(_T.PHONE, rf"(?<![\d\-])0\d{{1,4}}{_HY}\d{{1,4}}{_HY}\d{{3,4}}(?![\d\-])", _is_phone),
    _rule(_T.PHONE, rf"\(0\d{{1,4}}\) ?\d{{1,4}}(?:{_HY}| )\d{{3,4}}(?!\d)", _is_phone),
    _rule(_T.PHONE, r"(?<!\d)0\d{1,4} ?\(\d{1,4}\) ?\d{3,4}(?!\d)", _is_phone),
    _rule(_T.PHONE, r"(?<![\d\-])0\d{1,4} \d{1,4} \d{4}(?![\d\-])", _is_phone),
    _rule(_T.PHONE, r"(?<![\d\-.,])0(?:[5789]0\d{8}|[1-9]\d{8})(?![\d\-])"),
    _rule(
        _T.PHONE,
        rf"\+81(?:{_HY}| )?(?:\(0\)|0)?\d{{1,4}}(?:{_HY}| )?\d{{1,4}}(?:{_HY}| )?\d{{3,4}}(?!\d)",
        lambda s: 11 <= len(_digits(s)) <= 13,
    ),
    # 郵便番号
    _rule(_T.POSTAL, rf"〒\s*(?P<v>\d{{3}}{_HY}?\d{{4}})(?!\d)"),
    _rule(_T.POSTAL, rf"郵便番号[^\d\n]{{0,5}}(?P<v>\d{{3}}{_HY}?\d{{4}})(?!\d)"),
    _rule(_T.POSTAL, rf"(?<![\d\-])(?P<v>\d{{3}}{_HY}\d{{4}})(?=\s*{_PREF})"),
    # 番号
    # 隣に別の数字（有効期限など）があっても見逃さないよう、先読みで全部の位置を試す
    _rule(
        _T.ID,
        r"(?<![\d\-])(?=(?P<v>\d{4}[ \-]?\d{4}[ \-]?\d{4})(?![\d\-]))",
        is_my_number,
    ),
    _rule(
        _T.ID,
        r"(?<![\d\-])(?=(?P<v>\d{4}[ \-]?"
        r"(?:\d{4}[ \-]?\d{4}[ \-]?\d{4}|\d{6}[ \-]?\d{4,5}))(?!\d))",
        is_card_number,
    ),
    _rule(_T.ID, r"(?<![\d\-])\d(?:[ \-]?\d){12,18}(?![\d\-])", is_card_number),
    _rule(_T.ID, r"(?:口座|普通|当座)[^\d\n]{0,10}(?P<v>\d{7})(?!\d)"),
    _rule(
        _T.ID,
        r"(?:契約|社員|従業員|顧客|会員|注文|受注|発注|請求書?|見積書?|証券|保険証|免許証?|管理)"
        r"(?:番号|No\.?|ID)[ ::は]{0,3}(?P<v>[A-Za-z0-9][A-Za-z0-9\-]{3,})",
    ),
    # 金額
    _rule(_T.AMOUNT, rf"[¥$€£] ?{_AMOUNT_JNUM}(?: ?{CURRENCY})?"),
    _rule(_T.AMOUNT, rf"{_LEFT}{_AMOUNT_JNUM} ?{CURRENCY}"),
    _rule(_T.AMOUNT, rf"(?={_KANJI_NUM}{{0,20}}[一二三四五六七八九壱弐参]){_KANJI_NUM}{{2,20}}円"),
    # 日付
    _rule(_T.DATE, rf"(?<!\d)\d{{4}}年(?:{_MONTH_DAY})?"),
    _rule(_T.DATE, rf"(?:令和|平成|昭和|大正|明治)(?:\d{{1,2}}|元)年(?:{_MONTH_DAY})?"),
    _rule(_T.DATE, r"(?<![\d\-])\d{4}([/.\-])\d{1,2}\1\d{1,2}(?![\d\-])"),
    _rule(_T.DATE, r"(?<![A-Za-z])[MTSHR]\d{1,2}([/.\-])\d{1,2}\1\d{1,2}(?!\d)"),
    _rule(_T.DATE, r"(?<!\d)\d{1,2}月\d{1,2}日"),
    # すべての数字
    _rule(_T.NUMBER, JNUM),
]


def detect_regex(norm: NormalizedText, types: set[EntityType]) -> list[Span]:
    spans = []
    for rule in RULES:
        if rule.type not in types:
            continue
        for m in rule.pattern.finditer(norm.text):
            start, end = m.span("v") if "v" in rule.pattern.groupindex else m.span()
            if not rule.check(norm.text[start:end]):
                continue
            s, e = norm.to_original(start, end)
            spans.append(
                Span(
                    start=s,
                    end=e,
                    text=norm.original[s:e],
                    type=rule.type,
                    source=Source.REGEX,
                )
            )
    return spans
