"""Registry backend lip-sync theo EngineType. Chỉ báo khả dụng những gì THẬT SỰ nạp & chạy được."""
from __future__ import annotations

import importlib.util
import logging
import sys

from avlive_contracts.enums import EngineType

from ..models.manager import ModelManager
from .base import BackendProbe, LipSyncBackend
from .baseline import BaselineClipRenderer
from .onnx_lip import OnnxLipSessionConfig, OnnxNeuralLipRenderer

log = logging.getLogger("broadcast_engine.lipsync")

BASELINE_GPU_NAME = "CPU baseline clip renderer (no neural lip-sync)"

_ENGINE_TO_MODEL_ID = {
    EngineType.MUSETALK_V15_FP16: "musetalk_v15",
    EngineType.DITTO_TRT: "ditto_trt",
    EngineType.ULTRALIGHT_ONNX: "ultralight_onnx",
}


def _onnx_runtime_available() -> bool:
    return importlib.util.find_spec("onnxruntime") is not None


def probe_engines(models_dir: str | None = None) -> list[BackendProbe]:
    """Kiểm định thực tế khả năng nạp backend thần kinh (onnxruntime + tệp mô hình đã kiểm SHA-256)."""
    ort_ok = _onnx_runtime_available()
    mgr = ModelManager(models_dir)
    probes: list[BackendProbe] = []
    for eng in EngineType:
        mid = _ENGINE_TO_MODEL_ID[eng]
        if eng == EngineType.DITTO_TRT:
            trt_ok = importlib.util.find_spec("tensorrt") is not None
            st = mgr.verify_model(mid)
            ok = trt_ok and st.verified
            reason = "" if ok else f"Ditto TensorRT chưa sẵn sàng (tensorrt={trt_ok}, weight={st.detail})"
            probes.append(BackendProbe(eng, ok, reason))
            continue

        st = mgr.verify_model(mid)
        if ort_ok and st.verified:
            probes.append(BackendProbe(eng, True, ""))
        else:
            missing: list[str] = []
            if not ort_ok:
                missing.append("chưa cài onnxruntime")
            if not st.verified:
                missing.append(f"trọng số {mid}: {st.detail}")
            probes.append(BackendProbe(eng, False, "; ".join(missing) + " -> dùng BaselineClipRenderer"))
    return probes


def available_engines(models_dir: str | None = None) -> list[EngineType]:
    return [p.engine for p in probe_engines(models_dir) if p.available]


def create_backend(mode: str, requested: EngineType | None = None, *,
                   models_dir: str | None = None) -> tuple[LipSyncBackend, str]:
    """``mode``: 'auto' | 'baseline'. Tự kích hoạt ``OnnxNeuralLipRenderer`` khi có onnxruntime + trọng số hợp lệ."""
    mode = mode.lower()
    if mode not in ("auto", "baseline"):
        raise ValueError(f"--lipsync không hợp lệ: {mode}")

    if mode == "auto" and requested in (EngineType.ULTRALIGHT_ONNX, EngineType.MUSETALK_V15_FP16):
        probes = {p.engine: p for p in probe_engines(models_dir)}
        if probes.get(requested, BackendProbe(requested, False, "")).available:
            mgr = ModelManager(models_dir)
            st = mgr.verify_model(_ENGINE_TO_MODEL_ID[requested])
            renderer = OnnxNeuralLipRenderer(OnnxLipSessionConfig(model_path=__import__("pathlib").Path(st.path), engine_type=requested))
            return renderer, renderer.description

    backend = BaselineClipRenderer()
    if requested is not None and requested not in available_engines(models_dir):
        msg = (f"CẢNH BÁO: engine lip-sync '{requested.value}' không khả dụng; dùng {BASELINE_GPU_NAME} "
               f"(không khớp môi thần kinh)")
        print(msg, file=sys.stderr, flush=True)
        log.warning(msg)
    return backend, BASELINE_GPU_NAME
