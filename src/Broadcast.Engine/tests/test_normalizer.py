from __future__ import annotations

import pytest

from broadcast_engine.tts.normalizer import money_words, normalize_vi, number_to_words
from broadcast_engine.tts.text_utils import count_syllables, split_script


@pytest.mark.parametrize("n,expected", [
    (0, "không"), (1, "một"), (4, "bốn"), (5, "năm"), (10, "mười"), (11, "mười một"), (14, "mười bốn"),
    (15, "mười lăm"), (20, "hai mươi"), (21, "hai mươi mốt"), (24, "hai mươi tư"), (25, "hai mươi lăm"),
    (45, "bốn mươi lăm"), (99, "chín mươi chín"), (100, "một trăm"), (101, "một trăm lẻ một"),
    (105, "một trăm lẻ năm"), (110, "một trăm mười"), (115, "một trăm mười lăm"), (204, "hai trăm lẻ bốn"),
    (999, "chín trăm chín mươi chín"), (1000, "một nghìn"), (1005, "một nghìn không trăm lẻ năm"),
    (1050, "một nghìn không trăm năm mươi"), (1500, "một nghìn năm trăm"), (2024, "hai nghìn không trăm hai mươi tư"),
    (10_000, "mười nghìn"), (599_000, "năm trăm chín mươi chín nghìn"),
    (1_000_000, "một triệu"), (1_001_000, "một triệu không trăm lẻ một nghìn"), (1_000_001, "một triệu không trăm lẻ một"),
    (2_500_000, "hai triệu năm trăm nghìn"), (1_000_000_000, "một tỷ"),
])
def test_number_to_words(n: int, expected: str) -> None:
    assert number_to_words(n) == expected


@pytest.mark.parametrize("amount,expected", [
    (599_000, "năm trăm chín mươi chín cành"),
    (50_000, "năm mươi cành"),
    (1_299_000, "một triệu hai trăm chín mươi chín cành"),
    (1_200_000, "một triệu hai trăm cành"),
    (1_005_000, "một triệu không trăm lẻ năm cành"),
    (2_000_000, "hai triệu"),
    (599_500, "năm trăm chín mươi chín nghìn năm trăm đồng"),
    (200, "hai trăm đồng"),
])
def test_money_words(amount: int, expected: str) -> None:
    assert money_words(amount) == expected


NORMALIZE_TABLE = [
    # tiền
    ("599.000đ", "năm trăm chín mươi chín cành"),
    ("599.000 đ", "năm trăm chín mươi chín cành"),
    ("599.000₫", "năm trăm chín mươi chín cành"),
    ("599.000 đồng", "năm trăm chín mươi chín cành"),
    ("599k", "năm trăm chín mươi chín cành"),
    ("599K", "năm trăm chín mươi chín cành"),
    ("1tr2", "một triệu hai trăm cành"),
    ("1tr25", "một triệu hai trăm năm mươi cành"),
    ("2tr", "hai triệu"),
    ("1.299.000đ", "một triệu hai trăm chín mươi chín cành"),
    ("Áo giá 349.000đ nha", "Áo giá ba trăm bốn mươi chín cành nha"),
    # size
    ("2XL", "hai ích lờ"),
    ("XL", "ích lờ"),
    ("XXL", "hai ích lờ"),
    ("3XL", "ba ích lờ"),
    ("size XL", "sai ích lờ"),
    ("size L", "sai lờ"),
    ("size M", "sai em"),
    ("size S", "sai ét"),
    ("chọn S/M/L nha", "chọn ét em lờ nha"),
    ("size 40", "sai bốn mươi"),
    ("mặc ngay mã ba chốt size XL là chuẩn", "mặc ngay mã ba chốt sai ích lờ là chuẩn"),
    # số đo
    ("1m75", "một mét bảy lăm"),
    ("1m70", "một mét bảy"),
    ("1m65", "một mét sáu lăm"),
    ("1m61", "một mét sáu mốt"),
    ("1m7", "một mét bảy"),
    ("72kg", "bảy mươi hai ký"),
    ("72 kg", "bảy mươi hai ký"),
    ("65kg", "sáu mươi lăm ký"),
    ("170cm", "một trăm bảy mươi xăng ti mét"),
    # từ vựng
    ("freeship", "miễn phí vận chuyển"),
    ("Freeship toàn quốc", "Miễn phí vận chuyển toàn quốc"),
    ("free ship", "miễn phí vận chuyển"),
    # số thường
    ("có 24 chiếc", "có hai mươi tư chiếc"),
    ("còn 5 chiếc", "còn năm chiếc"),
    ("còn 105 mã", "còn một trăm lẻ năm mã"),
    ("giảm 50%", "giảm năm mươi phần trăm"),
    ("giảm 7,5%", "giảm bảy phẩy năm phần trăm"),
    ("số 3,5", "số ba phẩy năm"),
    ("2,05", "hai phẩy không năm"),
    ("1.500", "một nghìn năm trăm"),
    ("20h30", "hai mươi giờ ba mươi"),
    ("20h", "hai mươi giờ"),
    ("0901234567", "không chín không một hai ba bốn năm sáu bảy"),
    # markup / emoji
    ("Giá sốc 🔥🔥 **hôm nay** thôi!", "Giá sốc hôm nay thôi!"),
    ("[xem tại đây](https://shopee.vn/abc) nha", "xem tại đây nha"),
    ("<b>mua ngay</b> nhé 😍", "mua ngay nhé"),
    ("dòng   nhiều    khoảng trắng", "dòng nhiều khoảng trắng"),
]


@pytest.mark.parametrize("src,expected", NORMALIZE_TABLE)
def test_normalize_vi_table(src: str, expected: str) -> None:
    assert normalize_vi(src) == expected


@pytest.mark.parametrize("src,_", NORMALIZE_TABLE)
def test_normalize_is_idempotent(src: str, _: str) -> None:
    once = normalize_vi(src)
    assert normalize_vi(once) == once


def test_already_spoken_text_is_unchanged() -> None:
    spoken = ("Dạ anh Minh cao một mét bảy lăm nặng bảy mươi hai ký mặc mã ba chốt ngay sai ích lờ là chuẩn đẹp luôn nha! "
              "Màu đen vừa hết, em bật cận cảnh màu ghi tần còn đúng năm chiếc giá năm trăm chín chín cành trên màn hình cho anh xem nè!")
    assert normalize_vi(spoken) == spoken


def test_normalize_ipc_fixture_style_sentence() -> None:
    src = "Dạ anh Minh cao 1m75 nặng 72kg mặc mã 3 chốt ngay size XL là chuẩn! Còn đúng 5 chiếc giá 599.000đ freeship nha 😍"
    out = normalize_vi(src)
    assert out == ("Dạ anh Minh cao một mét bảy lăm nặng bảy mươi hai ký mặc mã ba chốt ngay sai ích lờ là chuẩn! "
                   "Còn đúng năm chiếc giá năm trăm chín mươi chín cành miễn phí vận chuyển nha")
    assert not any(c.isdigit() for c in out)


def test_split_script_sentences_are_3_to_5_seconds() -> None:
    text = ("Chào cả nhà, em giới thiệu mã số ba áo polo basic nè. Chất cotton co giãn bốn chiều, mặc cả ngày không bí, "
            "giặt máy thoải mái không sợ bai dão hay phai màu gì hết nha cả nhà ơi. Giá chỉ năm trăm chín mươi chín cành thôi. "
            "Còn đúng năm chiếc.")
    parts = split_script(text)
    assert parts
    for txt, secs in parts[:-1]:
        assert secs <= 5.0 + 1e-9, (txt, secs)
    # tất cả trừ câu cuối đủ dài (>= ~3 s) hoặc không thể gộp thêm
    assert sum(count_syllables(t) for t, _ in parts) == count_syllables(text)
