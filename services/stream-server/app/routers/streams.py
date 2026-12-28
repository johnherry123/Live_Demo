from __future__ import annotations

import asyncio
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from ..core.rtmp_runner import test_rtmp_reachability
from ..models import (
    DirectorWhisperInput,
    LiveStreamChannel,
    LiveStreamCreateInput,
    LiveStreamPatchInput,
)

router = APIRouter(prefix="/api/streams", tags=["streams"])


class RtmpTestInput(BaseModel):
    rtmp_url: str
    stream_key: str = ""


@router.post("/test-rtmp")
def test_rtmp(payload: RtmpTestInput) -> dict[str, object]:
    return test_rtmp_reachability(payload.rtmp_url, payload.stream_key)


@router.get("", response_model=list[LiveStreamChannel])
def list_streams(request: Request) -> list[LiveStreamChannel]:
    return request.app.state.db.list_streams()


@router.post("", response_model=LiveStreamChannel)
def create_stream(payload: LiveStreamCreateInput, request: Request) -> LiveStreamChannel:
    db = request.app.state.db
    if not db.get_shop(payload.shop_id):
        raise HTTPException(status_code=404, detail="Shop không tồn tại")
    return db.create_stream(payload)


@router.get("/{stream_id}", response_model=LiveStreamChannel)
def get_stream(stream_id: str, request: Request) -> LiveStreamChannel:
    s = request.app.state.db.get_stream(stream_id)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")
    return s


@router.patch("/{stream_id}", response_model=LiveStreamChannel)
def patch_stream(stream_id: str, payload: LiveStreamPatchInput, request: Request) -> LiveStreamChannel:
    s = request.app.state.db.patch_stream(stream_id, payload)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")
    request.app.state.supervisor.emit_event(stream_id, {"type": "stream_updated", "stream": s.model_dump()})
    return s


@router.delete("/{stream_id}")
def delete_stream(stream_id: str, request: Request) -> dict[str, bool]:
    request.app.state.supervisor.stop_stream(stream_id, manual=True)
    ok = request.app.state.db.delete_stream(stream_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")
    return {"deleted": True}


@router.post("/{stream_id}/start", response_model=LiveStreamChannel)
def start_stream(stream_id: str, request: Request, dry_run: bool | None = None) -> LiveStreamChannel:
    try:
        return request.app.state.supervisor.start_stream(stream_id, dry_run=dry_run)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{stream_id}/stop", response_model=LiveStreamChannel)
def stop_stream(stream_id: str, request: Request) -> LiveStreamChannel:
    s = request.app.state.supervisor.stop_stream(stream_id, manual=True)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")
    return s


@router.post("/{stream_id}/scene/{scene_id}", response_model=LiveStreamChannel)
def switch_scene(stream_id: str, scene_id: str, request: Request) -> LiveStreamChannel:
    db = request.app.state.db
    sup = request.app.state.supervisor
    s = db.get_stream(stream_id)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")
    sc = next((x for x in s.scenes if x.id == scene_id), None)
    if not sc:
        raise HTTPException(status_code=404, detail="Không tìm thấy cảnh")
    updated = db.patch_stream(stream_id, LiveStreamPatchInput(active_scene_id=sc.id))
    if sc.auto_pin_product_id:
        db.pin_product_for_stream(stream_id, sc.auto_pin_product_id)
    updated = db.get_stream(stream_id)
    assert updated is not None
    sup.emit_event(stream_id, {"type": "scene_changed", "stream_id": stream_id, "scene_id": sc.id, "scene_name": sc.name})
    return updated


@router.post("/{stream_id}/pin/{product_id}", response_model=LiveStreamChannel)
def pin_product(stream_id: str, product_id: str, request: Request) -> LiveStreamChannel:
    db = request.app.state.db
    s = db.get_stream(stream_id)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")
    prod = db.get_product(product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="Không tìm thấy sản phẩm")
    db.pin_product_for_stream(stream_id, product_id)
    request.app.state.supervisor.emit_event(stream_id, {"type": "pin_changed", "stream_id": stream_id, "product_id": product_id})
    out = db.get_stream(stream_id)
    assert out is not None
    return out


@router.post("/{stream_id}/trigger-tvc")
def trigger_tvc(stream_id: str, request: Request) -> dict[str, str]:
    db = request.app.state.db
    sup = request.app.state.supervisor
    s = db.get_stream(stream_id)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")
    if not s.tvc.media_path:
        raise HTTPException(status_code=400, detail="Luồng chưa gắn file Video TVC")
    w = sup.get_worker(stream_id)
    if not w:
        raise HTTPException(status_code=400, detail="Hãy bấm Bắt đầu Live trước khi phát TVC")
    w.trigger_override("tvc", s.tvc.media_path, f"TVC • {s.tvc.title}", duration_sec=max(5, s.tvc.duration_sec))
    sup.emit_event(stream_id, {"type": "tvc_triggered", "stream_id": stream_id, "title": s.tvc.title})
    return {"status": "playing_tvc", "title": s.tvc.title}


@router.post("/{stream_id}/whisper")
def director_whisper(stream_id: str, payload: DirectorWhisperInput, request: Request) -> dict[str, str]:
    db = request.app.state.db
    sup = request.app.state.supervisor
    s = db.get_stream(stream_id)
    if not s:
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")
    if payload.pin_product_id:
        db.pin_product_for_stream(stream_id, payload.pin_product_id)
    w = sup.get_worker(stream_id)
    if w:
        w.enqueue_speech(payload.message, f"WHISPER • {payload.message[:36]}", s.ai_host.voice_id, s.ai_host.voice_speed_pct, region=s.region)
    sup.emit_event(stream_id, {"type": "whisper", "stream_id": stream_id, "message": payload.message})
    return {"status": "queued", "message": payload.message}


@router.get("/{stream_id}/snapshot.jpg")
def stream_snapshot(stream_id: str, request: Request) -> Response:
    _, jpg = request.app.state.supervisor.get_frame_jpeg(stream_id)
    if not jpg:
        raise HTTPException(status_code=404, detail="Chưa có khung hình cho luồng này")
    return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/{stream_id}/preview.mjpeg")
async def stream_mjpeg(stream_id: str, request: Request) -> StreamingResponse:
    sup = request.app.state.supervisor
    if not request.app.state.db.get_stream(stream_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy luồng live")

    async def _gen():
        last_seq = -1
        while True:
            if await request.is_disconnected():
                break
            seq, jpg = sup.get_frame_jpeg(stream_id)
            if jpg and seq != last_seq:
                last_seq = seq
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
            await asyncio.sleep(0.05)

    return StreamingResponse(_gen(), media_type="multipart/x-mixed-replace; boundary=frame")
