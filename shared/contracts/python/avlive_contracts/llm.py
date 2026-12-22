"""Đầu ra có cấu trúc của LLM (SRS Phụ lục C). Dữ liệu CHƯA tin cậy — phải qua OutputValidator (C#)."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .enums import FillerWavId, PriorityTier


class SalesReply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    priority: PriorityTier
    filler_wav_id: FillerWavId | None = None
    shopee_chat_reply: str = Field(max_length=140)
    pin_product_index: int | None = Field(default=None, ge=1)
    broll_asset_key: Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,64}$")] | None = None
    show_size_chart: bool
    spoken_tts_normalized: str = Field(max_length=600)
