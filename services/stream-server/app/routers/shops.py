from __future__ import annotations

import socket
import time
from urllib.parse import urlparse
from fastapi import APIRouter, HTTPException, Request

from ..core.comment_pipeline import process_comment
from ..models import (
    CommentIngestInput,
    ShopConnection,
    ShopCreateInput,
    ShopUpdateInput,
    UnifiedComment,
    VideoReplyRule,
)

router = APIRouter(tags=["shops_and_comments"])


# ------------------------------------------------------------------ SHOPS
@router.get("/api/shops", response_model=list[ShopConnection])
def list_shops(request: Request) -> list[ShopConnection]:
    return request.app.state.db.list_shops()


@router.post("/api/shops", response_model=ShopConnection)
def create_shop(payload: ShopCreateInput, request: Request) -> ShopConnection:
    if not payload.shop_name.strip():
        raise HTTPException(status_code=400, detail="Hãy nhập tên gian hàng")
    return request.app.state.db.create_shop(payload)


@router.patch("/api/shops/{shop_id}", response_model=ShopConnection)
def update_shop(shop_id: str, payload: ShopUpdateInput, request: Request) -> ShopConnection:
    s = request.app.state.db.update_shop(shop_id, payload)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy gian hàng")
    return s


@router.delete("/api/shops/{shop_id}")
def delete_shop(shop_id: str, request: Request) -> dict[str, bool]:
    ok = request.app.state.db.delete_shop(shop_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy gian hàng")
    return {"deleted": True}


@router.post("/api/shops/{shop_id}/probe-proxy")
def probe_proxy(shop_id: str, request: Request) -> dict[str, object]:
    s = request.app.state.db.get_shop(shop_id)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy gian hàng")
    if not s.proxy_uri.strip():
        return {"ok": True, "status": "direct", "summary": "Kết nối trực tiếp (Direct)"}
    raw = s.proxy_uri if "://" in s.proxy_uri else f"http://{s.proxy_uri}"
    parsed = urlparse(raw)
    if not parsed.hostname or not parsed.port:
        return {"ok": False, "status": "error", "summary": "URI Proxy không hợp lệ"}
    t0 = time.perf_counter()
    try:
        with socket.create_connection((parsed.hostname, parsed.port), timeout=4.0):
            ms = int((time.perf_counter() - t0) * 1000)
        return {"ok": True, "status": "ok", "summary": f"Proxy OK • {ms}ms"}
    except OSError as exc:
        return {"ok": False, "status": "error", "summary": f"Không nối được Proxy ({exc.__class__.__name__})"}


# ------------------------------------------------------------------ REPLY RULES
@router.get("/api/reply-rules", response_model=list[VideoReplyRule])
def list_reply_rules(request: Request, shop_id: str | None = None) -> list[VideoReplyRule]:
    return request.app.state.db.list_reply_rules(shop_id)


@router.post("/api/reply-rules", response_model=VideoReplyRule)
def upsert_reply_rule(payload: VideoReplyRule, request: Request) -> VideoReplyRule:
    return request.app.state.db.upsert_reply_rule(payload)


@router.delete("/api/reply-rules/{rule_id}")
def delete_reply_rule(rule_id: str, request: Request) -> dict[str, bool]:
    ok = request.app.state.db.delete_reply_rule(rule_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy quy tắc")
    return {"deleted": True}


# ------------------------------------------------------------------ UNIFIED COMMENTS
@router.get("/api/comments", response_model=list[UnifiedComment])
def list_comments(request: Request, stream_id: str | None = None, limit: int = 80) -> list[UnifiedComment]:
    return request.app.state.db.list_comments(stream_id, limit)


@router.post("/api/comments/ingest", response_model=UnifiedComment)
def ingest_comment(payload: CommentIngestInput, request: Request) -> UnifiedComment:
    db = request.app.state.db
    sup = request.app.state.supervisor
    try:
        saved, _ = process_comment(db, sup, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Luồng live không tồn tại") from exc
    return saved