"""Chuẩn hoá văn bản bán hàng tiếng Việt thành lời nói tự nhiên cho TTS & sinh 5 kịch bản sạch."""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

from ..models import ProductItem
from .regions import format_price, get_region_spec

_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]
_SCALES = ["", "nghìn", "triệu", "tỷ"]

_VI_FOLD_MAP = str.maketrans({
    **{c: "a" for c in "àáạảãâầấậẩẫăằắặẳẵÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴ"},
    **{c: "e" for c in "èéẹẻẽêềếệểễÈÉẸẺẼÊỀẾỆỂỄ"},
    **{c: "i" for c in "ìíịỉĩÌÍỊỈĨ"},
    **{c: "o" for c in "òóọỏõôồốộổỗơờớợởỡÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠ"},
    **{c: "u" for c in "ùúụủũưừứựửữÙÚỤỦŨƯỪỨỰỬỮ"},
    **{c: "y" for c in "ỳýỵỷỹỲÝỴỶỸ"},
    "đ": "d",
    "Đ": "d",
})


def fold_vi(text: str | None) -> str:
    """Bỏ dấu tiếng Việt (kể cả NFD + đ->d), hạ chữ thường và gộp khoảng trắng."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", text)
    no_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    folded = no_marks.translate(_VI_FOLD_MAP).lower()
    return re.sub(r"\s+", " ", folded).strip()


def contains_phrase(folded_haystack: str, folded_needle: str) -> bool:
    if not folded_haystack or not folded_needle:
        return False
    pattern = rf"(?<![a-z0-9]){re.escape(folded_needle)}(?![a-z0-9])"
    return re.search(pattern, folded_haystack) is not None


def format_vnd(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + "đ"


def _read_group(g: int, leading: bool) -> str:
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
    if n < 0:
        raise ValueError("chỉ hỗ trợ số không âm")
    if n == 0:
        return "không"
    if n >= 10**15:
        return digits_to_words(str(n))
    groups: list[int] = []
    m = n
    while m:
        m, r = divmod(m, 1000)
        groups.append(r)
    out: list[str] = []
    seen_nonzero = False
    for idx in range(len(groups) - 1, -1, -1):
        g = groups[idx]
        if g == 0:
            continue
        text = _read_group(g, leading=not seen_nonzero)
        seen_nonzero = True
        suffix = _SCALES[idx] if idx < 4 else {4: "nghìn tỷ", 5: "triệu tỷ"}[idx]
        out.append(f"{text} {suffix}".strip())
    return " ".join(out)


def digits_to_words(s: str) -> str:
    return " ".join(_DIGITS[int(c)] for c in s if c.isdigit())


def _tail_digit(u: int) -> str:
    return {1: "mốt", 4: "tư", 5: "lăm"}.get(u, _DIGITS[u])


def money_words(amount: int) -> str:
    if amount >= 1000 and amount % 1000 == 0:
        ty, rem = divmod(amount, 10**9)
        tri, rem = divmod(rem, 10**6)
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
    return " ".join(number_to_words(int(p)) for p in re.findall(r"\d+", s))


def _money_value(num: str) -> float:
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", num):
        return float(re.sub(r"[.,]", "", num))
    return float(num.replace(",", "."))


_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U0000FE00-\U0000FE0F"
    "\U0000200D\U000020E3\U0001F1E6-\U0001F1FF\U00002190-\U000021FF\U00002300-\U000023FF\u00a9\u00ae\u2122]+"
)
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_HTML = re.compile(r"</?[A-Za-z][^>]*>")
_MD_CHARS = re.compile(r"[*_`~#>|\\]+")
_HANDLE = re.compile(r"@(\w+)")

_NUM = r"\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?"
_MONEY_SUFFIX = re.compile(rf"(?<![\w.,])({_NUM})\s*(?:đồng|vnđ|vnd|đ|₫)(?![\w])", re.IGNORECASE)
_MONEY_K = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s?k(?![\w])", re.IGNORECASE)
_MONEY_TR = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s?(?:tr|triệu)(\d{1,2})?(?![\w])", re.IGNORECASE)

_SIZE_TOKEN = r"(?:\d?X{1,3}[LS]|[SML])"
_SIZE_AFTER_KW = re.compile(rf"(?<![\w])(sai|cỡ)\s+({_SIZE_TOKEN}(?:\s*(?:[,/]|\bvà\b|\bhoặc\b)\s*{_SIZE_TOKEN})*)(?![\w])")
_SIZE_SLASH = re.compile(rf"(?<![\w])({_SIZE_TOKEN}(?:/{_SIZE_TOKEN})+)(?![\w])")
_SIZE_STANDALONE = re.compile(r"(?<![\w])(\d?X{1,3}[LS])(?![\w])")
_SIZE_ANY = re.compile(_SIZE_TOKEN)
_SIZE_KEYWORD = re.compile(r"(?<![\w])size(?![\w])", re.IGNORECASE)

_HEIGHT_M = re.compile(r"(?<![\w.,])(\d)m(\d{1,2})(?![\w])")
_HEIGHT_DEC_M = re.compile(r"(?<![\w.,])(\d)[.,](\d{1,2})\s?m(?![\w])")
_CM = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*cm(?![\w])", re.IGNORECASE)
_METER = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*m(?![\w])")
_KG = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*kg(?![\w])", re.IGNORECASE)
_PERCENT = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*%")
_TIME = re.compile(r"(?<![\w.,])(\d{1,2})h(\d{2})?(?![\w])")
_PHONE = re.compile(r"(?<![\w.,])0\d{8,10}(?![\w.,])")
_NUMBER = re.compile(r"(?<![\w])\d+(?:[.,]\d+)*(?![\w])")

_LEXICON = [
    (re.compile(r"(?<![\w])free[\s\-]?ship(?![\w])", re.IGNORECASE), "miễn phí vận chuyển"),
    (re.compile(r"(?<![\w])COD(?![\w])"), "thanh toán khi nhận hàng"),
    (re.compile(r"(?<![\w])OK(?![\w])"), "ô kê"),
    (re.compile(r"\s*&\s*"), " và "),
]
_SPACES = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.!?;:])")


def strip_markup(text: str) -> str:
    text = _MD_LINK.sub(r"\1", text)
    text = _URL.sub(" ", text)
    text = _HTML.sub(" ", text)
    text = _EMOJI.sub(" ", text)
    text = _HANDLE.sub(lambda m: m.group(1).replace("_", " "), text)
    text = _MD_CHARS.sub(" ", text)
    return text


def _size_token_words(tok: str) -> str:
    if tok == "S":
        return "ét"
    if tok == "M":
        return "em"
    if tok == "L":
        return "lờ"
    m = re.fullmatch(r"(\d?)(X{1,3})([LS])", tok)
    if not m:
        return tok
    n = int(m.group(1)) if m.group(1) else len(m.group(2))
    tail = "lờ" if m.group(3) == "L" else "ét"
    return ("ích " if n == 1 else f"{_DIGITS[n]} ích ") + tail


def _cm_part_words(frac: str) -> str:
    if len(frac) == 1:
        return _DIGITS[int(frac)]
    tens, units = int(frac[0]), int(frac[1])
    if tens == 0:
        return f"không {_DIGITS[units]}" if units else "không"
    return _DIGITS[tens] if units == 0 else f"{_DIGITS[tens]} {_tail_digit(units)}"


def normalize_vi(text: str) -> str:
    t = strip_markup(text)
    t = _MONEY_SUFFIX.sub(lambda m: money_words(int(round(_money_value(m.group(1))))), t)
    t = _MONEY_TR.sub(
        lambda m: money_words(
            int(round(float(m.group(1).replace(",", ".")) * 1_000_000))
            + (int(m.group(2)) * 10 ** (6 - len(m.group(2))) if m.group(2) else 0)
        ),
        t,
    )
    t = _MONEY_K.sub(lambda m: money_words(int(round(float(m.group(1).replace(",", ".")) * 1000))), t)
    t = _SIZE_KEYWORD.sub("sai", t)
    t = _SIZE_AFTER_KW.sub(lambda m: f"{m.group(1)} {_SIZE_ANY.sub(lambda x: _size_token_words(x.group(0)), m.group(2))}", t)
    t = _SIZE_SLASH.sub(lambda m: _SIZE_ANY.sub(lambda x: _size_token_words(x.group(0)), m.group(1).replace("/", " ")), t)
    t = _SIZE_STANDALONE.sub(lambda m: _size_token_words(m.group(1)), t)
    t = _HEIGHT_M.sub(lambda m: f"{_DIGITS[int(m.group(1))]} mét {_cm_part_words(m.group(2))}", t)
    t = _HEIGHT_DEC_M.sub(lambda m: f"{_DIGITS[int(m.group(1))]} mét {_cm_part_words(m.group(2))}", t)
    t = _CM.sub(lambda m: f"{_plain_number_to_words(m.group(1))} xăng ti mét", t)
    t = _KG.sub(lambda m: f"{_plain_number_to_words(m.group(1))} ký", t)
    t = _METER.sub(lambda m: f"{_plain_number_to_words(m.group(1))} mét", t)
    t = _PERCENT.sub(lambda m: f"{_plain_number_to_words(m.group(1))} phần trăm", t)
    t = _TIME.sub(
        lambda m: (
            f"{number_to_words(int(m.group(1)))} giờ"
            if not m.group(2) or int(m.group(2)) == 0
            else f"{number_to_words(int(m.group(1)))} giờ {'không ' + _DIGITS[int(m.group(2))] if int(m.group(2)) < 10 else number_to_words(int(m.group(2)))}"
        ),
        t,
    )
    t = _PHONE.sub(lambda m: digits_to_words(m.group(0)), t)
    t = _NUMBER.sub(lambda m: _plain_number_to_words(m.group(0)), t)
    for pat, repl in _LEXICON:
        t = pat.sub(repl, t)
    t = _SPACES.sub(" ", t).strip()
    return _SPACE_BEFORE_PUNCT.sub(r"\1", t)


def build_5_scripts(product: ProductItem, region: str = "VN") -> list[str]:
    spec = get_region_spec(region)
    in_stock = [v for v in product.variants if v.stock > 0]
    colors = sorted({v.color for v in in_stock if v.color}) or (["tiêu chuẩn"] if spec.is_vietnamese else ["Standard"])
    sizes = sorted({v.size for v in in_stock if v.size}) or ["Freesize"]
    price_str = format_price(product.price_vnd, spec.code)
    color_txt = ", ".join(colors[:3])
    size_txt = ", ".join(sizes[:4])

    if spec.is_vietnamese:
        pin = f"mã {product.pin_index:02d}"
        return [
            f"Dạ em lên tiếp {pin} {product.name}, giá ưu đãi hôm nay chỉ {price_str}. Hiện còn sẵn màu {color_txt}, đủ size {size_txt}, anh chị bấm vào giỏ hàng áp voucher luôn nhé!",
            f"Mẫu {pin} {product.name} đang giữ giá live {price_str} thôi cả nhà ơi. Anh chị để lại chiều cao cân nặng dưới bình luận, hệ thống em chốt chuẩn size ngay ạ!",
            f"Ai săn {product.name} ({pin}) thì chốt liền tay nhé, giá trên giỏ hàng chỉ {price_str}. Hiện bên em đang có sẵn các màu {color_txt}, số lượng có hạn ạ.",
            f"Lên nhanh {pin} {product.name} chỉ {price_str} trong phiên live này. Các anh chị cần xem cận chất vải hoặc hỏi size {size_txt} cứ nhắn em lên ngay nhé!",
            f"Ưu đãi {pin} {product.name} hôm nay {price_str} áp mã giảm sâu trong giỏ. Nhấn giỏ hàng bên dưới để chọn đúng màu {color_txt} còn hàng ạ!",
        ]

    pin = f"number {product.pin_index:02d}"
    return [
        f"Next up is item {pin}, {product.name}, live flash price only {price_str}. Available in {color_txt}, sizes {size_txt}. Tap the shopping bag below to claim your voucher!",
        f"Item {pin}, {product.name}, is live at {price_str} right now. Drop your height and weight in chat and our system will match your exact size!",
        f"Don't miss {product.name} item {pin} at just {price_str}. Ready stock in {color_txt}, limited quantities left in the live basket!",
        f"Quick highlight on item {pin}, {product.name}, only {price_str} during this livestream. Ask in chat if you need close-ups or help picking size {size_txt}!",
        f"Special live deal for {product.name} ({pin}) at {price_str} with extra platform vouchers. Tap the orange bag now to check out!",
    ]


def dedup_preserve(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        k = x.strip()
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out
