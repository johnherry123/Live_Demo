"""Kiểm thử HardwareProber, ModelManager (SHA-256 + warm-up) và OnnxNeuralLipRenderer helpers."""
from __future__ import annotations

import functools
import hashlib
import http.server
import socketserver
import threading
from pathlib import Path

import numpy as np
import pytest
from avlive_contracts.enums import AvatarState, EngineType

import helpers
from broadcast_engine.avpkg import build_avpkg, load_avpkg
from broadcast_engine.hardware.probe import probe_hardware, recommend_mode
from broadcast_engine.lipsync.baseline import BaselineClipRenderer
from broadcast_engine.lipsync.onnx_lip import _aligned_buffer, extract_mel_envelope, select_execution_providers
from broadcast_engine.lipsync.registry import available_engines, probe_engines
from broadcast_engine.models.manager import ChecksumMismatchError, ModelManager


def test_hardware_probe_and_recommendation_matrix() -> None:
    rep = probe_hardware()
    assert rep.cpu_logical >= 1
    assert rep.ram_total_mb > 0
    assert rep.recommended_video_profile in ("gpu", "cpu")
    assert rep.recommended_runtime_mode.startswith(("gpu_", "cpu_"))

    eng_12g, mode_12g, vp_12g, _ = recommend_mode(
        nvidia_gpu_name="RTX 4070", vram_free_mb=12200,
        cuda_available=True, tensorrt_available=True, onnxruntime_available=True,
        onnxruntime_providers=("TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"),
        nvenc_available=True,
    )
    assert eng_12g == EngineType.MUSETALK_V15_FP16 and mode_12g == "gpu_musetalk_fp16" and vp_12g == "gpu"

    eng_8g, mode_8g, _, _ = recommend_mode(
        nvidia_gpu_name="RTX 4060", vram_free_mb=7800,
        cuda_available=True, tensorrt_available=True, onnxruntime_available=True,
        onnxruntime_providers=("TensorrtExecutionProvider", "CPUExecutionProvider"),
        nvenc_available=True,
    )
    assert eng_8g == EngineType.DITTO_TRT and mode_8g == "gpu_ditto_trt"

    eng_4g, mode_4g, _, _ = recommend_mode(
        nvidia_gpu_name="GTX 1650", vram_free_mb=3800,
        cuda_available=True, tensorrt_available=False, onnxruntime_available=True,
        onnxruntime_providers=("CUDAExecutionProvider", "CPUExecutionProvider"),
        nvenc_available=True,
    )
    assert eng_4g == EngineType.ULTRALIGHT_ONNX and mode_4g == "gpu_ultralight_onnx"

    eng_cpu, mode_cpu, vp_cpu, _ = recommend_mode(
        nvidia_gpu_name=None, vram_free_mb=None,
        cuda_available=False, tensorrt_available=False, onnxruntime_available=False,
        onnxruntime_providers=(), nvenc_available=False,
    )
    assert eng_cpu == EngineType.ULTRALIGHT_ONNX and mode_cpu == "cpu_baseline_libx264" and vp_cpu == "cpu"

    eng_mac, mode_mac, vp_mac, _ = recommend_mode(
        nvidia_gpu_name=None, vram_free_mb=None,
        cuda_available=False, tensorrt_available=False, onnxruntime_available=True,
        onnxruntime_providers=("CoreMLExecutionProvider", "CPUExecutionProvider"),
        nvenc_available=False, videotoolbox_available=True,
    )
    assert eng_mac == EngineType.ULTRALIGHT_ONNX and mode_mac == "mac_coreml_videotoolbox" and vp_mac == "gpu"


def test_model_manager_download_verifies_sha256_and_detects_tamper(tmp_path: Path) -> None:
    srv_dir = tmp_path / "srv"
    srv_dir.mkdir()
    payload = b"AVLIVE_ONNX_TEST_WEIGHT_" * 200
    (srv_dir / "ultralight.onnx").write_bytes(payload)
    good_sha = hashlib.sha256(payload).hexdigest()

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(srv_dir))
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler) as httpd:
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            mgr = ModelManager(tmp_path / "models")
            url = f"http://127.0.0.1:{port}/ultralight.onnx"

            # Sai SHA-256 phải từ chối và xoá .part
            with pytest.raises(ChecksumMismatchError):
                mgr.download_model("ultralight_onnx", expected_sha256="0" * 64, url=url)
            assert not mgr.model_path("ultralight_onnx").with_suffix(".onnx.part").exists()

            # Đúng SHA-256 phải tải thành công & xác thực pass
            st = mgr.download_model("ultralight_onnx", expected_sha256=good_sha, url=url)
            assert st.verified and st.sha256 == good_sha and st.size_bytes == len(payload)

            # Sửa 1 byte trên đĩa -> verify_model phát hiện hỏng tức thì
            p = Path(st.path)
            corrupted = bytearray(p.read_bytes())
            corrupted[-1] ^= 0xFF
            p.write_bytes(bytes(corrupted))
            st_bad = mgr.verify_model("ultralight_onnx")
            assert not st_bad.verified and "SAI SHA-256" in st_bad.detail
        finally:
            httpd.shutdown()


def test_model_manager_warmup_primes_all_stages_cleanly(tmp_path: Path) -> None:
    frames = np.zeros((50, 1920, 1080, 4), dtype=np.uint8)
    frames[:, 300:1800, 260:820] = (170, 140, 120, 255)
    out = tmp_path / "warm.avpkg"
    build_avpkg(out, helpers.SHOP, "av_warm_v1", helpers.FACE_HASH,
                {AvatarState.IDLE_LISTENING: frames, AvatarState.SPEAKING_NORMAL: frames},
                np.zeros(2400, np.int16))
    with load_avpkg(out, helpers.SHOP) as pkg:
        renderer = BaselineClipRenderer()
        renderer.load(pkg)
        rep = ModelManager(tmp_path / "models").warm_up_all(lipsync_backend=renderer)
        assert rep.total_ms > 0
        assert rep.compositor_ms >= 0 and rep.tts_ms >= 0 and rep.matting_ms >= 0
        assert renderer.state_switches == 0   # cursor reset sạch sau warm-up


def test_onnx_helpers_alignment_mel_and_provider_priority() -> None:
    eps = select_execution_providers(["CPUExecutionProvider", "CUDAExecutionProvider", "TensorrtExecutionProvider"],
                                     prefer_gpu=True, precision="fp16")
    assert eps[0][0] == "TensorrtExecutionProvider" and eps[0][1]["trt_fp16_enable"] is True
    assert eps[1][0] == "CUDAExecutionProvider" and eps[-1] == "CPUExecutionProvider"

    buf = _aligned_buffer((1, 16), np.float32)
    assert buf.ctypes.data % 64 == 0 and buf.shape == (1, 16)

    pcm = (np.sin(np.arange(1764) * 0.08) * 12000).astype(np.int16)
    mel = extract_mel_envelope(pcm, mel_bins=16)
    assert mel.shape == (16,) and mel.dtype == np.float32 and 0.99 <= float(mel.max()) <= 1.01

    probes = probe_engines()
    assert len(probes) == len(list(EngineType))
    assert isinstance(available_engines(), list)
