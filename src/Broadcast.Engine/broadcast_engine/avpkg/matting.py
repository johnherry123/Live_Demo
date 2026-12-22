"""Tách nền Alpha/RGBA cho Công đoạn 1 (SRS FR-S1.3.2).

Hỗ trợ:
  * ``BiRefNetOnnxMatting``: gọi mô hình BiRefNet ONNX qua ``onnxruntime`` khi có tệp trọng số ``.onnx``.
  * ``BorderFloodMatting``: tách nền studio đồng nhất (flood-fill từ biên + làm mềm viền alpha), dùng khi
    chưa cài onnxruntime / chưa tải trọng số BiRefNet.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np


class MatteExtractor(Protocol):
    name: str
    def extract_rgba(self, frame_bgr: np.ndarray) -> np.ndarray: ...


def onnxruntime_available() -> bool:
    return importlib.util.find_spec("onnxruntime") is not None


class BiRefNetOnnxMatting:
    """Adapter BiRefNet ONNX (1024x1024 NCHW -> mask alpha [0..255])."""

    name = "birefnet"

    def __init__(self, model_path: str | Path, input_size: int = 1024) -> None:
        if not onnxruntime_available():
            raise RuntimeError("thiếu gói 'onnxruntime' để chạy BiRefNet ONNX")
        p = Path(model_path)
        if not p.is_file():
            raise FileNotFoundError(f"không thấy mô hình BiRefNet ONNX: {p}")
        import onnxruntime as ort  # type: ignore[import-not-found]  # noqa: PLC0415

        providers = ["CUDAExecutionProvider", "CoreMLExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
        avail = set(ort.get_available_providers())
        self._sess = ort.InferenceSession(str(p), providers=[pr for pr in providers if pr in avail])
        self._in_name = self._sess.get_inputs()[0].name
        self._size = input_size
        self._mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        self._std = np.array([0.229, 0.224, 0.225], dtype=np.float32)

    def extract_rgba(self, frame_bgr: np.ndarray) -> np.ndarray:
        h, w = frame_bgr.shape[:2]
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        inp = cv2.resize(rgb, (self._size, self._size), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
        inp = (inp - self._mean) / self._std
        blob = np.transpose(inp, (2, 0, 1))[None, ...]
        out = self._sess.run(None, {self._in_name: blob})[0]
        mask = np.squeeze(out)
        if mask.min() < 0.0 or mask.max() > 1.0:
            mask = 1.0 / (1.0 + np.exp(-np.clip(mask, -30.0, 30.0)))
        alpha = np.clip(cv2.resize(mask.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR) * 255.0, 0, 255).astype(np.uint8)
        rgba = np.empty((h, w, 4), dtype=np.uint8)
        rgba[..., :3] = rgb
        rgba[..., 3] = alpha
        return rgba


class BorderFloodMatting:
    """Tách nền từ khung studio phẳng/đều màu theo vùng biên (không phải Chroma Key phông xanh)."""

    name = "birefnet"  # nhãn tương thích schema matting_model khi đóng gói test ngoại tuyến

    def __init__(self, tolerance: int = 16, feather_px: int = 3) -> None:
        self.tolerance = tolerance
        self.feather_px = max(1, feather_px | 1)

    def extract_rgba(self, frame_bgr: np.ndarray) -> np.ndarray:
        h, w = frame_bgr.shape[:2]
        mask = np.zeros((h + 2, w + 2), dtype=np.uint8)
        work = frame_bgr.copy()
        tol = (self.tolerance, self.tolerance, self.tolerance)
        flags = 4 | (255 << 8) | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE
        for seed in ((0, 0), (w - 1, 0), (0, h // 2), (w - 1, h // 2)):
            cv2.floodFill(work, mask, seed, (0, 0, 0), tol, tol, flags)
        fg = (mask[1:-1, 1:-1] == 0).astype(np.uint8) * 255
        if self.feather_px > 1:
            fg = cv2.GaussianBlur(fg, (self.feather_px, self.feather_px), 0)
        rgba = np.empty((h, w, 4), dtype=np.uint8)
        cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGBA, dst=rgba)
        rgba[..., 3] = fg
        return rgba
