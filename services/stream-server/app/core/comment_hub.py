"""Unified Multi-Platform Comment Router:
1. Quét Guardrails (Prompt Injection / Zalo / SĐT / Ngân hàng / Spam).
2. Tự tra Size + Tồn kho xác định nếu khách hỏi số đo (kể cả gợi ý màu khác khi màu khách hỏi stock = 0).
3. Khớp Video Reply Rules (cắt tức thì 0ms sang Video Reply có sẵn hoặc đọc AI Voice + Text Chat Reply).
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from .guardrails import SAFE_FALLBACK_CHAT, SAFE_FALLBACK_SPOKEN, scan_incoming_comment, validate_outgoing_reply
from .regions import format_price, get_region_spec
from .size_lookup import find_requested_color, parse_comment, resolve_size_and_stock
from .tts_normalizer import contains_phrase, fold_vi, normalize_vi, strip_markup
from ..models import LiveStreamChannel, ProductItem, ReplyMode, UnifiedComment, VideoReplyRule, PlatformType


@dataclass(frozen=True)
class CommentRouteResult:
    comment: UnifiedComment
    video_reply_clip: str | None = None
    pin_product_id: str | None = None
    reply_banner_label: str = ""


def _match_product(folded_comment: str, parsed_pin: int | None, products: list[ProductItem], active_pinned_id: str | None) -> ProductItem | None:
    if parsed_pin is not None:
        by_pin = next((p for p in products if p.pin_index == parsed_pin), None)
        if by_pin is not None:
            return by_pin
    for p in products:
        for alias in p.aliases:
            fa = fold_vi(alias)
            if fa and contains_phrase(folded_comment, fa):
                return p
    if active_pinned_id:
        active = next((p for p in products if p.id == active_pinned_id), None)
        if active:
            return active
    return products[0] if products else None


def route_comment(
    stream: LiveStreamChannel,
    platform: PlatformType,
    username: str,
    raw_content: str,
    products: list[ProductItem],
    rules: list[VideoReplyRule],
) -> CommentRouteResult:
    t0 = time.perf_counter()
    now_ms = int(time.time() * 1000)

    # 1) Tầng chặn đầu vào (Guardrails)
    scan = scan_incoming_comment(raw_content)
    if not scan.is_clean:
        c = UnifiedComment(
            id=f"cmt_{uuid.uuid4().hex[:8]}", stream_id=stream.id, platform=platform,
            username=username, content=raw_content, priority="IGNORE",
            matched_rule_name=f"Guardrails: {scan.reason}",
            reply_mode=ReplyMode.TEXT_ONLY,
            chat_reply="", spoken_reply="", guardrails_verdict=scan.verdict,
            latency_ms=int((time.perf_counter() - t0) * 1000), created_at=now_ms,
        )
        return CommentRouteResult(comment=c)

    spec = get_region_spec(stream.region)
    parsed = parse_comment(raw_content)
    matched_prod = _match_product(parsed.folded, parsed.pin_index, products, stream.active_pinned_product_id)

    # 2) Nếu khách hỏi số đo chiều cao/cân nặng & có sản phẩm -> Tra cứu Size + Tồn kho xác định
    if matched_prod and (parsed.height_cm is not None or parsed.weight_kg is not None):
        req_color = find_requested_color(parsed.folded, matched_prod)
        sz = resolve_size_and_stock(matched_prod, parsed.height_cm, parsed.weight_kg, req_color, parsed.belly_hint)
        price_str = format_price(matched_prod.price_vnd, spec.code)
        if spec.is_vietnamese:
            pin_txt = f"mã {matched_prod.pin_index:02d}"
            if sz.matched_size:
                if sz.requested_color and sz.requested_color_in_stock is False:
                    alt = ", ".join(sz.alternative_colors[:3]) if sz.alternative_colors else ", ".join(sz.in_stock_colors[:3])
                    if alt:
                        spoken = (
                            f"Dạ {username} ơi {pin_txt} size {sz.matched_size} màu {sz.requested_color} bên em vừa hết hàng mất rồi ạ! "
                            f"Mình lấy sang màu {alt} đang sẵn hàng trong giỏ giúp em nha, giá chỉ {price_str} ạ!"
                        )
                        chat = f"@{username} {pin_txt} size {sz.matched_size} hết màu {sz.requested_color}, còn {alt} giá {price_str} ạ!"
                    else:
                        spoken = f"Dạ {username} ơi {pin_txt} size {sz.matched_size} màu {sz.requested_color} hiện đang hết hàng rồi ạ."
                        chat = f"@{username} {pin_txt} size {sz.matched_size} tạm hết hàng ạ!"
                else:
                    avail = f" màu {', '.join(sz.in_stock_colors[:3])}" if sz.in_stock_colors else ""
                    spoken = (
                        f"Dạ {username} lấy {pin_txt} {matched_prod.name} size {sz.matched_size}{avail} mặc chuẩn đẹp luôn nha! "
                        f"Giá live hôm nay {price_str}, mình bấm vào giỏ hàng chốt liền ạ!"
                    )
                    chat = f"@{username} {pin_txt} hợp size {sz.matched_size} ({', '.join(sz.in_stock_colors[:2]) or 'sẵn hàng'}) - {price_str}"
            else:
                spoken = f"Dạ {username} để lại thêm chiều cao cân nặng giúp em để em chốt chuẩn size cho {pin_txt} nhé ạ!"
                chat = f"@{username} nhắn thêm chiều cao cân nặng để shop tư vấn size {pin_txt} ạ!"
            spoken_norm = normalize_vi(spoken)
        else:
            pin_txt = f"item #{matched_prod.pin_index:02d}"
            if sz.matched_size:
                if sz.requested_color and sz.requested_color_in_stock is False:
                    alt = ", ".join(sz.alternative_colors[:3]) if sz.alternative_colors else ", ".join(sz.in_stock_colors[:3])
                    if alt:
                        spoken = (
                            f"Hi {username}, {pin_txt} size {sz.matched_size} in {sz.requested_color} just sold out! "
                            f"We have {alt} in stock right now at only {price_str}, tap the basket below!"
                        )
                        chat = f"@{username} {pin_txt} size {sz.matched_size} {sz.requested_color} sold out, try {alt} ({price_str})!"
                    else:
                        spoken = f"Hi {username}, {pin_txt} size {sz.matched_size} in {sz.requested_color} is currently out of stock."
                        chat = f"@{username} {pin_txt} size {sz.matched_size} is temporarily out of stock!"
                else:
                    avail = f" in {', '.join(sz.in_stock_colors[:3])}" if sz.in_stock_colors else ""
                    spoken = (
                        f"Hi {username}, for {pin_txt} {matched_prod.name} we recommend size {sz.matched_size}{avail}. "
                        f"Live price is {price_str}, tap the shopping bag to check out!"
                    )
                    chat = f"@{username} {pin_txt} recommended size {sz.matched_size} ({', '.join(sz.in_stock_colors[:2]) or 'in stock'}) - {price_str}"
            else:
                spoken = f"Hi {username}, please share your height and weight so we can match your size for {pin_txt}!"
                chat = f"@{username} share your height & weight for {pin_txt} sizing help!"
            spoken_norm = strip_markup(spoken).strip()

        out_check = validate_outgoing_reply(spoken_norm + "\n" + chat)
        if not out_check.is_clean:
            spoken_norm = normalize_vi(SAFE_FALLBACK_SPOKEN) if spec.is_vietnamese else "Please check the live basket for accurate pricing and available stock!"
            chat = SAFE_FALLBACK_CHAT if spec.is_vietnamese else "Please check price & stock directly in the live shopping bag!"

        comment = UnifiedComment(
            id=f"cmt_{uuid.uuid4().hex[:8]}", stream_id=stream.id, platform=platform,
            username=username, content=raw_content, priority="P0",
            matched_rule_name=f"Size Lookup ({sz.status})", matched_product_id=matched_prod.id,
            reply_mode=ReplyMode.AI_VOICE, chat_reply=chat, spoken_reply=spoken_norm,
            guardrails_verdict=out_check.verdict, latency_ms=max(1, int((time.perf_counter() - t0) * 1000)), created_at=now_ms,
        )
        return CommentRouteResult(
            comment=comment,
            pin_product_id=matched_prod.id,
            reply_banner_label=f"AI SIZE • @{username} -> {sz.matched_size or '?'}",
        )

    # 3) So khớp bộ quy tắc Video Reply / Text Reply của Shop
    for rule in rules:
        if not rule.enabled:
            continue
        if any((fk := fold_vi(k)) and (contains_phrase(parsed.folded, fk) or fk in parsed.folded) for k in rule.keywords):
            spoken_raw = rule.spoken_template or (matched_prod.scripts[0] if matched_prod and matched_prod.scripts else SAFE_FALLBACK_SPOKEN)
            chat_raw = rule.chat_template or (f"@{username} dạ shop đã hỗ trợ thông tin trên live ạ!" if spec.is_vietnamese else f"@{username} check the live screen for details!")
            spoken_norm = normalize_vi(spoken_raw) if spec.is_vietnamese else strip_markup(spoken_raw).strip()
            out_check = validate_outgoing_reply(spoken_norm + "\n" + chat_raw)
            if not out_check.is_clean:
                spoken_norm = normalize_vi(SAFE_FALLBACK_SPOKEN) if spec.is_vietnamese else "Please check the live basket for accurate details!"
                chat_raw = SAFE_FALLBACK_CHAT if spec.is_vietnamese else "Please check price & stock in the shopping bag!"

            pin_id = rule.auto_pin_product_id or (matched_prod.id if rule.priority == "P0" and matched_prod else None)
            clip = rule.video_clip_path if rule.reply_mode == ReplyMode.VIDEO_REPLY and rule.video_clip_path else None
            comment = UnifiedComment(
                id=f"cmt_{uuid.uuid4().hex[:8]}", stream_id=stream.id, platform=platform,
                username=username, content=raw_content, priority=rule.priority,
                matched_rule_name=rule.name, matched_product_id=pin_id or (matched_prod.id if matched_prod else None),
                reply_mode=rule.reply_mode, chat_reply=chat_raw, spoken_reply=spoken_norm,
                guardrails_verdict=out_check.verdict, latency_ms=max(1, int((time.perf_counter() - t0) * 1000)), created_at=now_ms,
            )
            return CommentRouteResult(
                comment=comment,
                video_reply_clip=clip,
                pin_product_id=pin_id,
                reply_banner_label=f"{'VIDEO REPLY' if clip else 'AI REPLY'} • @{username}",
            )

    # 4) Bình luận thông thường P2 -> lưu log & gợi ý nhẹ nếu nhắc sản phẩm
    chat_p2 = (
        (f"@{username} dạ sản phẩm vẫn đang còn hàng trong giỏ, mình bấm đặt ngay để áp voucher ạ!" if spec.is_vietnamese else f"@{username} item is in stock in the shopping bag, tap to claim voucher!")
        if matched_prod
        else ""
    )
    comment = UnifiedComment(
        id=f"cmt_{uuid.uuid4().hex[:8]}", stream_id=stream.id, platform=platform,
        username=username, content=raw_content, priority="P2",
        matched_rule_name="Tương tác thường", matched_product_id=matched_prod.id if matched_prod else None,
        reply_mode=ReplyMode.TEXT_ONLY, chat_reply=chat_p2, spoken_reply="",
        guardrails_verdict="PASS", latency_ms=max(1, int((time.perf_counter() - t0) * 1000)), created_at=now_ms,
    )
    return CommentRouteResult(comment=comment)
