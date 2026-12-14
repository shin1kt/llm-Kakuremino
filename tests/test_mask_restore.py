from decimal import Decimal

import pytest

from kakuremino.config import MaskConfig
from kakuremino.mask import masker
from kakuremino.mask.masker import instruction, mask_text, maskable
from kakuremino.mask.numbers import magnitude, parse_number, scale
from kakuremino.models import EntityType as T
from kakuremino.models import MappingEntry, Source, Span
from kakuremino.normalize import find_word, normalize
from kakuremino.restore.restorer import restore_text
from kakuremino.review import review
from kakuremino.verify.leak_check import find_leaks
from tests.data_gen import make_document

CFG = MaskConfig()


def spans_of(text: str, *words: tuple[str, T]) -> list[Span]:
    norm = normalize(text)
    return [
        Span(start=s, end=e, text=text[s:e], type=t, source=Source.LLM)
        for w, t in words
        for s, e in find_word(norm, w)
    ]


def entry(
    token: str, original: str, type_: T = T.PERSON, *, restorable: bool = True
) -> MappingEntry:
    return MappingEntry(token=token, original=original, type=type_, restorable=restorable)


# --- マスク


def test_numbering_and_same_word_same_token() -> None:
    text = "佐藤と田中と佐藤、サクラ社"
    r = mask_text(
        text, spans_of(text, ("田中", T.PERSON), ("佐藤", T.PERSON), ("サクラ社", T.ORG)), CFG
    )
    assert r.text == "[PERSON_001]と[PERSON_002]と[PERSON_001]、[ORG_001]"


def test_variants_share_token() -> None:
    text = "ABC社とＡＢＣ社"
    r = mask_text(text, spans_of(text, ("ABC社", T.ORG)), CFG)
    assert r.text == "[ORG_001]と[ORG_001]"
    assert r.mappings[0].variants == ["ＡＢＣ社"]


def test_disabled_span_is_kept() -> None:
    text = "佐藤"
    spans = [s.model_copy(update={"enabled": False}) for s in spans_of(text, ("佐藤", T.PERSON))]
    assert mask_text(text, spans, CFG).text == text


@pytest.mark.parametrize("literal", ["[PERSON_001]", "【PERSON-1】"])
def test_token_like_text_in_source_is_not_confused(literal: str) -> None:
    text = f"{literal}と佐藤"
    r = mask_text(text, spans_of(text, ("佐藤", T.PERSON)), CFG)
    assert r.text == f"{literal}と[PERSON_002]"
    assert restore_text(r.text, r.mappings).text == text


def test_instruction_follows_token_format() -> None:
    assert "`[PERSON_001]`" in instruction(CFG)
    assert "`<PERSON1>`" in instruction(MaskConfig(token_format="<{type}{num}>"))


@pytest.mark.parametrize(
    "bad", ["x", "{type}", "{num}", "{x}", "{", "{type} {num}", "{type.x}{num}"]
)
def test_bad_token_format(bad: str) -> None:
    with pytest.raises(ValueError):
        MaskConfig(token_format=bad)


# --- 往復


@pytest.mark.parametrize("seed", range(20))
@pytest.mark.parametrize("fmt", ["[{type}_{num:03d}]", "<{type}{num}>", "{type}{num}"])
def test_roundtrip(seed: int, fmt: str) -> None:
    text, words = make_document(seed)
    r = mask_text(text, spans_of(text, *words), MaskConfig(token_format=fmt))
    assert all(w not in r.text for w, _ in words)
    assert find_leaks(r.text, r.mappings) == []
    report = restore_text(r.text, r.mappings)
    assert report.text == text
    assert report.unknown == report.unused == report.fuzzy == []


# --- 復元


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("[PERSON_001]様", "山田太郎様"),
        ("［PERSON_001］", "山田太郎"),
        ("【PERSON_001】", "山田太郎"),
        ("[PERSON-001]", "山田太郎"),
        ("[PERSON 001]", "山田太郎"),
        ("[PERSON_1]", "山田太郎"),
        ("[ PERSON_001 ]", "山田太郎"),
        ("**[PERSON_001]**", "**山田太郎**"),
        ("`[PERSON_001]`", "`山田太郎`"),
        ("[person_001]", "山田太郎"),
        ("［ＰＥＲＳＯＮ＿００１］", "山田太郎"),
        (r"\[PERSON\_001\]", "山田太郎"),
        ("[PERSON–001]", "山田太郎"),
    ],
)
def test_fuzzy_restore(reply: str, expected: str) -> None:
    assert restore_text(reply, [entry("[PERSON_001]", "山田太郎")]).text == expected


def test_restore_report() -> None:
    mappings = [entry("[PERSON_001]", "山田"), entry("[ORG_001]", "サクラ", T.ORG)]
    r = restore_text("[PERSON_001]と【PERSON_001】と[PERSON_099]と[NOTE_1]", mappings)
    assert r.text == "山田と山田と[PERSON_099]と[NOTE_1]"
    assert (r.restored, r.fuzzy, r.unknown, r.unused) == (
        2,
        ["【PERSON_001】"],
        ["[PERSON_099]"],
        ["[ORG_001]"],
    )


def test_restored_word_is_not_replaced_again() -> None:
    mappings = [entry("[PERSON_001]", "[PERSON_002]"), entry("[PERSON_002]", "山田")]
    assert restore_text("[PERSON_001]", mappings).text == "[PERSON_002]"


def test_custom_format_number_is_not_cut() -> None:
    assert restore_text("PERSON10", [entry("PERSON1", "山田")]).text == "PERSON10"


def test_restore_without_mappings() -> None:
    assert restore_text("本文", []).text == "本文"


# --- 数値


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1,250万円", 12_500_000),
        ("1億2千万円", 120_000_000),
        ("¥1,000", 1000),
        ("12.5億円", 1_250_000_000),
        ("3千円", 3000),
        ("2百5十万円", 2_500_000),
        ("１００万ドル", 1_000_000),
    ],
)
def test_parse_number(text: str, value: int) -> None:
    p = parse_number(text)
    assert p is not None
    assert p.value == value


# OCR が区切りを読みまちがえた金額（#14）は、値を読みとれないのでトークンにする
@pytest.mark.parametrize(
    "text",
    ["五百万円", "007", "円", "1円2円", "9.999.000円", "2,.990円", "9,999.000円", "12.500円"],
)
def test_parse_number_rejects(text: str) -> None:
    assert parse_number(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,250万円", "3,750万円"),
        ("4億円", "12億円"),
        ("12.5億円", "37億5,000万円"),
        ("¥1,000", "¥3,000"),
        ("$1.50", "$4.50"),
        ("500円", "1500円"),
        ("0円", None),
    ],
)
def test_scale(text: str, expected: str | None) -> None:
    assert scale(text, Decimal(3)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,250万円", "約1千万円台"),
        ("¥1,980", "約¥1,000台"),
        ("25億円", "約20億円台"),
        ("350万円", "約300万円台"),
        ("5円", "約5円台"),
    ],
)
def test_magnitude(text: str, expected: str) -> None:
    assert magnitude(text) == expected


def test_scale_roundtrip_and_estimates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(masker, "pick_factor", lambda: Decimal(3))
    text = "合計1,250万円、値引き50万円"
    cfg = MaskConfig(numbers_mode="scale")
    spans = spans_of(text, ("1,250万円", T.AMOUNT), ("50万円", T.AMOUNT))
    r = mask_text(text, spans, cfg)
    assert r.text == "合計3,750万円、値引き150万円"
    assert find_leaks(r.text, r.mappings) == []
    assert restore_text(r.text, r.mappings, r.scale_factor).text == text
    # カンマが省かれても戻り、AIが計算した値には参考値が付く
    report = restore_text("3750万円−150万円＝3,600万円", r.mappings, r.scale_factor)
    assert report.text == "1,250万円−50万円＝3,600万円"
    assert report.estimates == [("3,600万円", "1,200万円")]


def test_scale_falls_back_to_token_on_collision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(masker, "pick_factor", lambda: Decimal(2))
    text = "100円と200円"
    spans = spans_of(text, ("100円", T.AMOUNT))
    r = mask_text(text, spans, MaskConfig(numbers_mode="scale"))
    assert r.text == "[AMOUNT_001]と200円"
    assert r.scale_factor is None


def test_magnitude_is_not_restored() -> None:
    text = "1,250万円と1,300万円"
    spans = spans_of(text, ("1,250万円", T.AMOUNT), ("1,300万円", T.AMOUNT))
    r = mask_text(text, spans, MaskConfig(numbers_mode="magnitude"))
    assert r.text == "約1千万円台と約1千万円台"
    report = restore_text(r.text, r.mappings)
    assert report.text == r.text
    assert report.irreversible == ["約1千万円台"]


def test_keep_leaves_numbers_only() -> None:
    text = "佐藤 100円"
    spans = spans_of(text, ("佐藤", T.PERSON), ("100円", T.AMOUNT))
    assert mask_text(text, spans, MaskConfig(numbers_mode="keep")).text == "[PERSON_001] 100円"


# --- 漏洩チェック


@pytest.mark.parametrize(
    ("masked", "leaked"),
    [
        ("[PERSON_001]です", False),
        ("[PERSON_001]と山田太郎", True),
        ("山田 太郎", True),
        ("山田\n太郎", True),
        ("山田", False),
    ],
)
def test_leak_check(masked: str, leaked: bool) -> None:
    assert bool(find_leaks(masked, [entry("[PERSON_001]", "山田太郎")])) is leaked


def test_leak_check_normalizes() -> None:
    assert find_leaks("ＡＢＣ社", [entry("[ORG_001]", "ABC社", T.ORG)])


def test_leak_check_ignores_tokens() -> None:
    assert find_leaks("[PERSON_005]", [entry("[PERSON_005]", "005", T.NUMBER)]) == []
    assert find_leaks("山[PERSON_001]田", [entry("[PERSON_001]", "山田")]) == []


# --- レビュー指摘の再発防止


@pytest.mark.parametrize("mode", ["keep", "scale", "magnitude"])
def test_word_overlapping_amount_is_never_left(mode: str) -> None:
    text = "案件はさくら2025万円です"
    cfg = MaskConfig.model_validate({"numbers_mode": mode})
    amount = spans_of(text, ("2025万円", T.AMOUNT))[0].model_copy(update={"source": Source.REGEX})
    spans = [*spans_of(text, ("さくら2025", T.PROJECT)), amount]
    # 画面と同じく、レビューを通してからマスクする
    reviewed = review(text, maskable(spans, cfg), set())
    assert "さくら" not in mask_text(text, reviewed.spans, cfg).text


def test_manual_amount_is_masked_even_in_keep_mode() -> None:
    cfg = MaskConfig(numbers_mode="keep")
    span = Span(start=0, end=4, text="100円", type=T.AMOUNT, source=Source.MANUAL)
    assert mask_text("100円", [span], cfg).text == "[AMOUNT_001]"


@pytest.mark.parametrize("reply", ["1億5,000万円", "1億5000万円", "15,000万円"])
def test_scaled_value_inside_larger_number_is_not_restored(reply: str) -> None:
    report = restore_text(reply, [entry("5,000万円", "2,500万円", T.AMOUNT)], Decimal(2))
    assert report.text == reply
    assert len(report.estimates) == 1
