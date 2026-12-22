"""Kiểm tra phần cứng & môi trường máy trạm cho Broadcast.Engine (Công đoạn 2, Nhóm 1 SRS).

Tự động thăm dò thực tế (KHÔNG đoán hay giả mạo):
  * GPU / Driver NVIDIA (nvidia-smi) & VRAM khả dụng (MB)
  * CUDA Toolkit (nvcc / torch.version.cuda), cuDNN, TensorRT (tensorrt / nvinfer DLL)
  * ONNX Runtime Execution Providers (TensorRT / CUDA / DirectML / CPU)
  * FFmpeg hardware encoder `h264_nvenc` (thăm dò mở codec thật) vs `libx264`
  * VieNeu-TTS & MediaPipe availability + RAM/CPU máy trạm

Chạy kiểm tra nhanh:
    python -m broadcast_engine.hardware.probe [--json]
"""
from __future__ import annotations

import argparse
import ctypes
import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from avlive_contracts.enums import EngineType

from ..output.profile import probe_nvenc, probe_videotoolbox


@dataclass(frozen=True, slots=True)
class HardwareReport:
    cpu_logical: int
    ram_total_mb: int
    ram_available_mb: int
    display_adapters: tuple[str, ...]
    nvidia_gpu_name: str | None
    nvidia_driver_version: str | None
    vram_total_mb: int | None
    vram_free_mb: int | None
    compute_capability: str | None
    cuda_available: bool
    cuda_version: str | None
    cudnn_version: str | None
    tensorrt_available: bool
    tensorrt_version: str | None
    onnxruntime_available: bool
    onnxruntime_version: str | None
    onnxruntime_providers: tuple[str, ...]
    nvenc_available: bool
    nvenc_reason: str
    videotoolbox_available: bool
    videotoolbox_reason: str
    vieneu_available: bool
    vieneu_reason: str
    recommended_engine: str
    recommended_runtime_mode: str
    recommended_video_profile: str
    recommendation_reason: str
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _memory_mb() -> tuple[int, int]:
    try:
        import psutil  # noqa: PLC0415

        vm = psutil.virtual_memory()
        return int(vm.total // (1024 * 1024)), int(vm.available // (1024 * 1024))
    except ImportError:
        if sys.platform == "win32":
            class _MemStat(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]
            st = _MemStat(dwLength=ctypes.sizeof(_MemStat))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
                return int(st.ullTotalPhys // (1024 * 1024)), int(st.ullAvailPhys // (1024 * 1024))
        return 0, 0


def _display_adapters() -> tuple[str, ...]:
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["system_profiler", "SPDisplaysDataType", "-json"],
                text=True, timeout=6, stderr=subprocess.DEVNULL,
            )
            data = json.loads(out)
            items = data.get("SPDisplaysDataType", [])
            names = [str(it.get("sppci_model") or it.get("_name") or "").strip() for it in items]
            return tuple(n for n in names if n)
        except (OSError, subprocess.SubprocessError, ValueError):
            return ()
    if sys.platform != "win32":
        return ()
    ps = shutil.which("powershell")
    if not ps:
        return ()
    try:
        out = subprocess.check_output(
            [ps, "-NoProfile", "-Command",
             "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"],
            text=True, timeout=6, stderr=subprocess.DEVNULL,
        )
        return tuple(line.strip() for line in out.splitlines() if line.strip())
    except (OSError, subprocess.SubprocessError):
        return ()


def _probe_nvidia_smi() -> tuple[str | None, str | None, int | None, int | None, str | None]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None, None, None, None, None
    try:
        out = subprocess.check_output(
            [exe, "--query-gpu=name,driver_version,memory.total,memory.free,compute_cap",
             "--format=csv,noheader,nounits"],
            text=True, timeout=5, stderr=subprocess.DEVNULL,
        )
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        if not lines:
            return None, None, None, None, None
        parts = [p.strip() for p in lines[0].split(",")]
        if len(parts) < 5:
            return None, None, None, None, None
        tot = int(float(parts[2])) if parts[2].replace(".", "", 1).isdigit() else None
        free = int(float(parts[3])) if parts[3].replace(".", "", 1).isdigit() else None
        return parts[0], parts[1], tot, free, parts[4]
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None, None, None, None


def query_live_vram_used_mb() -> int | None:
    """Đọc VRAM đang sử dụng (MB) từ nvidia-smi nếu có GPU NVIDIA; trả None nếu chạy CPU/iGPU."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.check_output(
            [exe, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True, timeout=3, stderr=subprocess.DEVNULL,
        )
        first = out.splitlines()[0].strip()
        return int(float(first))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def _probe_cuda_cudnn_trt() -> tuple[bool, str | None, str | None, bool, str | None]:
    cuda_avail = False
    cuda_ver: str | None = None
    cudnn_ver: str | None = None
    trt_avail = False
    trt_ver: str | None = None

    if importlib.util.find_spec("torch") is not None:
        torch = importlib.import_module("torch")
        cuda_avail = bool(getattr(getattr(torch, "cuda", None), "is_available", lambda: False)())
        v = getattr(getattr(torch, "version", None), "cuda", None)
        if v:
            cuda_ver = str(v)
        cudnn = getattr(getattr(torch, "backends", None), "cudnn", None)
        if cudnn and getattr(cudnn, "is_available", lambda: False)():
            cv = cudnn.version()
            if cv:
                cudnn_ver = str(cv)

    if cuda_ver is None:
        nvcc = shutil.which("nvcc")
        if nvcc:
            try:
                txt = subprocess.check_output([nvcc, "--version"], text=True, timeout=4, stderr=subprocess.DEVNULL)
                m = re.search(r"release\s+(\d+\.\d+)", txt)
                if m:
                    cuda_ver = m.group(1)
            except (OSError, subprocess.SubprocessError):
                cuda_ver = None

    if importlib.util.find_spec("tensorrt") is not None:
        trt = importlib.import_module("tensorrt")
        trt_avail = True
        trt_ver = str(getattr(trt, "__version__", "installed"))

    return cuda_avail, cuda_ver, cudnn_ver, trt_avail, trt_ver


def _probe_onnxruntime() -> tuple[bool, str | None, tuple[str, ...]]:
    if importlib.util.find_spec("onnxruntime") is None:
        return False, None, ()
    ort = importlib.import_module("onnxruntime")
    ver = str(getattr(ort, "__version__", "installed"))
    providers = tuple(str(p) for p in ort.get_available_providers())
    return True, ver, providers


def recommend_mode(
    *,
    nvidia_gpu_name: str | None,
    vram_free_mb: int | None,
    cuda_available: bool,
    tensorrt_available: bool,
    onnxruntime_available: bool,
    onnxruntime_providers: tuple[str, ...],
    nvenc_available: bool,
    videotoolbox_available: bool = False,
) -> tuple[EngineType, str, str, str]:
    """Đề xuất xác định chế độ chạy tối ưu theo phần cứng đo được (MuseTalk FP16 / Ditto TRT / Ultralight ONNX / CoreML / VideoToolbox / CPU)."""
    has_gpu_ep = any(p in onnxruntime_providers for p in ("TensorrtExecutionProvider", "CUDAExecutionProvider"))
    if nvidia_gpu_name and (cuda_available or has_gpu_ep):
        free = vram_free_mb or 0
        vid_prof = "gpu" if nvenc_available else "cpu"
        if free >= 10_000:
            return (
                EngineType.MUSETALK_V15_FP16,
                "gpu_musetalk_fp16",
                vid_prof,
                f"GPU {nvidia_gpu_name} có {free} MB VRAM trống >= 10 GB: tối ưu chạy MuseTalk 1.5 FP16 + {vid_prof}.",
            )
        if free >= 6_000 and (tensorrt_available or "TensorrtExecutionProvider" in onnxruntime_providers):
            return (
                EngineType.DITTO_TRT,
                "gpu_ditto_trt",
                vid_prof,
                f"GPU {nvidia_gpu_name} có {free} MB VRAM trống + TensorRT: đề xuất Ditto TensorRT FP16 + {vid_prof}.",
            )
        return (
            EngineType.ULTRALIGHT_ONNX,
            "gpu_ultralight_onnx",
            vid_prof,
            f"GPU {nvidia_gpu_name} ({free} MB VRAM trống): đề xuất Ultralight ONNX nhẹ VRAM + {vid_prof}.",
        )

    if videotoolbox_available:
        coreml_ok = onnxruntime_available and "CoreMLExecutionProvider" in onnxruntime_providers
        return (
            EngineType.ULTRALIGHT_ONNX,
            "mac_coreml_videotoolbox" if coreml_ok else "mac_videotoolbox_hw",
            "gpu",
            "macOS Apple VideoToolbox khả dụng: mã hoá phần cứng h264_videotoolbox"
            + (" + CoreML ONNX." if coreml_ok else " + lip-sync CPU/clip."),
        )

    if onnxruntime_available:
        return (
            EngineType.ULTRALIGHT_ONNX,
            "cpu_onnx_ultralight",
            "cpu",
            "Không phát hiện GPU NVIDIA CUDA; đề xuất Ultralight ONNX (CPUExecutionProvider) + libx264 CPU.",
        )

    return (
        EngineType.ULTRALIGHT_ONNX,
        "cpu_baseline_libx264",
        "cpu",
        "Không có GPU NVIDIA/CUDA/NVENC và chưa cài ONNX Runtime; ép chạy CPU (BaselineClipRenderer + libx264).",
    )


def probe_hardware() -> HardwareReport:
    from ..tts.vieneu import VieNeuTtsEngine  # noqa: PLC0415

    cpu = os.cpu_count() or 1
    ram_tot, ram_avail = _memory_mb()
    adapters = _display_adapters()
    nv_name, nv_drv, vram_tot, vram_free, cc = _probe_nvidia_smi()
    cuda_ok, cuda_ver, cudnn_ver, trt_ok, trt_ver = _probe_cuda_cudnn_trt()
    ort_ok, ort_ver, ort_eps = _probe_onnxruntime()
    nvenc_ok, nvenc_why = probe_nvenc()
    vt_ok, vt_why = probe_videotoolbox()
    vn_ok, vn_why = VieNeuTtsEngine.is_available()

    rec_eng, rec_mode, rec_vid, rec_reason = recommend_mode(
        nvidia_gpu_name=nv_name,
        vram_free_mb=vram_free,
        cuda_available=cuda_ok,
        tensorrt_available=trt_ok,
        onnxruntime_available=ort_ok,
        onnxruntime_providers=ort_eps,
        nvenc_available=nvenc_ok,
        videotoolbox_available=vt_ok,
    )

    warnings: list[str] = []
    if nv_name is None and not vt_ok:
        warnings.append(f"Không có GPU NVIDIA rời (adapter hiện tại: {', '.join(adapters) or 'không rõ'}).")
    if sys.platform != "darwin" and not nvenc_ok:
        warnings.append(f"h264_nvenc không khả dụng: {nvenc_why}")
    elif sys.platform == "darwin" and not vt_ok:
        warnings.append(f"h264_videotoolbox không khả dụng: {vt_why}")
    if sys.platform != "darwin" and not cuda_ok:
        warnings.append("CUDA / PyTorch GPU không khả dụng.")
    if sys.platform != "darwin" and not trt_ok:
        warnings.append("TensorRT chưa được cài đặt.")
    if not ort_ok:
        warnings.append("ONNX Runtime chưa được cài đặt (pip install onnxruntime / onnxruntime-gpu).")
    if not vn_ok:
        warnings.append(f"VieNeu-TTS chưa khả dụng: {vn_why}")

    return HardwareReport(
        cpu_logical=cpu,
        ram_total_mb=ram_tot,
        ram_available_mb=ram_avail,
        display_adapters=adapters,
        nvidia_gpu_name=nv_name,
        nvidia_driver_version=nv_drv,
        vram_total_mb=vram_tot,
        vram_free_mb=vram_free,
        compute_capability=cc,
        cuda_available=cuda_ok,
        cuda_version=cuda_ver,
        cudnn_version=cudnn_ver,
        tensorrt_available=trt_ok,
        tensorrt_version=trt_ver,
        onnxruntime_available=ort_ok,
        onnxruntime_version=ort_ver,
        onnxruntime_providers=ort_eps,
        nvenc_available=nvenc_ok,
        nvenc_reason=nvenc_why,
        videotoolbox_available=vt_ok,
        videotoolbox_reason=vt_why,
        vieneu_available=vn_ok,
        vieneu_reason=vn_why,
        recommended_engine=rec_eng.value,
        recommended_runtime_mode=rec_mode,
        recommended_video_profile=rec_vid,
        recommendation_reason=rec_reason,
        warnings=tuple(warnings),
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="broadcast_engine.hardware.probe")
    ap.add_argument("--json", action="store_true", help="Xuất JSON máy đọc")
    a = ap.parse_args(argv)
    rep = probe_hardware()
    if a.json:
        print(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"CPU: {rep.cpu_logical} luồng | RAM: {rep.ram_available_mb}/{rep.ram_total_mb} MB")
        print(f"GPU Adapters: {', '.join(rep.display_adapters) or 'None'}")
        print(f"NVIDIA GPU: {rep.nvidia_gpu_name or 'KHÔNG CÓ'} | Driver: {rep.nvidia_driver_version or '-'} | "
              f"VRAM trống: {rep.vram_free_mb if rep.vram_free_mb is not None else '-'} MB")
        print(f"CUDA: {rep.cuda_version or 'KHÔNG'} | cuDNN: {rep.cudnn_version or 'KHÔNG'} | "
              f"TensorRT: {rep.tensorrt_version or 'KHÔNG'} | ONNX Runtime: {rep.onnxruntime_version or 'CHƯA CÀI'} {rep.onnxruntime_providers}")
        print(f"FFmpeg h264_nvenc: {'KHẢ DỤNG' if rep.nvenc_available else 'KHÔNG'} ({rep.nvenc_reason or 'OK'})")
        print(f"ĐỀ XUẤT CHẾ ĐỘ: {rep.recommended_runtime_mode} (engine={rep.recommended_engine}, video={rep.recommended_video_profile})")
        print(f"Lý do: {rep.recommendation_reason}")
        for w in rep.warnings:
            print(f"  [!] {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
