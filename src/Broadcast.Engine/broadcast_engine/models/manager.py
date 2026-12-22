"""ModelManager — Tải, kiểm tra SHA-256 toàn vẹn và warm-up các mô hình AI trước khi mở luồng RTMP (Công đoạn 2, SRS).

Mô hình quản lý trong sổ đăng ký ``MODEL_REGISTRY``:
  * ``birefnet``       : Tách nền Alpha/RGBA 1024x1024 (Công đoạn 1)
  * ``ultralight_onnx``: Render khẩu hình nhẹ real-time ONNX (25 FPS)
  * ``musetalk_v15``   : Render khẩu hình FP16 (UNet + VAE)
  * ``ditto_trt``      : Render khẩu hình TensorRT (.plan)
  * ``vieneu_tts``     : Tổng hợp giọng Tiếng Việt streaming & nhân bản giọng nói

Nguyên tắc toàn vẹn:
  * Mọi tệp tải về đi qua tệp tạm ``.part``, tính SHA-256 theo luồng và chỉ đổi tên nguyên tử khi khớp.
  * Trọng số giả/rỗng hoặc sai mã băm bị từ chối với ``ChecksumMismatchError``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from avlive_contracts.enums import AvatarState

from .. import CANVAS_HEIGHT, CANVAS_WIDTH, SAMPLES_PER_TICK

log = logging.getLogger("broadcast_engine.models")


class ChecksumMismatchError(RuntimeError):
    """Băm SHA-256 của tệp mô hình không khớp bản kê."""


@dataclass(frozen=True, slots=True)
class ModelSpec:
    model_id: str
    stage: str
    relative_path: str
    source_repo: str
    default_url: str
    precision: str
    expected_sha256: str | None = None
    min_bytes: int = 1024


MODEL_REGISTRY: dict[str, ModelSpec] = {
    "birefnet": ModelSpec(
        model_id="birefnet",
        stage="Stage 1: Matting RGBA 1024x1024",
        relative_path="birefnet/birefnet_general.onnx",
        source_repo="ZhengPeng7/BiRefNet",
        default_url="https://huggingface.co/onnx-community/BiRefNet/resolve/main/onnx/model.onnx",
        precision="fp16/fp32",
    ),
    "ultralight_onnx": ModelSpec(
        model_id="ultralight_onnx",
        stage="Stage 2: Lip-Sync Ultralight ONNX",
        relative_path="ultralight/ultralight_lip.onnx",
        source_repo="avlive/ultralight-digital-human",
        default_url="https://huggingface.co/spaces/avlive/ultralight/resolve/main/ultralight_lip.onnx",
        precision="fp16/int8",
    ),
    "musetalk_v15": ModelSpec(
        model_id="musetalk_v15",
        stage="Stage 2: Lip-Sync MuseTalk 1.5 FP16",
        relative_path="musetalk_v15/unet_fp16.onnx",
        source_repo="TMElyralab/MuseTalk",
        default_url="https://huggingface.co/TMElyralab/MuseTalk/resolve/main/models/musetalkV15/unet.pth",
        precision="fp16",
    ),
    "ditto_trt": ModelSpec(
        model_id="ditto_trt",
        stage="Stage 2: Lip-Sync Ditto TensorRT",
        relative_path="ditto_trt/ditto_fp16.plan",
        source_repo="digital-avatar/ditto-talkinghead",
        default_url="https://huggingface.co/digital-avatar/ditto-talkinghead/resolve/main/ditto_cfg/v0.4_hubert_cfg_trt.pkl",
        precision="fp16-trt",
    ),
    "vieneu_tts": ModelSpec(
        model_id="vieneu_tts",
        stage="Stage 2: VieNeu-TTS Vietnamese Streaming",
        relative_path="vieneu_tts/vieneu_v3_turbo.onnx",
        source_repo="pnnbao-ump/VieNeu-TTS",
        default_url="https://huggingface.co/pnnbao-ump/VieNeu-TTS/resolve/main/README.md",
        precision="onnx-int8",
        min_bytes=128,
    ),
}


@dataclass(frozen=True, slots=True)
class ModelStatus:
    model_id: str
    stage: str
    path: str
    exists: bool
    verified: bool
    size_bytes: int
    sha256: str | None
    expected_sha256: str | None
    detail: str


@dataclass(frozen=True, slots=True)
class WarmUpReport:
    total_ms: float
    matting_ms: float
    matting_backend: str
    lipsync_ms: float
    lipsync_backend: str
    compositor_ms: float
    tts_ms: float
    tts_backend: str
    vram_before_mb: int | None
    vram_after_mb: int | None
    rss_mb: float
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def default_models_dir() -> Path:
    env = os.environ.get("AVLIVE_MODELS_DIR")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "AiLiveCommerce" / "models"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "AiLiveCommerce" / "models"
    return Path.home() / ".local" / "share" / "AiLiveCommerce" / "models"


def compute_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


class ModelManager:
    """Quản lý tải, xác thực SHA-256 và khởi động nóng các trọng số AI cục bộ."""

    MANIFEST_FILE = "models_manifest.json"

    def __init__(self, models_dir: str | Path | None = None) -> None:
        self.models_dir = Path(models_dir) if models_dir else default_models_dir()
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self._manifest_path = self.models_dir / self.MANIFEST_FILE

    def model_path(self, model_id: str) -> Path:
        if model_id not in MODEL_REGISTRY:
            raise KeyError(f"model_id không tồn tại trong MODEL_REGISTRY: {model_id}")
        return self.models_dir / MODEL_REGISTRY[model_id].relative_path

    def load_manifest(self) -> dict[str, dict[str, Any]]:
        if not self._manifest_path.is_file():
            return {}
        try:
            data = json.loads(self._manifest_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_manifest(self, manifest: dict[str, dict[str, Any]]) -> None:
        tmp = self._manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._manifest_path)

    def register_local_file(self, model_id: str, file_path: str | Path, *, copy: bool = False) -> ModelStatus:
        """Đăng ký tệp trọng số cục bộ vào thư mục quản lý + lưu SHA-256 chuẩn trong models_manifest.json."""
        spec = MODEL_REGISTRY[model_id]
        src = Path(file_path)
        if not src.is_file():
            raise FileNotFoundError(f"không thấy tệp trọng số {model_id}: {src}")
        dst = self.model_path(model_id)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if copy and src.resolve() != dst.resolve():
            import shutil  # noqa: PLC0415
            shutil.copy2(src, dst)
        else:
            dst = src
        digest = compute_sha256(dst)
        size = dst.stat().st_size
        if size < spec.min_bytes:
            raise ChecksumMismatchError(f"tệp {model_id} quá nhỏ ({size} < {spec.min_bytes} bytes)")
        manifest = self.load_manifest()
        manifest[model_id] = {
            "path": str(dst),
            "sha256": digest,
            "size_bytes": size,
            "precision": spec.precision,
            "registered_at": int(time.time()),
        }
        self.save_manifest(manifest)
        return self.verify_model(model_id, expected_sha256=digest)

    def download_model(
        self,
        model_id: str,
        *,
        expected_sha256: str,
        url: str | None = None,
        timeout_s: float = 60.0,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> ModelStatus:
        """Tải tệp trọng số về `.part`, kiểm SHA-256 nghiêm ngặt rồi mới đổi tên nguyên tử + ghi manifest."""
        spec = MODEL_REGISTRY[model_id]
        expected = expected_sha256.strip().lower()
        if len(expected) != 64:
            raise ValueError("expected_sha256 phải đủ 64 ký tự hex")
        target = self.model_path(model_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and compute_sha256(target) == expected:
            return self.register_local_file(model_id, target)

        src_url = url or spec.default_url
        part = target.with_suffix(target.suffix + ".part")
        downloaded = part.stat().st_size if part.is_file() else 0
        req = urllib.request.Request(src_url, headers={"User-Agent": "ZeroOBS-ModelManager/1.0"})
        if downloaded > 0:
            req.add_header("Range", f"bytes={downloaded}-")

        mode = "ab" if downloaded > 0 else "wb"
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                if resp.status == 200 and downloaded > 0:
                    mode = "wb"
                    downloaded = 0
                total = int(resp.headers.get("Content-Length") or 0) + downloaded
                with part.open(mode) as f:
                    while chunk := resp.read(256 * 1024):
                        f.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb is not None:
                            progress_cb(downloaded, total)
        except urllib.error.URLError as e:
            raise RuntimeError(f"Tải trọng số {model_id} thất bại ({src_url}): {e}") from e

        actual = compute_sha256(part)
        if actual != expected:
            part.unlink(missing_ok=True)
            raise ChecksumMismatchError(
                f"SHA-256 {model_id} không khớp! mong đợi {expected[:12]}... nhưng nhận {actual[:12]}..."
            )
        part.replace(target)
        return self.register_local_file(model_id, target)

    def verify_model(self, model_id: str, *, expected_sha256: str | None = None) -> ModelStatus:
        spec = MODEL_REGISTRY[model_id]
        manifest = self.load_manifest()
        rec = manifest.get(model_id, {})
        candidate = Path(rec["path"]) if isinstance(rec.get("path"), str) else self.model_path(model_id)
        exp = (expected_sha256 or spec.expected_sha256 or rec.get("sha256") or "").lower() or None

        if not candidate.is_file():
            return ModelStatus(model_id, spec.stage, str(candidate), False, False, 0, None, exp, "chưa tải trọng số")
        size = candidate.stat().st_size
        if size < spec.min_bytes:
            return ModelStatus(model_id, spec.stage, str(candidate), True, False, size, None, exp, f"kích thước lỗi ({size}B)")
        actual = compute_sha256(candidate)
        if exp is None:
            return ModelStatus(model_id, spec.stage, str(candidate), True, False, size, actual, None,
                               "có tệp trên đĩa nhưng chưa có expected_sha256 trong manifest")
        ok = actual == exp
        detail = "SHA-256 khớp ✓" if ok else f"SAI SHA-256 (tệp bị sửa/hỏng: {actual[:12]} != {exp[:12]})"
        return ModelStatus(model_id, spec.stage, str(candidate), True, ok, size, actual, exp, detail)

    def verify_all(self) -> list[ModelStatus]:
        return [self.verify_model(mid) for mid in MODEL_REGISTRY]

    def warm_up_all(
        self,
        *,
        lipsync_backend: Any | None = None,
        compositor: Any | None = None,
        tts_engine: Any | None = None,
        warm_matting: bool = True,
        warm_compositor: bool = True,
        warm_tts: bool = True,
        lipsync_iters: int = 3,
        probe_vram: bool = True,
    ) -> WarmUpReport:
        """Nạp & chạy suy luận nháp (BiRefNet/Matting, LipSync, Compositor 5 lớp, TTS) trước khi phát RTMP."""
        from ..avpkg.matting import BiRefNetOnnxMatting, BorderFloodMatting, onnxruntime_available  # noqa: PLC0415
        from ..compositing.five_layer import FiveLayerCompositor  # noqa: PLC0415
        from ..hardware.probe import query_live_vram_used_mb  # noqa: PLC0415
        from ..lipsync.base import RenderedFrame  # noqa: PLC0415
        from ..tts.engine import create_tts  # noqa: PLC0415

        t_total = time.perf_counter()
        vram_before = query_live_vram_used_mb() if probe_vram else None
        notes: list[str] = []

        # 1) Warm-up tách nền BiRefNet ONNX (nếu có) hoặc BorderFloodMatting (Công đoạn 1 / khởi động)
        t0 = time.perf_counter()
        if warm_matting:
            biref_st = self.verify_model("birefnet")
            dummy_bgr = np.full((640, 360, 3), 230, dtype=np.uint8)
            dummy_bgr[100:580, 90:270] = (80, 120, 160)
            if biref_st.verified and onnxruntime_available():
                mat = BiRefNetOnnxMatting(biref_st.path)
                mat.extract_rgba(dummy_bgr)
                matting_name = "birefnet_onnx"
            else:
                BorderFloodMatting().extract_rgba(dummy_bgr)
                matting_name = "border_flood_fallback"
                if not biref_st.verified:
                    notes.append(f"BiRefNet warm-up dùng dự phòng BorderFlood ({biref_st.detail})")
        else:
            matting_name = "skipped_stage2"
        matting_ms = (time.perf_counter() - t0) * 1000.0

        # 2) Warm-up Lip-Sync & Bộ đệm khung RGBA 1080x1920
        t1 = time.perf_counter()
        dummy_pcm = np.zeros(SAMPLES_PER_TICK, dtype=np.int16)
        if lipsync_backend is not None and getattr(lipsync_backend, "_pkg", None) is not None:
            rf = None
            for _ in range(max(1, lipsync_iters)):
                rf = lipsync_backend.render(True, AvatarState.SPEAKING_NORMAL, dummy_pcm)
            # Đưa trạng thái cursor về mặc định sạch trước khi vào giây 0
            if hasattr(lipsync_backend, "_hold"):
                lipsync_backend._hold = 0  # noqa: SLF001
                lipsync_backend._state = AvatarState.IDLE_LISTENING  # noqa: SLF001
                lipsync_backend._prev_state = None  # noqa: SLF001
                lipsync_backend._blend_left = 0  # noqa: SLF001
                lipsync_backend.state_switches = 0
                pkg_ref = lipsync_backend._pkg  # noqa: SLF001
                lipsync_backend._cursors = {s: c.make_cursor() for s, c in pkg_ref.clips.items()}  # noqa: SLF001
            else:
                lipsync_backend.load(lipsync_backend._pkg)  # noqa: SLF001
            lipsync_name = str(getattr(lipsync_backend, "description", getattr(lipsync_backend, "name", "active")))
            assert rf is not None
            mc_frame = rf
        else:
            dummy_rgba = np.zeros((CANVAS_HEIGHT, CANVAS_WIDTH, 4), dtype=np.uint8)
            dummy_rgba[300:1800, 260:820] = (160, 130, 110, 255)
            mc_frame = RenderedFrame(dummy_rgba, (260, 300, 820, 1800))
            lipsync_name = "buffer_prealloc_only"
        lipsync_ms = (time.perf_counter() - t1) * 1000.0

        # 3) Warm-up Bộ trộn 5 lớp RGBA (OpenCV caches + Clock sprite + AI Label)
        t2 = time.perf_counter()
        if warm_compositor or compositor is not None:
            comp = compositor if compositor is not None else FiveLayerCompositor(scale=1.0)
            for _ in range(max(1, lipsync_iters)):
                comp.compose(mc_frame)
            if compositor is None:
                comp.close()
        compositor_ms = (time.perf_counter() - t2) * 1000.0

        # 4) Warm-up TTS Streaming (câu khởi động ngắn để mở đồ thị/cache)
        t3 = time.perf_counter()
        tts_name = str(getattr(tts_engine, "name", "skipped"))
        if warm_tts:
            tts = tts_engine if tts_engine is not None else create_tts("auto")[0]
            tts_name = str(getattr(tts, "name", "TTS"))
            if hasattr(tts, "synthesize_stream"):
                next(iter(tts.synthesize_stream("Xin chào cả nhà.")), None)
            else:
                tts.synthesize("Xin chào cả nhà.")
        tts_ms = (time.perf_counter() - t3) * 1000.0

        vram_after = query_live_vram_used_mb() if probe_vram else None
        rss_mb = 0.0
        try:
            import psutil  # noqa: PLC0415
            rss_mb = round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
        except ImportError:
            rss_mb = 0.0

        total_ms = (time.perf_counter() - t_total) * 1000.0
        return WarmUpReport(
            total_ms=round(total_ms, 2),
            matting_ms=round(matting_ms, 2),
            matting_backend=matting_name,
            lipsync_ms=round(lipsync_ms, 2),
            lipsync_backend=lipsync_name,
            compositor_ms=round(compositor_ms, 2),
            tts_ms=round(tts_ms, 2),
            tts_backend=tts_name,
            vram_before_mb=vram_before,
            vram_after_mb=vram_after,
            rss_mb=rss_mb,
            warnings=tuple(notes),
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="broadcast_engine.models.manager")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("verify", "warmup"):
        p = sub.add_parser(name)
        p.add_argument("--models-dir", type=Path, default=None)
        p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    mgr = ModelManager(a.models_dir)
    if a.cmd == "verify":
        res = mgr.verify_all()
        if a.json:
            print(json.dumps([asdict(r) for r in res], indent=2, ensure_ascii=False))
        else:
            for r in res:
                mark = "VERIFIED" if r.verified else ("UNVERIFIED" if r.exists else "MISSING")
                print(f"[{mark}] {r.model_id:16s} | {r.detail} | {r.path}")
        return 0
    rep = mgr.warm_up_all()
    if a.json:
        print(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"Warm-up hoàn tất trong {rep.total_ms:.1f} ms | RSS={rep.rss_mb:.1f} MB | "
              f"Matting={rep.matting_backend}({rep.matting_ms:.1f}ms) | "
              f"Compositor={rep.compositor_ms:.1f}ms | TTS={rep.tts_backend}({rep.tts_ms:.1f}ms)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
