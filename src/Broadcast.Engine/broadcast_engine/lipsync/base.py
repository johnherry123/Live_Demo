"""Giao diện backend lip-sync. Backend thần kinh thật (MuseTalk/Ditto/Ultralight) CHƯA có trong môi trường
này; ``BaselineClipRenderer`` (baseline.py) chỉ chọn & phát clip, KHÔNG làm khớp môi."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np
from avlive_contracts.enums import AvatarState, EngineType

from ..avpkg.loader import LoadedAvatarPackage


@dataclass(frozen=True, slots=True)
class RenderedFrame:
    """Khung MC RGBA 1080x1920 (view, KHÔNG sở hữu bộ nhớ) + hộp bao vùng có alpha (x0,y0,x1,y1)."""

    rgba: np.ndarray
    bounds: tuple[int, int, int, int]


@runtime_checkable
class LipSyncBackend(Protocol):
    name: str
    description: str

    def load(self, package: LoadedAvatarPackage) -> None: ...

    def render(self, speaking: bool, avatar_state: AvatarState, pcm: np.ndarray | None = None) -> RenderedFrame:
        """Gọi mỗi tick (25 fps) từ thread tick. ``pcm``: 1764 mẫu của tick này (backend thần kinh dùng)."""
        ...

    def unload(self) -> None: ...


@dataclass(frozen=True, slots=True)
class BackendProbe:
    engine: EngineType
    available: bool
    reason: str
