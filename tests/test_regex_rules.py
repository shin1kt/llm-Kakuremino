import pytest

from kakuremino.detect.merge import merge
from kakuremino.detect.regex_rules import detect_regex, is_card_number, is_my_number
from kakuremino.models import EntityType as T
from kakuremino.normalize import normalize


def found(text: str, type_: T) -> list[str]:
    return [s.text for s in merge(detect_regex(normalize(text), {type_}), text)]


# 種別: (そのまま見つかるもの, 見つけてはいけないもの)
CASES: dict[T, tuple[list[str], list[str]]] = {
    T.EMAIL: (
        [
            "a@example.com",
            "taro.yamada@example.co.jp",
            "a+b@example.com",
            "x_y@example.jp",
            "a-b@ex-ample.com",
            "1@example.com",
            "A.B@EXAMPLE.COM",
            "ａ＠ｅｘａｍｐｌｅ．ｃｏｍ",
            "a%b@example.org",
            "info@sub.example.co.jp",
        ],
        [
            "example.com",
            "@example",
            "a@",
            "a@b",
            "あ@example.com",
            "a @example.com",
            "メール",
            "@user さん",
            "a@.com",
            "100@200",
        ],
    ),
    T.URL: (
        [
            "http://example.com",
            "https://example.com/",
            "https://example.com/a/b",
            "https://example.com/?q=1&r=2",
            "https://example.com/#a",
            "http://localhost:8501",
            "https://example.com/a-b_c",
            "https://example.com/%E3%81%82",
            "http://192.0.2.1/x",
            "https://user@example.com/x",
        ],
        [
            "example.com",
            "http:/example",
            "http://",
            "ftp://example.com",
            "https",
            "://a",
            "http//a",
            "URL",
            "www.example.com",
            "ｈttps 接続",
        ],
    ),
    T.PHONE: (
        [
            "03-1234-5678",
            "090-1234-5678",
            "０３－１２３４－５６７８",
            "(03)1234-5678",
            "03(1234)5678",
            "09012345678",
            "0312345678",
            "+81-90-1234-5678",
            "+81 3 1234 5678",
            "03 1234 5678",
            "0120-123-456",
            "03‐1234‐5678",
            "0422-12-3456",
        ],
        [
            "2024-01-01",
            "123-4567",
            "1234-5678",
            "1-2-3",
            "12345678901",
            "0.12345678901",
            "03-12-34",
            "0012-3456-7890-1234",
            "01/02/2024",
            "2024-0312-5678",
        ],
    ),
    T.POSTAL: (
        [],
        [
            "123-4567",
            "03-1234-5678",
            "1234-567",
            "12-34567",
            "123-45678",
            "0123-4567",
            "123-4567円",
            "品番123-4567",
            "2024-0101",
            "〒12-345",
        ],
    ),
    T.ID: (
        [
            "123456789018",
            "1234-5678-9018",
            "1234 5678 9018",
            "4111111111111111",
            "4111-1111-1111-1111",
            "4111 1111 1111 1111",
            "378282246310005",
            "5555555555554444",
            "６０１１１１１１１１１１１１１７",
            "30569309025904",
        ],
        [
            "123456789012",
            "4111111111111112",
            "0000000000000000",
            "1234567",
            "03-1234-5678",
            "2024年1月1日",
            "1,234,567円",
            "口座",
            "契約番号は未定",
            "12345678901",
        ],
    ),
    T.AMOUNT: (
        [
            "1,234,567円",
            "1億2千万円",
            "¥1,000",
            "100万ドル",
            "12.5億円",
            "￥５００",
            "$12.50",
            "3千円",
            "五百万円",
            "1,250万円",
            "100 USD",
            "€20",
            "千五百円",
            # OCR が区切りを読みまちがえた金額（#14）
            "9.999.000円",
            "9,999.000円",
            "9.999,000円",
            "2,.990円",
            "8,.970,000円",
            "¥9.999.000",
        ],
        [
            "100",
            "円",
            "千円",
            "万円",
            "単位:百万円",
            "100人",
            "10%",
            "第3回",
            "円周率",
            "2024年",
            "一円",
            "USD",
        ],
    ),
    T.DATE: (
        [
            "2024年1月1日",
            "令和6年",
            "2024/01/01",
            "S50.3.3",
            "2024-1-1",
            "平成元年5月1日",
            "１月２日",
            "2024年",
            "2024年3月",
            "R6/1/1",
        ],
        [
            "1月",
            "2024",
            "1/2",
            "03-1234-5678",
            "AS50.3.3",
            "12024/01/01",
            "2024/01-01",
            "年",
            "令和",
            "1.2.3",
        ],
    ),
    T.NUMBER: (
        [
            "1",
            "100",
            "1,234",
            "3.14",
            "1億2千万",
            "１２３",
            "007",
            "12.5億",
            "5千",
            "1,234,567.89",
        ],
        ["", "一", "百", "A", "あ", ",", ".", "千", "十", "-"],
    ),
}


@pytest.mark.parametrize(("t", "text"), [(t, x) for t, (ok, _) in CASES.items() for x in ok])
@pytest.mark.parametrize("template", ["{}", "これは{}です。", "（{}）", "「{}」\n"])
def test_positive(t: T, text: str, template: str) -> None:
    assert found(template.format(text), t) == [text]


@pytest.mark.parametrize(("t", "text"), [(t, x) for t, (_, ng) in CASES.items() for x in ng])
def test_negative(t: T, text: str) -> None:
    assert found(text, t) == []


@pytest.mark.parametrize(
    ("t", "text", "expected"),
    [
        (T.POSTAL, "〒123-4567", "123-4567"),
        (T.POSTAL, "〒1234567", "1234567"),
        (T.POSTAL, "〒 123-4567", "123-4567"),
        (T.POSTAL, "〒１２３－４５６７", "１２３－４５６７"),
        (T.POSTAL, "郵便番号：123-4567", "123-4567"),
        (T.POSTAL, "郵便番号 1234567", "1234567"),
        (T.POSTAL, "郵便番号は123-4567", "123-4567"),
        (T.POSTAL, "105-0011 東京都港区", "105-0011"),
        (T.POSTAL, "105-0011\n東京都港区", "105-0011"),
        (T.POSTAL, "060-0001北海道札幌市", "060-0001"),
        (T.POSTAL, "700-0001 岡山県", "700-0001"),
        (T.ID, "口座番号：1234567", "1234567"),
        (T.ID, "普通 1234567", "1234567"),
        (T.ID, "契約番号 KS-2025-0412", "KS-2025-0412"),
        (T.ID, "社員番号：A12345です", "A12345"),
        (T.URL, "（https://example.com/a）。", "https://example.com/a"),
        (T.URL, "see https://example.com/a.", "https://example.com/a"),
        (T.EMAIL, "連絡先はa@example.comです", "a@example.com"),
        # OCR の表の行。数量と単価は別のまま、金額の先頭の数字まで1つにする（#14）
        (T.AMOUNT, "LUNA 3.000 2,.990円", "2,.990円"),
        (T.AMOUNT, "配送料 1 120,000円", "120,000円"),
        (T.AMOUNT, "合計9.999.000円(税込)", "9.999.000円"),
        (T.AMOUNT, "12.500円", "12.500円"),
        (T.AMOUNT, "1,234.56円", "1,234.56円"),
        # 番号や、並べた数字は、金額につなげない
        (T.AMOUNT, "1. 300万円の予算", "300万円"),
        (T.AMOUNT, "2. 500円を払う", "500円"),
        (T.AMOUNT, "サイズは10, 100円", "100円"),
        (T.AMOUNT, "$100, 200", "$100"),
        # 先頭が4けた以上のものや、小数点の前に「,」があるものも、先頭から検出する
        (T.AMOUNT, "単価12345,.990円", "12345,.990円"),
        (T.AMOUNT, "単価1,234,.56円", "1,234,.56円"),
        # 小数点のあとが4けた以上の金額は、小数として最後の数字まで検出する
        (T.AMOUNT, "151.2345円", "151.2345円"),
        (T.AMOUNT, "レートは151.2345円です", "151.2345円"),
        (T.AMOUNT, "1.2345万円", "1.2345万円"),
        (T.AMOUNT, "1,234.5678円", "1,234.5678円"),
        (T.AMOUNT, "1.0000円", "1.0000円"),
        (T.AMOUNT, "1万2.3456円", "1万2.3456円"),
        (T.AMOUNT, "$1.5055", "$1.5055"),
        (T.AMOUNT, "$0.0001", "$0.0001"),
        (T.AMOUNT, "8,.970,000円", "8,.970,000円"),
    ],
)
def test_context(t: T, text: str, expected: str) -> None:
    assert found(text, t) == [expected]


def test_check_digits() -> None:
    assert is_my_number("123456789018")
    assert not is_my_number("123456789019")
    assert is_card_number("4111111111111111")


def test_only_selected_types() -> None:
    assert detect_regex(normalize("a@example.com 100円"), {T.PHONE}) == []


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("カード 4111 1111 1111 1111 12/28", "4111 1111 1111 1111"),
        ("2024 4111 1111 1111 1111", "4111 1111 1111 1111"),
        ("3782 822463 10005 12/28", "3782 822463 10005"),
        ("2024 1234 5678 9018", "1234 5678 9018"),
    ],
)
def test_number_next_to_other_digits(text: str, number: str) -> None:
    assert any(number in s for s in found(text, T.ID))


def test_many_dotted_numbers_do_not_hang() -> None:
    # 「1.111」は区切りとも小数とも読めるが、ためす組み合わせが倍々に増えないこと（#14）
    import time

    text = "1.111万" * 40 + "人"
    started = time.monotonic()
    assert found(text, T.AMOUNT) == []
    assert time.monotonic() - started < 1
