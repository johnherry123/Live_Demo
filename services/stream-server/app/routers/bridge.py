"""Bridge API cho Chrome Extension 'Bystream Shopee Bridge' (đọc bình luận thật, gõ chat trả lời, bấm Ghim, lấy RTMP 1-Click)."""
from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..core.comment_pipeline import process_comment
from ..models import CommentIngestInput, LiveStreamPatchInput, PlatformType, StreamTargetInput

router = APIRouter(prefix="/api/bridge", tags=["bridge"])

BRIDGE_TARGET_ID = "tgt_bridge"
MAX_COMMENTS_PER_SYNC = 30


class BridgeComment(BaseModel):
    ext_id: str = Field(default="", max_length=120)
    username: str = Field(max_length=80)
    content: str = Field(max_length=600)


class BridgeSyncInput(BaseModel):
    stream_id: str
    platform: PlatformType = PlatformType.SHOPEE
    comments: list[BridgeComment] = Field(default_factory=list)
    viewers: int | None = Field(default=None, ge=0)
    extension_version: str = ""


class BridgeAckInput(BaseModel):
    stream_id: str
    action_id: str
    ok: bool
    detail: str = ""


class BridgeRtmpInput(BaseModel):
    stream_id: str
    rtmp_url: str
    stream_key: str = ""
    start: bool = False


@router.get("/info")
def bridge_info(request: Request) -> dict[str, object]:
    return {"token": request.app.state.settings.get_bridge_token()}


@router.post("/token/rotate")
def bridge_rotate(request: Request) -> dict[str, object]:
    return {"token": request.app.state.settings.rotate_bridge_token()}


@router.get("/streams")
def bridge_streams(request: Request) -> list[dict[str, object]]:
    db = request.app.state.db
    out: list[dict[str, object]] = []
    for s in db.list_streams():
        shop = db.get_shop(s.shop_id)
        out.append(
            {"id": s.id, "name": s.name, "region": s.region, "status": s.status.value, "shop_name": shop.shop_name if shop else ""}
        )
    return out


@router.post("/sync")
def bridge_sync(payload: BridgeSyncInput, request: Request) -> dict[str, object]:
    db = request.app.state.db
    sup = request.app.state.supervisor
    hub = request.app.state.bridge
    stream = db.get_stream(payload.stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Luồng live không tồn tại")

    accepted = 0
    for c in payload.comments[:MAX_COMMENTS_PER_SYNC]:
        user = c.username.strip()
        text = c.content.strip()
        if not user or not text or not hub.is_new(stream.id, c.ext_id):
            continue
        process_comment(
            db, sup,
            CommentIngestInput(stream_id=stream.id, platform=payload.platform, username=user, content=text),
            hub=hub,
        )
        accepted += 1

    if payload.viewers is not None:
        fresh = db.get_stream(stream.id)
        if fresh is not None:
            fresh.metrics.viewers = payload.viewers
            db.set_stream_runtime(fresh.id, fresh.status, metrics=fresh.metrics)

    hub.touch(stream.id, accepted, payload.extension_version)
    return {"accepted": accepted, "actions": hub.drain(stream.id, limit=2)}


@router.post("/ack")
def bridge_ack(payload: BridgeAckInput, request: Request) -> dict[str, bool]:
    request.app.state.bridge.ack(payload.stream_id, payload.action_id, payload.ok, payload.detail)
    return {"ok": True}


@router.get("/status")
def bridge_status(request: Request, stream_id: str) -> dict[str, object]:
    hub = request.app.state.bridge
    return {"stats": hub.stats(stream_id), "recent_acks": [a for a in hub.ack_log if a["stream_id"] == stream_id][:15]}


@router.post("/rtmp")
def bridge_rtmp(payload: BridgeRtmpInput, request: Request) -> dict[str, object]:
    db = request.app.state.db
    sup = request.app.state.supervisor
    stream = db.get_stream(payload.stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Luồng live không tồn tại")
    url = payload.rtmp_url.strip()
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("rtmp", "rtmps") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="RTMP URL không hợp lệ (cần rtmp:// hoặc rtmps://)")
    key = payload.stream_key.strip()
    has_inline_key = len([seg for seg in parsed.path.split("/") if seg]) >= 2 or bool(parsed.query)
    if not key and not has_inline_key:
        raise HTTPException(status_code=400, detail="Thiếu Stream Key")

    targets = [
        StreamTargetInput(
            id=t.id, platform=t.platform, label=t.label, rtmp_url=t.rtmp_url, stream_key=None, enabled=t.enabled
        )
        for t in stream.targets
        if t.id != BRIDGE_TARGET_ID
    ]
    targets.append(
        StreamTargetInput(
            id=BRIDGE_TARGET_ID, platform=PlatformType.SHOPEE, label="Shopee Live (Extension 1-Click)",
            rtmp_url=url, stream_key=key, enabled=True,
        )
    )
    db.patch_stream(stream.id, LiveStreamPatchInput(targets=targets))

    started = False
    if payload.start:
        sup.stop_stream(stream.id, manual=False)
        try:
            sup.start_stream(stream.id, dry_run=False)
            started = True
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "target_id": BRIDGE_TARGET_ID, "started": started}
