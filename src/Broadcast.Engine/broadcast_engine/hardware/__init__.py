"""Công cụ dò phần cứng GPU/CUDA/cuDNN/TensorRT/ONNX/NVENC và đề xuất cấu hình chạy tối ưu."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .probe import HardwareReport, probe_hardware, recommend_mode

__all__ = ["HardwareReport", "probe_hardware", "recommend_mode"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import probe  # noqa: PLC0415
        return getattr(probe, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
