"""Phân tích bình luận & tra cứu Size + Tồn kho xác định (ported từ DeterministicSizeLookup)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import ProductItem, SizeRuleRow, SizeTieBreak
from .tts_normalizer import contains_phrase, fold_vi

_METER_CM = re.compile(r"(?<!\d)([12])\s?m\s?(\d{1,2})(?!\d)")
_CENTIMETERS = re.compile(r"(?<!\d)(1[3-9]\d|2[01]\d)\s?cm\b")
_CAO_NUM = re.compile(r"\bcao\s*(1[3-9]\d|2[01]\d)\b")
_KG = re.compile(r"(?<!\d)(\d{2,3}(?:[.,]\d)?)\s?(?:kg|kgs|ky|ki|kilo|kilogram)\b")
_NANG_NUM = re.compile(r"\bnang\s*(\d{2,3})\b(?!\s?(?:m|cm))")
_PIN_CODE = re.compile(r"(?:(?<!\w)#|\b(?:ma|ma so|sp|san pham|so|stt|item|code|no)\s*(?:so\s*)?)(\d{1,3})\b")

_BELLY_PHRASES = (
    "bung", "co bung", "bung bia", "bia", "mo bung", "bung to", "bung bu",
    "hoi map", "map map", "to bung", "thich mac rong", "mac rong", "form rong",
    "thich rong", "rong rai", "mac thoai mai",
)


@dataclass(frozen=True)
class ParsedComment:
    folded: str
    height_cm: float | None
    weight_kg: float | None
    pin_index: int | None
    belly_hint: bool


@dataclass(frozen=True)
class SizeLookupResult:
    status: str  # MATCHED | APPROXIMATE | NEED_MORE_INFO | NO_SIZE_CHART
    matched_size: str | None
    reason: str
    belly_hint: bool
    requested_color: str | None
    requested_color_in_stock: bool | None
    requested_stock: int
    in_stock_colors: list[str]
    sold_out_colors: list[str]
    alternative_colors: list[str]


def parse_comment(raw_text: str) -> ParsedComment:
    folded = fold_vi(raw_text)
    height_cm: float | None = None
    weight_kg: float | None = None
    pin_index: int | None = None

    if m := _METER_CM.search(folded):
        meters = int(m.group(1))
        frac = m.group(2)
        cm = int(frac) * 10 if len(frac) == 1 else int(frac)
        height_cm = float(meters * 100 + cm)
    elif c := _CENTIMETERS.search(folded):
        height_cm = float(int(c.group(1)))
    elif c2 := _CAO_NUM.search(folded):
        height_cm = float(int(c2.group(1)))

    if k := _KG.search(folded):
        weight_kg = float(k.group(1).replace(",", "."))
    elif n := _NANG_NUM.search(folded):
        weight_kg = float(int(n.group(1)))

    if height_cm is not None and not (120 <= height_cm <= 220):
        height_cm = None
    if weight_kg is not None and not (25 <= weight_kg <= 200):
        weight_kg = None

    if p := _PIN_CODE.search(folded):
        pin_index = int(p.group(1))

    belly = any(contains_phrase(folded, b) for b in _BELLY_PHRASES)
    return ParsedComment(folded, height_cm, weight_kg, pin_index, belly)


def find_requested_color(folded_text: str, product: ProductItem) -> str | None:
    best: str | None = None
    best_len = 0
    for color in {v.color for v in product.variants if v.color}:
        fc = fold_vi(color)
        if fc and contains_phrase(folded_text, fc) and len(fc) > best_len:
            best = color
            best_len = len(fc)
    return best


def _bump_larger(size: str, size_order: list[str]) -> str:
    if size not in size_order:
        return size
    idx = size_order.index(size)
    return size_order[min(idx + 1, len(size_order) - 1)]


def _pick(candidates: list[str], size_order: list[str], tie_break: SizeTieBreak) -> str:
    uniq = list(dict.fromkeys(candidates))
    def rank(s: str) -> int:
        return size_order.index(s) if s in size_order else 999
    return max(uniq, key=rank) if tie_break == SizeTieBreak.LARGER_SIZE else min(uniq, key=rank)


def _nearest(rules: list[SizeRuleRow], h: float | None, w: float | None, size_order: list[str], tie_break: SizeTieBreak) -> str:
    def dist(mn: float, mx: float, val: float) -> float:
        return mn - val if val < mn else (val - mx if val > mx else 0.0)
    scored = [
        (r.size, (dist(r.height_min, r.height_max, h) if h is not None else 0.0) + (dist(r.weight_min, r.weight_max, w) if w is not None else 0.0))
        for r in rules
    ]
    min_d = min(d for _, d in scored)
    best = [s for s, d in scored if abs(d - min_d) < 1e-9]
    return _pick(best, size_order, tie_break)


def _color_buckets(product: ProductItem, size: str | None) -> dict[str, int]:
    buckets: dict[str, int] = {}
    for v in product.variants:
        if not v.color:
            continue
        if size is None or not v.size or v.size.lower() == size.lower():
            buckets[v.color] = buckets.get(v.color, 0) + max(0, v.stock)
    return buckets


def resolve_size_and_stock(
    product: ProductItem,
    height_cm: float | None,
    weight_kg: float | None,
    requested_color: str | None,
    belly_hint: bool = False,
) -> SizeLookupResult:
    rules = product.size_rules
    size_order = [r.size for r in rules] or ["S", "M", "L", "XL", "2XL", "3XL"]

    if not rules:
        return _build_result("NO_SIZE_CHART", None, "Sản phẩm chưa cấu hình bảng Size.", belly_hint, requested_color, product)
    if height_cm is None and weight_kg is None:
        return _build_result("NEED_MORE_INFO", None, "Chưa có chiều cao/cân nặng của khách.", belly_hint, requested_color, product)

    by_h = [r for r in rules if height_cm is not None and r.height_min <= height_cm <= r.height_max]
    by_w = [r for r in rules if weight_kg is not None and r.weight_min <= weight_kg <= r.weight_max]

    if height_cm is not None and weight_kg is not None:
        both = [r.size for r in by_h if r in by_w]
        if both:
            size = _pick(both, size_order, product.size_tie_break)
            status = "MATCHED"
            reason = f"Khớp chiều cao {height_cm:g}cm & cân nặng {weight_kg:g}kg."
        else:
            h_best = _pick([r.size for r in by_h], size_order, product.size_tie_break) if by_h else _nearest(rules, height_cm, None, size_order, product.size_tie_break)
            w_best = _pick([r.size for r in by_w], size_order, product.size_tie_break) if by_w else _nearest(rules, None, weight_kg, size_order, product.size_tie_break)
            size = _pick([h_best, w_best], size_order, product.size_tie_break)
            status = "MATCHED" if (by_h or by_w) else "APPROXIMATE"
            reason = f"Chiều cao {height_cm:g}cm ({h_best}), cân nặng {weight_kg:g}kg ({w_best})."
    else:
        matched_set = by_h if height_cm is not None else by_w
        if matched_set:
            size = _pick([r.size for r in matched_set], size_order, product.size_tie_break)
            status = "MATCHED"
            reason = f"Theo chiều cao {height_cm:g}cm." if height_cm is not None else f"Theo cân nặng {weight_kg:g}kg."
        else:
            size = _nearest(rules, height_cm, weight_kg, size_order, product.size_tie_break)
            status = "APPROXIMATE"
            reason = "Số đo ngoài khung chuẩn, chọn size gần nhất."

    if belly_hint and weight_kg is not None:
        # Nếu khách có bụng/thích mặc rộng và cân nặng nằm sát biên trên -> tăng 1 size
        for r in rules:
            if r.size == size and weight_kg >= (r.weight_max - 3):
                bumped = _bump_larger(size, size_order)
                if bumped != size:
                    size = bumped
                    reason += " Khách có bụng/thích rộng nên nâng +1 size cho thoải mái."
                break

    return _build_result(status, size, reason, belly_hint, requested_color, product)


def _build_result(
    status: str,
    size: str | None,
    reason: str,
    belly_hint: bool,
    requested_color: str | None,
    product: ProductItem,
) -> SizeLookupResult:
    buckets = _color_buckets(product, size)
    in_stock = [c for c, st in sorted(buckets.items(), key=lambda kv: -kv[1]) if st > 0]
    sold_out = [c for c, st in buckets.items() if st == 0]

    req_in_stock: bool | None = None
    req_stock = 0
    alternatives: list[str] = []
    if requested_color:
        hit = next(((c, st) for c, st in buckets.items() if fold_vi(c) == fold_vi(requested_color)), None)
        if hit is not None:
            req_stock = hit[1]
            req_in_stock = req_stock > 0
        else:
            req_in_stock = False
        if not req_in_stock:
            alternatives = [c for c in in_stock if fold_vi(c) != fold_vi(requested_color)]

    return SizeLookupResult(
        status=status,
        matched_size=size,
        reason=reason,
        belly_hint=belly_hint,
        requested_color=requested_color,
        requested_color_in_stock=req_in_stock,
        requested_stock=req_stock,
        in_stock_colors=in_stock,
        sold_out_colors=sold_out,
        alternative_colors=alternatives,
    )
