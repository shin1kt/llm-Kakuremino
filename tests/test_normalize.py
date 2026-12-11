import pytest

from kakuremino.normalize import find_word, nfkc, normalize


def found(text: str, word: str) -> list[str]:
    return [text[s:e] for s, e in find_word(normalize(text), word)]


@pytest.mark.parametrize("text", ["", "ABC", "ＡＢＣ㈱ｶﾞｷﾞ", "が゙é", "①２\r\n③"])
def test_positions_cover_text(text: str) -> None:
    n = normalize(text)
    assert len(n.text) == len(n.starts) == len(n.ends)
    assert all(0 <= s < e <= len(text) for s, e in zip(n.starts, n.ends, strict=True))


def test_halfwidth_kana_is_composed() -> None:
    assert normalize("ｶﾞｽ").text == nfkc("ガス")


@pytest.mark.parametrize(
    ("text", "word", "expected"),
    [
        ("ＡＢＣ商事とABC商事", "ABC商事", ["ＡＢＣ商事", "ABC商事"]),
        ("㈱ｶﾞｽ屋", "(株)ガス屋", ["㈱ｶﾞｽ屋"]),
        ("山田　太郎と山田\n太郎", "山田太郎", ["山田　太郎", "山田\n太郎"]),
        ("Annual Ann", "Ann", ["Ann"]),
        ("1,250円と250円", "250円", ["250円"]),
        ("2500と250", "250", ["250"]),
        ("あ", "、 ", []),
        ("あ", "", []),
    ],
)
def test_find_word(text: str, word: str, expected: list[str]) -> None:
    assert found(text, word) == expected
