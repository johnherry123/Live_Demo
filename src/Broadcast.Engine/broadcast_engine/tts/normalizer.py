"""Chuẩn hoá văn bản bán hàng tiếng Việt thành *lời nói* (text normalisation cho TTS).

``normalize_vi`` có tính **luỹ đẳng**: chạy lại trên văn bản đã là lời nói thì không đổi.

Các quy tắc chính
-----------------
* Tiền: ``599.000đ`` / ``599k`` / ``1tr2``  ->  "năm trăm chín mươi chín cành" / "một triệu hai trăm cành".
  (``cành`` = nghìn theo cách nói bán hàng; số tiền không tròn nghìn đọc "… đồng".)
* Size: ``2XL`` -> "hai ích lờ", ``XL`` -> "ích lờ", ``size XL`` -> "sai ích lờ", ``S/M/L`` -> "ét em lờ".
* Số đo: ``1m75`` -> "một mét bảy lăm", ``72kg`` -> "bảy mươi hai ký", ``170cm`` -> "… xăng ti mét".
* Số thường/thập phân/phần trăm/giờ/điện thoại sang chữ (đúng "lẻ", "mươi/mười", "lăm", "mốt", "tư").
* Bỏ emoji, markdown, HTML, URL.
"""
from __future__ import annotations

import re

_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]
_SCALES = ["", "nghìn", "triệu", "tỷ"]


# ============================================================================ số -> chữ
def _read_group(g: int, leading: bool) -> str:
    """Đọc nhóm 3 chữ số (0..999). ``leading``: nhóm đầu tiên (không đọc 'không trăm')."""
    h, rest = divmod(g, 100)
    t, u = divmod(rest, 10)
    parts: list[str] = []
    if h > 0 or not leading:
        parts += [_DIGITS[h], "trăm"]
    if t == 0:
        if u > 0:
            if h > 0 or not leading:
                parts.append("lẻ")
            parts.append(_DIGITS[u])
    elif t == 1:
        parts.append("mười")
        if u == 5:
            parts.append("lăm")
        elif u > 0:
            parts.append(_DIGITS[u])
    else:
        parts += [_DIGITS[t], "mươi"]
        if u == 1:
            parts.append("mốt")
        elif u == 4:
            parts.append("tư")
        elif u == 5:
            parts.append("lăm")
        elif u > 0:
            parts.append(_DIGITS[u])
    return " ".join(parts)


def number_to_words(n: int) -> str:
    """Số nguyên không âm -> chữ Việt. Quá 15 chữ số: đọc từng chữ số."""
    if n < 0:
        raise ValueError("chỉ hỗ trợ số không âm")
    if n == 0:
        return "không"
    if n >= 10 ** 15:
        return digits_to_words(str(n))
    groups: list[int] = []
    m = n
    while m:
        m, r = divmod(m, 1000)
        groups.append(r)
    # nhóm >= 10^9 : "X tỷ" lặp (vd 1.000.000.000.000 = "một nghìn tỷ")
    out: list[str] = []
    seen_nonzero = False
    for idx in range(len(groups) - 1, -1, -1):
        g = groups[idx]
        if g == 0:
            continue
        text = _read_group(g, leading=not seen_nonzero)
        seen_nonzero = True
        # idx 3 = tỷ; idx 4 = nghìn tỷ; idx 5 = triệu tỷ
        suffix = _SCALES[idx] if idx < 4 else {4: "nghìn tỷ", 5: "triệu tỷ"}[idx]
        out.append(f"{text} {suffix}".strip())
    return " ".join(out)


def digits_to_words(s: str) -> str:
    """Đọc từng chữ số (số điện thoại, mã)."""
    return " ".join(_DIGITS[int(c)] for c in s if c.isdigit())


def _tail_digit(u: int) -> str:
    """Chữ số cuối khi đọc kiểu 'bảy lăm' / 'sáu mốt' / 'bảy tư'."""
    return {1: "mốt", 4: "tư", 5: "lăm"}.get(u, _DIGITS[u])


def money_words(amount: int) -> str:
    """Đọc số tiền VND kiểu bán hàng: tròn nghìn -> '… cành' (không 'đồng'), còn lại '… đồng'."""
    if amount >= 1000 and amount % 1000 == 0:
        ty, rem = divmod(amount, 10 ** 9)
        tri, rem = divmod(rem, 10 ** 6)
        thou = rem // 1000
        parts: list[str] = []
        seen = False
        if ty:
            parts.append(f"{number_to_words(ty)} tỷ")
            seen = True
        if tri:
            parts.append(f"{_read_group(tri, not seen)} triệu")
            seen = True
        if thou:
            parts.append(f"{_read_group(thou, not seen)} cành")
        return " ".join(parts)
    return f"{number_to_words(amount)} đồng"


def _decimal_words(int_part: int, frac: str) -> str:
    if len(frac) <= 2 and not frac.startswith("0"):
        frac_words = number_to_words(int(frac))
    else:
        frac_words = digits_to_words(frac)
    return f"{number_to_words(int_part)} phẩy {frac_words}"


def _plain_number_to_words(s: str) -> str:
    """Số thường trong văn bản: '1.500' = nghìn; '3,5' / '3.5' = thập phân; '1.500,5' = cả hai."""
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+", s):
        ip, fp = s.split(",")
        return _decimal_words(int(ip.replace(".", "")), fp)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        return number_to_words(int(s.replace(".", "")))
    if re.fullmatch(r"\d+[.,]\d+", s):
        ip, fp = re.split(r"[.,]", s)
        return _decimal_words(int(ip), fp)
    if re.fullmatch(r"\d+", s):
        return number_to_words(int(s))
    # chuỗi lạ (vd '1.2.3') -> đọc từng đoạn số
    return " ".join(number_to_words(int(p)) for p in re.findall(r"\d+", s))


def _money_value(num: str) -> float:
    """Chuỗi số trong ngữ cảnh tiền: '599.000' (nghìn), '599,000' (nghìn), '1,5' (thập phân)."""
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", num):
        return float(re.sub(r"[.,]", "", num))
    return float(num.replace(",", "."))


# ============================================================================ loại bỏ markup
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U0000FE00-\U0000FE0F"
    "\U0000200D\U000020E3\U0001F1E6-\U0001F1FF\U00002190-\U000021FF\U00002300-\U000023FF\u00a9\u00ae\u2122]+"
)
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_HTML = re.compile(r"</?[A-Za-z][^>]*>")
_MD_CHARS = re.compile(r"[*_`~#>|\\]+")
_HANDLE = re.compile(r"@(\w+)")


def strip_markup(text: str) -> str:
    text = _MD_LINK.sub(r"\1", text)
    text = _URL.sub(" ", text)
    text = _HTML.sub(" ", text)
    text = _EMOJI.sub(" ", text)
    text = _HANDLE.sub(lambda m: m.group(1).replace("_", " "), text)
    text = _MD_CHARS.sub(" ", text)
    return text


# ============================================================================ tiền
_NUM = r"\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?"
_MONEY_SUFFIX = re.compile(rf"(?<![\w.,])({_NUM})\s*(?:đồng|vnđ|vnd|đ|₫)(?![\w])", re.IGNORECASE)
_MONEY_K = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s?k(?![\w])", re.IGNORECASE)
_MONEY_TR = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s?(?:tr|triệu)(\d{1,2})?(?![\w])", re.IGNORECASE)


def _sub_money_suffix(m: re.Match[str]) -> str:
    return money_words(int(round(_money_value(m.group(1)))))


def _sub_money_k(m: re.Match[str]) -> str:
    # '599k' -> 599.000 ; '1,5k' -> 1.500
    return money_words(int(round(float(m.group(1).replace(",", ".")) * 1000)))


def _sub_money_tr(m: re.Match[str]) -> str:
    base = float(m.group(1).replace(",", "."))
    tail = m.group(2)
    amount = int(round(base * 1_000_000))
    if tail:
        amount += int(tail) * 10 ** (6 - len(tail))
    return money_words(amount)


# ============================================================================ size
_SIZE_TOKEN = r"(?:\d?X{1,3}[LS]|[SML])"
_SIZE_AFTER_KW = re.compile(
    rf"(?<![\w])(sai|cỡ)\s+({_SIZE_TOKEN}(?:\s*(?:[,/]|\bvà\b|\bhoặc\b)\s*{_SIZE_TOKEN})*)(?![\w])"
)
_SIZE_SLASH = re.compile(rf"(?<![\w])({_SIZE_TOKEN}(?:/{_SIZE_TOKEN})+)(?![\w])")
_SIZE_STANDALONE = re.compile(r"(?<![\w])(\d?X{1,3}[LS])(?![\w])")
_SIZE_ANY = re.compile(_SIZE_TOKEN)
_SIZE_KEYWORD = re.compile(r"(?<![\w])size(?![\w])", re.IGNORECASE)


def _size_token_words(tok: str) -> str:
    if tok == "S":
        return "ét"
    if tok == "M":
        return "em"
    if tok == "L":
        return "lờ"
    m = re.fullmatch(r"(\d?)(X{1,3})([LS])", tok)
    assert m is not None
    n = int(m.group(1)) if m.group(1) else len(m.group(2))
    tail = "lờ" if m.group(3) == "L" else "ét"
    return ("ích " if n == 1 else f"{_DIGITS[n]} ích ") + tail


def _sub_size_list(text: str) -> str:
    return _SIZE_ANY.sub(lambda m: _size_token_words(m.group(0)), text)


# ============================================================================ số đo, giờ, điện thoại
_HEIGHT_M = re.compile(r"(?<![\w.,])(\d)m(\d{1,2})(?![\w])")
_HEIGHT_DEC_M = re.compile(r"(?<![\w.,])(\d)[.,](\d{1,2})\s?m(?![\w])")
_CM = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*cm(?![\w])", re.IGNORECASE)
_METER = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*m(?![\w])")
_KG = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*kg(?![\w])", re.IGNORECASE)
_PERCENT = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*%")
_TIME = re.compile(r"(?<![\w.,])(\d{1,2})h(\d{2})?(?![\w])")
_PHONE = re.compile(r"(?<![\w.,])0\d{8,10}(?![\w.,])")
_NUMBER = re.compile(r"(?<![\w])\d+(?:[.,]\d+)*(?![\w])")


def _cm_part_words(frac: str) -> str:
    if len(frac) == 1:
        return _DIGITS[int(frac)]
    tens, units = int(frac[0]), int(frac[1])
    if tens == 0:
        return f"không {_DIGITS[units]}" if units else "không"
    return _DIGITS[tens] if units == 0 else f"{_DIGITS[tens]} {_tail_digit(units)}"


def _sub_height(m: re.Match[str]) -> str:
    return f"{_DIGITS[int(m.group(1))]} mét {_cm_part_words(m.group(2))}"


def _sub_time(m: re.Match[str]) -> str:
    hh = number_to_words(int(m.group(1)))
    if m.group(2):
        mm = int(m.group(2))
        mm_words = f"không {_DIGITS[mm]}" if 0 < mm < 10 else number_to_words(mm)
        return f"{hh} giờ {mm_words}" if mm else f"{hh} giờ"
    return f"{hh} giờ"


# ============================================================================ từ vựng
_LEXICON: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?<![\w])free[\s\-]?ship(?![\w])", re.IGNORECASE), "miễn phí vận chuyển"),
    (re.compile(r"(?<![\w])COD(?![\w])"), "thanh toán khi nhận hàng"),
    (re.compile(r"(?<![\w])OK(?![\w])"), "ô kê"),
    (re.compile(r"\s*&\s*"), " và "),
]

_SPACES = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.!?;:])")


def normalize_vi(text: str) -> str:
    """Chuẩn hoá văn bản bán hàng thành lời nói tiếng Việt (luỹ đẳng)."""
    t = strip_markup(text)
    # --- tiền (trước số thường)
    t = _MONEY_SUFFIX.sub(_sub_money_suffix, t)
    t = _MONEY_TR.sub(_sub_money_tr, t)
    t = _MONEY_K.sub(_sub_money_k, t)
    # --- size
    t = _SIZE_KEYWORD.sub("sai", t)
    t = _SIZE_AFTER_KW.sub(lambda m: f"{m.group(1)} {_sub_size_list(m.group(2))}", t)
    t = _SIZE_SLASH.sub(lambda m: _sub_size_list(m.group(1).replace("/", " ")), t)
    t = _SIZE_STANDALONE.sub(lambda m: _size_token_words(m.group(1)), t)
    # --- số đo
    t = _HEIGHT_M.sub(_sub_height, t)
    t = _HEIGHT_DEC_M.sub(_sub_height, t)
    t = _CM.sub(lambda m: f"{_plain_number_to_words(m.group(1))} xăng ti mét", t)
    t = _KG.sub(lambda m: f"{_plain_number_to_words(m.group(1))} ký", t)
    t = _METER.sub(lambda m: f"{_plain_number_to_words(m.group(1))} mét", t)
    t = _PERCENT.sub(lambda m: f"{_plain_number_to_words(m.group(1))} phần trăm", t)
    t = _TIME.sub(_sub_time, t)
    t = _PHONE.sub(lambda m: digits_to_words(m.group(0)), t)
    # --- số còn lại
    t = _NUMBER.sub(lambda m: _plain_number_to_words(m.group(0)), t)
    # --- từ vựng
    for pat, repl in _LEXICON:
        t = pat.sub(lambda m, r=repl: (r[:1].upper() + r[1:]) if m.group(0)[:1].isupper() and m.group(0).strip() else r, t)
    t = _SPACES.sub(" ", t).strip()
    t = _SPACE_BEFORE_PUNCT.sub(r"\1", t)
    return t
