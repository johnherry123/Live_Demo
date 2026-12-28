from __future__ import annotations

import uuid
from pathlib import Path
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from ..core.regions import REGIONS, VOICE_CATALOG
from ..db import REPO_ROOT

router = APIRouter(prefix="/api/media", tags=["media"])


@router.get("/regions")
def list_regions_and_voices() -> dict[str, object]:
    return {
        "regions": [
            {
                "code": spec.code,
                "label": spec.label,
                "currency": spec.currency,
                "symbol": spec.symbol,
                "decimals": spec.decimals,
                "tz_offset_hours": spec.tz_offset_hours,
                "shopee_portal_url": spec.shopee_portal_url,
                "default_voice": spec.default_voice,
            }
            for spec in REGIONS.values()
        ],
        "voices": VOICE_CATALOG,
    }

_ALLOWED_EXT = {".mp4", ".mov", ".webm", ".mkv", ".png", ".jpg", ".jpeg", ".webp", ".wav", ".mp3", ".m4a"}


@router.get("/library")
def list_media_library(request: Request) -> list[dict[str, object]]:
    uploads_dir: Path = request.app.state.supervisor.uploads_dir
    assets_dir = REPO_ROOT / "assets"
    items: list[dict[str, object]] = []

    for root_label, base in (("upload", uploads_dir), ("sample", assets_dir)):
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in _ALLOWED_EXT:
                continue
            ext = p.suffix.lower()
            kind = "video" if ext in (".mp4", ".mov", ".webm", ".mkv") else ("audio" if ext in (".wav", ".mp3", ".m4a") else "image")
            items.append({
                "name": p.name,
                "source": root_label,
                "kind": kind,
                "path": str(p),
                "size_kb": round(p.stat().st_size / 1024, 1),
            })
    return items


@router.post("/upload")
async def upload_media(request: Request, file: UploadFile = File(...)) -> dict[str, object]:
    ext = Path(file.filename or "file").suffix.lower()
    if ext not in _ALLOWED_EXT:
        raise HTTPException(status_code=400, detail=f"Định dạng {ext} chưa hỗ trợ. Hỗ trợ: mp4, png, jpg, wav, mp3")
    uploads_dir: Path = request.app.state.supervisor.uploads_dir
    uploads_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in Path(file.filename or "clip").stem)[:40]
    target = uploads_dir / f"{safe_stem}_{uuid.uuid4().hex[:6]}{ext}"
    total_bytes = 0
    try:
        with target.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                out.write(chunk)
                total_bytes += len(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    kind = "video" if ext in (".mp4", ".mov", ".webm", ".mkv") else ("audio" if ext in (".wav", ".mp3", ".m4a") else "image")
    return {"name": target.name, "kind": kind, "path": str(target), "size_kb": round(total_bytes / 1024, 1)}


@router.get("/file")
def read_media_file(path: str, request: Request) -> FileResponse:
    p = Path(path).resolve()
    allowed_roots = [
        (REPO_ROOT / "assets").resolve(),
        request.app.state.supervisor.uploads_dir.resolve(),
        request.app.state.supervisor.tts_cache_dir.resolve(),
    ]
    if not any(p.is_relative_to(r) for r in allowed_roots) or not p.is_file():
        raise HTTPException(status_code=404, detail="Tệp media không tồn tại")
    return FileResponse(path=str(p))
