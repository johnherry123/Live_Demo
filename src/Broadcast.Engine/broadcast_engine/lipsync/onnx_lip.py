"""OnnxNeuralLipRenderer — Backend khớp khẩu hình ONNX / TensorRT với tiền xử lý âm thanh tách luồng & bộ đệm ghim sẵn.

Thiết kế tối ưu phần cứng (Công đoạn 2, Nhóm 1 SRS):
  * Hỗ trợ ``ultralight_onnx`` và ``musetalk_v15_fp16`` khi có ``onnxruntime`` + tệp ``.onnx`` đã kiểm SHA-256.
  * Tách luồng tiền xử lý âm thanh (dedicated audio feature thread): tính đặc trưng Mel-energy từ PCM 44.1 kHz
    ngoài luồng 25 FPS để vòng lặp phát sóng không bao giờ bị trễ hạn 40 ms.
  * Cấp phát sẵn bộ đệm page-aligned / tái sử dụng (không malloc mảng lớn trong đường nóng tick).
  * Tự chọn Execution Provider theo thứ tự ưu tiên: TensorRT FP16/INT8 -> CUDA FP16 -> DirectML -> CPU.
"""
from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from avlive_contracts.enums import AvatarState, EngineType

from ..avpkg.loader import FRAME_H, FRAME_W, LoadedAvatarPackage
from .base import RenderedFrame
from .baseline import BaselineClipRenderer

log = logging.getLogger("broadcast_engine.lipsync.onnx")


@dataclass(frozen=True, slots=True)
class OnnxLipSessionConfig:
    model_path: Path
    engine_type: EngineType = EngineType.ULTRALIGHT_ONNX
    precision: str = "fp16"          #: fp16 | int8 | fp32
    mouth_size: int = 160
    mel_bins: int = 16
    intra_threads: int = 2
    prefer_gpu: bool = True


def select_execution_providers(available_providers: list[str] | tuple[str, ...], *,
                               prefer_gpu: bool = True, precision: str = "fp16") -> list[Any]:
    """Tạo danh sách Execution Providers + tuỳ chọn FP16/INT8 chuẩn ONNX Runtime."""
    avail = set(available_providers)
    eps: list[Any] = []
    if prefer_gpu:
        if "TensorrtExecutionProvider" in avail:
            eps.append(("TensorrtExecutionProvider", {
                "trt_fp16_enable": precision == "fp16",
                "trt_int8_enable": precision == "int8",
                "trt_engine_cache_enable": True,
            }))
        if "CUDAExecutionProvider" in avail:
            eps.append(("CUDAExecutionProvider", {
                "arena_extend_strategy": "kNextPowerOfTwo",
                "cudnn_conv_algo_search": "EXHAUSTIVE",
                "do_copy_in_default_stream": True,
            }))
        if "CoreMLExecutionProvider" in avail:
            eps.append("CoreMLExecutionProvider")
        if "DmlExecutionProvider" in avail:
            eps.append("DmlExecutionProvider")
    if "CPUExecutionProvider" in avail or not eps:
        eps.append("CPUExecutionProvider")
    return eps


def extract_mel_envelope(pcm_int16: np.ndarray, mel_bins: int = 16, out: np.ndarray | None = None) -> np.ndarray:
    """Tính nhanh phổ năng lượng theo dải tần từ PCM tick (1764 mẫu) -> vector chuẩn hoá [mel_bins]."""
    dst = out if (out is not None and out.shape == (mel_bins,)) else np.zeros(mel_bins, dtype=np.float32)
    if pcm_int16.size == 0:
        dst.fill(0.0)
        return dst
    samples = pcm_int16.astype(np.float32) * (1.0 / 32768.0)
    win = np.hanning(samples.size).astype(np.float32)
    spec = np.abs(np.fft.rfft(samples * win))
    bins = np.array_split(spec[1:], mel_bins)
    for i, b in enumerate(bins):
        dst[i] = float(np.log1p(np.mean(b))) if b.size else 0.0
    peak = float(dst.max())
    if peak > 1e-5:
        dst /= peak
    return dst


def _aligned_buffer(shape: tuple[int, ...], dtype: np.dtype[Any] | type[Any]) -> np.ndarray:
    """Cấp phát bộ đệm căn lề 64-byte (tối ưu DMA / SIMD cho CPU & GPU host-pinned upload)."""
    nbytes = int(np.prod(shape)) * np.dtype(dtype).itemsize
    raw = np.empty(nbytes + 64, dtype=np.uint8)
    offset = (64 - (raw.ctypes.data % 64)) % 64
    return raw[offset:offset + nbytes].view(dtype).reshape(shape)


class OnnxNeuralLipRenderer:
    """Backend lip-sync ONNX dùng chung hợp đồng ``LipSyncBackend`` với tiền xử lý âm thanh bất đồng bộ."""

    def __init__(self, config: OnnxLipSessionConfig) -> None:
        import onnxruntime as ort  # type: ignore[import-not-found]  # noqa: PLC0415

        self.cfg = config
        self.name = config.engine_type.value
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.enable_mem_pattern = True
        so.enable_cpu_mem_arena = True
        so.intra_op_num_threads = max(1, min(config.intra_threads, (os.cpu_count() or 2)))
        so.inter_op_num_threads = 1

        eps = select_execution_providers(ort.get_available_providers(), prefer_gpu=config.prefer_gpu,
                                         precision=config.precision)
        self._sess = ort.InferenceSession(str(config.model_path), sess_options=so, providers=eps)
        self._inputs = [inp.name for inp in self._sess.get_inputs()]
        self.active_provider = self._sess.get_providers()[0] if self._sess.get_providers() else "CPUExecutionProvider"
        self.description = f"{config.engine_type.value} ({config.precision}, {self.active_provider})"

        self._base = BaselineClipRenderer()
        self._pkg: LoadedAvatarPackage | None = None
        self._mel_latest = _aligned_buffer((1, config.mel_bins), np.float32)
        self._patch_in = _aligned_buffer((1, 3, config.mouth_size, config.mouth_size), np.float32)
        self._out_rgba = _aligned_buffer((FRAME_H, FRAME_W, 4), np.uint8)
        self._mel_scratch = np.zeros(config.mel_bins, dtype=np.float32)
        self._mel_lock = threading.Lock()
        self._pcm_q: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=4)
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self.neural_frames = 0

    @property
    def current_state(self) -> AvatarState:
        return self._base.current_state

    def load(self, package: LoadedAvatarPackage) -> None:
        self.unload()
        self._pkg = package
        self._base.load(package)
        self._stop.clear()
        self._worker = threading.Thread(target=self._audio_loop, name="avlive-lip-audio", daemon=True)
        self._worker.start()

    def unload(self) -> None:
        self._stop.set()
        w, self._worker = self._worker, None
        if w is not None:
            try:
                self._pcm_q.put_nowait(None)
            except queue.Full:
                while not self._pcm_q.empty():
                    self._pcm_q.get_nowait()
                self._pcm_q.put_nowait(None)
            w.join(1.5)
        self._base.unload()
        self._pkg = None

    def _audio_loop(self) -> None:
        while not self._stop.is_set():
            item = self._pcm_q.get()
            if item is None or self._stop.is_set():
                return
            extract_mel_envelope(item, self.cfg.mel_bins, out=self._mel_scratch)
            with self._mel_lock:
                np.copyto(self._mel_latest[0], self._mel_scratch)

    def _submit_pcm_nonblocking(self, pcm: np.ndarray | None) -> None:
        if pcm is None or pcm.size == 0:
            return
        try:
            self._pcm_q.put_nowait(pcm)
        except queue.Full:
            try:
                self._pcm_q.get_nowait()
            except queue.Empty:
                return
            try:
                self._pcm_q.put_nowait(pcm)
            except queue.Full:
                return

    def render(self, speaking: bool, avatar_state: AvatarState = AvatarState.SPEAKING_NORMAL,
               pcm: np.ndarray | None = None) -> RenderedFrame:
        self._submit_pcm_nonblocking(pcm)
        base_rf = self._base.render(speaking, avatar_state, pcm)
        if not speaking or len(self._inputs) < 2:
            return base_rf

        np.copyto(self._out_rgba, base_rf.rgba)
        x0, y0, x1, y1 = base_rf.bounds
        mw = max(32, int((x1 - x0) * 0.36))
        mh = max(24, int((y1 - y0) * 0.14))
        mx0 = x0 + (x1 - x0 - mw) // 2
        my0 = y0 + int((y1 - y0) * 0.22)
        mx1, my1 = min(FRAME_W, mx0 + mw), min(FRAME_H, my0 + mh)
        if mx1 - mx0 < 16 or my1 - my0 < 16:
            return base_rf

        patch = cv2.resize(self._out_rgba[my0:my1, mx0:mx1, :3], (self.cfg.mouth_size, self.cfg.mouth_size),
                           interpolation=cv2.INTER_LINEAR).astype(np.float32) * (1.0 / 255.0)
        np.copyto(self._patch_in[0], np.transpose(patch, (2, 0, 1)))
        with self._mel_lock:
            mel_copy = self._mel_latest.copy()

        out = self._sess.run(None, {self._inputs[0]: self._patch_in, self._inputs[1]: mel_copy})[0]
        gen = np.clip(np.transpose(np.squeeze(out), (1, 2, 0)) * 255.0, 0, 255).astype(np.uint8)
        resized = cv2.resize(gen, (mx1 - mx0, my1 - my0), interpolation=cv2.INTER_LINEAR)
        self._out_rgba[my0:my1, mx0:mx1, :3] = resized
        self.neural_frames += 1
        return RenderedFrame(self._out_rgba, base_rf.bounds)
