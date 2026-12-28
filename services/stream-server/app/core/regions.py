"""Cấu hình đa khu vực Shopee (VN, SG, MY, TH, ID, PH, TW, BR, Global): tiền tệ, múi giờ, giọng TTS & nhãn hiển thị."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta, timezone


@dataclass(frozen=True)
class RegionSpec:
    code: str
    label: str
    currency: str
    symbol: str
    decimals: int
    tz_offset_hours: float
    shopee_portal_url: str
    default_voice: str
    gtts_lang: str
    is_vietnamese: bool
    pin_prefix: str
    pinned_label: str
    watching_suffix: str


REGIONS: dict[str, RegionSpec] = {
    "VN": RegionSpec(
        code="VN",
        label="Việt Nam (Shopee VN)",
        currency="VND",
        symbol="đ",
        decimals=0,
        tz_offset_hours=7.0,
        shopee_portal_url="https://live.shopee.vn",
        default_voice="vi-VN-HoaiMyNeural",
        gtts_lang="vi",
        is_vietnamese=True,
        pin_prefix="MÃ",
        pinned_label="Đã ghim",
        watching_suffix="xem",
    ),
    "SG": RegionSpec(
        code="SG",
        label="Singapore (Shopee SG)",
        currency="SGD",
        symbol="S$",
        decimals=2,
        tz_offset_hours=8.0,
        shopee_portal_url="https://live.shopee.sg",
        default_voice="en-SG-LunaNeural",
        gtts_lang="en",
        is_vietnamese=False,
        pin_prefix="#",
        pinned_label="Pinned",
        watching_suffix="live",
    ),
    "MY": RegionSpec(
        code="MY",
        label="Malaysia (Shopee MY)",
        currency="MYR",
        symbol="RM",
        decimals=2,
        tz_offset_hours=8.0,
        shopee_portal_url="https://live.shopee.com.my",
        default_voice="ms-MY-YasminNeural",
        gtts_lang="ms",
        is_vietnamese=False,
        pin_prefix="#",
        pinned_label="Pinned",
        watching_suffix="live",
    ),
    "TH": RegionSpec(
        code="TH",
        label="Thailand (Shopee TH)",
        currency="THB",
        symbol="฿",
        decimals=0,
        tz_offset_hours=7.0,
        shopee_portal_url="https://live.shopee.co.th",
        default_voice="th-TH-PremwadeeNeural",
        gtts_lang="th",
        is_vietnamese=False,
        pin_prefix="#",
        pinned_label="ปักหมุด",
        watching_suffix="live",
    ),
    "ID": RegionSpec(
        code="ID",
        label="Indonesia (Shopee ID)",
        currency="IDR",
        symbol="Rp",
        decimals=0,
        tz_offset_hours=7.0,
        shopee_portal_url="https://live.shopee.co.id",
        default_voice="id-ID-GadisNeural",
        gtts_lang="id",
        is_vietnamese=False,
        pin_prefix="#",
        pinned_label="Disematkan",
        watching_suffix="live",
    ),
    "PH": RegionSpec(
        code="PH",
        label="Philippines (Shopee PH)",
        currency="PHP",
        symbol="₱",
        decimals=0,
        tz_offset_hours=8.0,
        shopee_portal_url="https://live.shopee.ph",
        default_voice="fil-PH-BlessicaNeural",
        gtts_lang="tl",
        is_vietnamese=False,
        pin_prefix="#",
        pinned_label="Pinned",
        watching_suffix="live",
    ),
    "TW": RegionSpec(
        code="TW",
        label="Taiwan (Shopee TW)",
        currency="TWD",
        symbol="NT$",
        decimals=0,
        tz_offset_hours=8.0,
        shopee_portal_url="https://live.shopee.tw",
        default_voice="zh-TW-HsiaoChenNeural",
        gtts_lang="zh-TW",
        is_vietnamese=False,
        pin_prefix="#",
        pinned_label="置頂",
        watching_suffix="live",
    ),
    "BR": RegionSpec(
        code="BR",
        label="Brazil (Shopee BR)",
        currency="BRL",
        symbol="R$",
        decimals=2,
        tz_offset_hours=-3.0,
        shopee_portal_url="https://live.shopee.com.br",
        default_voice="pt-BR-FranciscaNeural",
        gtts_lang="pt",
        is_vietnamese=False,
        pin_prefix="#",
        pinned_label="Fixado",
        watching_suffix="live",
    ),
    "GLOBAL": RegionSpec(
        code="GLOBAL",
        label="Global / Custom (USD)",
        currency="USD",
        symbol="$",
        decimals=2,
        tz_offset_hours=0.0,
        shopee_portal_url="",
        default_voice="en-US-JennyNeural",
        gtts_lang="en",
        is_vietnamese=False,
        pin_prefix="#",
        pinned_label="Pinned",
        watching_suffix="live",
    ),
}

VOICE_CATALOG: list[dict[str, str]] = [
    {"id": "vi-VN-HoaiMyNeural", "label": "Tiếng Việt — Hoài My (Nữ)", "region": "VN"},
    {"id": "vi-VN-NamMinhNeural", "label": "Tiếng Việt — Nam Minh (Nam)", "region": "VN"},
    {"id": "en-SG-LunaNeural", "label": "English (SG) — Luna (Female)", "region": "SG"},
    {"id": "en-SG-WayneNeural", "label": "English (SG) — Wayne (Male)", "region": "SG"},
    {"id": "en-US-JennyNeural", "label": "English (US) — Jenny (Female)", "region": "GLOBAL"},
    {"id": "ms-MY-YasminNeural", "label": "Bahasa Melayu (MY) — Yasmin", "region": "MY"},
    {"id": "th-TH-PremwadeeNeural", "label": "ภาษาไทย (TH) — Premwadee", "region": "TH"},
    {"id": "id-ID-GadisNeural", "label": "Bahasa Indonesia (ID) — Gadis", "region": "ID"},
    {"id": "fil-PH-BlessicaNeural", "label": "Filipino / Tagalog (PH) — Blessica", "region": "PH"},
    {"id": "zh-TW-HsiaoChenNeural", "label": "繁體中文 (TW) — HsiaoChen", "region": "TW"},
    {"id": "pt-BR-FranciscaNeural", "label": "Português (BR) — Francisca", "region": "BR"},
]


def get_region_spec(code: str | None) -> RegionSpec:
    k = (code or "VN").strip().upper()
    return REGIONS.get(k, REGIONS["VN"])


def get_region_timezone(code: str | None) -> timezone:
    spec = get_region_spec(code)
    return timezone(timedelta(hours=spec.tz_offset_hours))


def format_price(amount: float | int, region: str | None = "VN") -> str:
    spec = get_region_spec(region)
    val = float(amount)
    if spec.code == "VN":
        return f"{int(round(val)):,}".replace(",", ".") + spec.symbol
    if spec.code == "ID":
        return f"{spec.symbol}{int(round(val)):,}".replace(",", ".")
    if spec.decimals == 0:
        return f"{spec.symbol}{int(round(val)):,}"
    return f"{spec.symbol}{val:,.2f}"


def infer_gtts_lang(voice_id: str | None, region: str | None = "VN") -> str:
    v = (voice_id or "").strip().lower()
    if v.startswith("vi-"):
        return "vi"
    if v.startswith("en-"):
        return "en"
    if v.startswith("ms-"):
        return "ms"
    if v.startswith("th-"):
        return "th"
    if v.startswith("id-"):
        return "id"
    if v.startswith(("fil-", "tl-")):
        return "tl"
    if v.startswith("zh-tw") or v.startswith("zh-hk"):
        return "zh-TW"
    if v.startswith("zh-"):
        return "zh-CN"
    if v.startswith("pt-"):
        return "pt"
    if v.startswith("es-"):
        return "es"
    if v.startswith("ja-"):
        return "ja"
    if v.startswith("ko-"):
        return "ko"
    return get_region_spec(region).gtts_lang
