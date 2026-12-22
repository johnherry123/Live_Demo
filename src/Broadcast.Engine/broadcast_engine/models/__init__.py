"""Quản lý trọng số AI cục bộ: tải, kiểm tra SHA-256 và khởi động nóng (warm-up) trước khi phát RTMP."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .manager import (
        ChecksumMismatchError,
        MODEL_REGISTRY,
        ModelManager,
        ModelSpec,
        ModelStatus,
        WarmUpReport,
        default_models_dir,
    )

__all__ = [
    "ChecksumMismatchError",
    "MODEL_REGISTRY",
    "ModelManager",
    "ModelSpec",
    "ModelStatus",
    "WarmUpReport",
    "default_models_dir",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import manager  # noqa: PLC0415
        return getattr(manager, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
