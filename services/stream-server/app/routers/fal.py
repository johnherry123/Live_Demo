"""fal.ai: cấu hình API Key, ước tính chi phí, tạo/theo dõi job sinh video MC người thật."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..core.fal_client import FAL_MODELS, FalError
from ..core.settings_store import mask_secret
from ..db import REPO_ROOT

router = APIRouter(prefix="/api/fal", tags=["fal"])


class FalKeyInput(BaseModel):
    api_key: str = Field(default="", max_length=300)


class FalEstimateInput(BaseModel):
    model: str
    script: str
    voice_id: str
    speed_pct: int = Field(default=100, ge=75, le=130)
    region: str = "VN"


class FalJobInput(FalEstimateInput):
    image_path: str
    prompt: str = ""
    label: str = ""
    max_cost_usd: float = Field(default=5.0, gt=0, le=100)


def _allowed_media_path(request: Request, raw: str) -> str:
    p = Path(raw).resolve()
    roots = [(REPO_ROOT / "assets").resolve(), request.app.state.supervisor.uploads_dir.resolve()]
    if not any(p.is_relative_to(r) for r in roots) or not p.is_file():
        raise HTTPException(status_code=400, detail="Ảnh MC phải chọn từ thư viện media")
    return str(p)


@router.get("/config")
def fal_config(request: Request) -> dict[str, object]:
    key = request.app.state.settings.get_fal_key()
    return {
        "configured": bool(key),
        "masked_key": mask_secret(key),
        "models": [
            {"key": m.key, "label": m.label, "usd_per_sec": m.usd_per_sec, "min_sec": m.min_sec, "note": m.note}
            for m in FAL_MODELS.values()
        ],
    }


@router.put("/config")
def fal_save_key(payload: FalKeyInput, request: Request) -> dict[str, object]:
    request.app.state.settings.set_fal_key(payload.api_key)
    key = request.app.state.settings.get_fal_key()
    return {"configured": bool(key), "masked_key": mask_secret(key)}


@router.post("/estimate")
def fal_estimate(payload: FalEstimateInput, request: Request) -> dict[str, object]:
    try:
        return request.app.state.fal.estimate(
            model_key=payload.model, script=payload.script, voice_id=payload.voice_id,
            speed_pct=payload.speed_pct, region=payload.region,
        )
    except FalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs")
def fal_create_job(payload: FalJobInput, request: Request) -> dict[str, object]:
    image = _allowed_media_path(request, payload.image_path)
    try:
        return request.app.state.fal.create_job(
            model_key=payload.model, image_path=image, script=payload.script, voice_id=payload.voice_id,
            speed_pct=payload.speed_pct, region=payload.region, prompt=payload.prompt,
            max_cost_usd=payload.max_cost_usd, label=payload.label,
        )
    except FalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
def fal_list_jobs(request: Request) -> list[dict[str, object]]:
    return request.app.state.fal.list_jobs()
