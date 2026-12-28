"""Pipeline xử lý 1 bình luận: phân loại -> lưu -> cập nhật số liệu -> ghim -> phát giọng/clip trả lời (kèm Cutaway cận sản phẩm).

Dùng chung cho API giả lập (/api/comments/ingest) và Chrome Extension Bridge (/api/bridge/sync).
"""
from __future__ import annotations

from pathlib import Path

from ..db import Database
from ..models import CommentIngestInput, LiveStreamChannel, ProductItem, UnifiedComment
from .bridge_hub import BridgeHub
from .comment_hub import CommentRouteResult, route_comment
from .scheduler import StreamSupervisor


def pick_cutaway_media(stream: LiveStreamChannel, products: list[ProductItem], product_id: str | None) -> str:
    """Chế độ video_hybrid: khi AI đọc trả lời riêng cho khách, cắt sang B-roll/ảnh cận sản phẩm để che hoàn toàn lệch khẩu hình MC."""
    if stream.ai_host.mode != "video_hybrid" or not product_id:
        return ""
    prod = next((p for p in products if p.id == product_id), None)
    if prod is None:
        return ""
    for cand in (prod.broll_video_path, prod.image_path):
        if cand and Path(cand).is_file():
            return cand
    return ""


def process_comment(
    db: Database,
    sup: StreamSupervisor,
    payload: CommentIngestInput,
    *,
    hub: BridgeHub | None = None,
) -> tuple[UnifiedComment, LiveStreamChannel]:
    """Xử lý bình luận. Nếu truyền hub => nguồn là Extension thật: sinh hành động chat/ghim vào outbox (chỉ P0/P1, tránh spam P2)."""
    stream = db.get_stream(payload.stream_id)
    if stream is None:
        raise KeyError(payload.stream_id)

    products = db.list_products(stream.shop_id)
    rules = db.list_reply_rules(stream.shop_id)
    shop = db.get_shop(stream.shop_id)
    res: CommentRouteResult = route_comment(stream, payload.platform, payload.username, payload.content, products, rules)
    saved = db.add_comment(res.comment)

    stream.metrics.comments += 1
    if res.comment.priority == "P0":
        stream.metrics.orders += 1
        matched_p = next((p for p in products if p.id == res.comment.matched_product_id), None)
        if matched_p:
            stream.metrics.revenue_vnd += matched_p.price_vnd
    db.set_stream_runtime(stream.id, stream.status, metrics=stream.metrics)

    if res.pin_product_id:
        db.pin_product_for_stream(stream.id, res.pin_product_id)
        sup.emit_event(stream.id, {"type": "pin_changed", "stream_id": stream.id, "product_id": res.pin_product_id})

    passed = res.comment.guardrails_verdict == "PASS"
    w = sup.get_worker(stream.id)
    if w is not None and passed:
        if res.video_reply_clip:
            w.trigger_override("video_reply", res.video_reply_clip, res.reply_banner_label, duration_sec=8)
        if res.comment.spoken_reply:
            w.enqueue_speech(
                res.comment.spoken_reply,
                res.reply_banner_label or f"AI • @{payload.username}",
                stream.ai_host.voice_id,
                stream.ai_host.voice_speed_pct,
                region=stream.region,
                cutaway_path=pick_cutaway_media(stream, products, res.comment.matched_product_id or res.pin_product_id),
            )

    if hub is not None and passed and shop is not None:
        prio = res.comment.priority
        if shop.auto_reply_enabled and prio in ("P0", "P1") and res.comment.chat_reply:
            hub.push_chat(stream.id, payload.username, res.comment.chat_reply, prio)
        if shop.auto_pin_enabled and res.pin_product_id:
            prod = next((p for p in products if p.id == res.pin_product_id), None)
            if prod is not None:
                hub.push_pin(stream.id, prod.id, prod.pin_index, prod.name)

    sup.emit_event(stream.id, {"type": "comment", "stream_id": stream.id, "comment": saved.model_dump()})
    return saved, stream
