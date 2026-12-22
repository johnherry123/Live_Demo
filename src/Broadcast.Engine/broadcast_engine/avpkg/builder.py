"""Dựng gói ``.avpkg`` hợp lệ (frames .bin RGBA8_RAW, bboxes .npy, feather .npy, manifest + integrity sha256).

Dùng cho test và cho tool tạo gói từ video/khung hình có sẵn (``tools/engine_make_avpkg.py``).
Chỉ dựng gói engine ``ultralight_onnx`` (không cần vae_latents/motion_npz).
"""
from __future__ import annotations

import hashlib
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

import numpy as np
from avlive_contracts.enums import AvatarState, EngineType, LoopMode, MANIFEST_VERSION
from avlive_contracts.manifest import AvatarManifest

from ..audio.pcm_io import write_wav_file

FRAME_H = 1920
FRAME_W = 1080
FRAME_BYTES = FRAME_H * FRAME_W * 4

_STATE_DIR = {
    AvatarState.IDLE_LISTENING: "idle_listening",
    AvatarState.SPEAKING_NORMAL: "speaking_normal",
    AvatarState.POINTING_CTA: "pointing_cta",
}


@dataclass
class ClipSpec:
    """Mô tả một clip. ``frames``: mảng [N,1920,1080,4] uint8 HOẶC iterable các khung [1920,1080,4]."""

    frames: np.ndarray | Iterable[np.ndarray]
    frame_count: int | None = None           # bắt buộc nếu ``frames`` là iterable/generator
    loop_mode: LoopMode = LoopMode.PING_PONG
    crossfade_frames: int | None = None
    bboxes: np.ndarray | None = None         # [N,4] int32 (x0,y0,x1,y1) vùng mặt/miệng
    feather_mask: np.ndarray | None = None   # [N,h,w] hoặc [h,w] uint8


def _alpha_bbox(frame: np.ndarray, step: int = 8) -> tuple[int, int, int, int]:
    a = frame[::step, ::step, 3]
    ys, xs = np.nonzero(a)
    if ys.size == 0:
        return (0, 0, 0, 0)
    return (int(xs.min() * step), int(ys.min() * step),
            int(min(FRAME_W, (xs.max() + 1) * step)), int(min(FRAME_H, (ys.max() + 1) * step)))


def _default_feather(h: int = 64, w: int = 64) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.sqrt(((yy - (h - 1) / 2) / (h / 2)) ** 2 + ((xx - (w - 1) / 2) / (w / 2)) ** 2)
    return (np.clip((1.0 - r) / 0.4, 0.0, 1.0) * 255).astype(np.uint8)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def _write_clip(state_dir: Path, rel_dir: str, spec: ClipSpec) -> tuple[dict, dict[str, str]]:
    frames_rel = f"{rel_dir}/frames.bin"
    bbox_rel = f"{rel_dir}/bboxes.npy"
    feather_rel = f"{rel_dir}/feather_masks.npy"
    (state_dir / rel_dir).mkdir(parents=True, exist_ok=True)

    if isinstance(spec.frames, np.ndarray):
        if spec.frames.ndim != 4:
            raise ValueError("frames phải có shape [N,1920,1080,4]")
        n_expected = spec.frames.shape[0]
        it: Iterable[np.ndarray] = iter(spec.frames)
    else:
        if spec.frame_count is None:
            raise ValueError("frame_count bắt buộc khi frames là iterable")
        n_expected = spec.frame_count
        it = spec.frames

    hasher = hashlib.sha256()
    n = 0
    boxes: list[tuple[int, int, int, int]] = []
    with (state_dir / frames_rel).open("wb") as fh:
        for fr in it:
            if fr.shape != (FRAME_H, FRAME_W, 4) or fr.dtype != np.uint8:
                raise ValueError(f"khung {n}: cần uint8 [1920,1080,4], nhận {fr.dtype} {fr.shape}")
            buf = np.ascontiguousarray(fr)
            mv = memoryview(buf).cast("B")
            fh.write(mv)
            hasher.update(mv)
            if spec.bboxes is None:
                boxes.append(_alpha_bbox(buf))
            n += 1
    if n != n_expected:
        raise ValueError(f"số khung ghi ({n}) != frame_count ({n_expected})")

    bb = np.asarray(spec.bboxes if spec.bboxes is not None else boxes, dtype=np.int32).reshape(-1, 4)
    if bb.shape[0] != n:
        raise ValueError("bboxes phải có đúng N hàng")
    np.save(state_dir / bbox_rel, bb, allow_pickle=False)

    fm = spec.feather_mask if spec.feather_mask is not None else _default_feather()
    fm = np.asarray(fm, dtype=np.uint8)
    if fm.ndim == 2:
        fm = np.broadcast_to(fm, (n, *fm.shape)).copy()
    np.save(state_dir / feather_rel, fm, allow_pickle=False)

    clip = {"frames_bin": frames_rel, "frame_count": n, "loop_mode": spec.loop_mode.value,
            "bboxes_npy": bbox_rel, "feather_masks_npy": feather_rel}
    if spec.crossfade_frames is not None:
        clip["crossfade_frames"] = spec.crossfade_frames
    digests = {frames_rel: hasher.hexdigest(), bbox_rel: _sha256_file(state_dir / bbox_rel),
               feather_rel: _sha256_file(state_dir / feather_rel)}
    return clip, digests


def build_avpkg(
    out_dir: str | Path,
    shopee_uid: str,
    avatar_id: str,
    face_hash: str,
    clips: Mapping[AvatarState, np.ndarray | ClipSpec],
    voice_ref_wav: str | Path | np.ndarray,
    *,
    voice_ref_sample_rate: int = 24000,
    voice_speed_ratio: float = 1.0,
    supported_engines: tuple[EngineType, ...] = (EngineType.ULTRALIGHT_ONNX,),
    matting_model: str | None = None,
    facemesh_gate: dict[str, object] | None = None,
    overwrite: bool = False,
) -> Path:
    """Ghi gói ``.avpkg`` ra ``out_dir`` và trả về đường dẫn. Ném ValueError nếu dữ liệu sai hợp đồng."""
    out = Path(out_dir)
    if out.exists():
        if not overwrite:
            raise FileExistsError(f"{out} đã tồn tại")
        shutil.rmtree(out)
    for required in (AvatarState.IDLE_LISTENING, AvatarState.SPEAKING_NORMAL):
        if required not in clips:
            raise ValueError(f"thiếu clip bắt buộc {required.value}")
    out.mkdir(parents=True)
    try:
        states: dict[str, dict] = {}
        digests: dict[str, str] = {}
        for state, c in clips.items():
            spec = c if isinstance(c, ClipSpec) else ClipSpec(frames=c)
            clip, dg = _write_clip(out, f"states/{_STATE_DIR[state]}", spec)
            states[state.value] = clip
            digests.update(dg)

        ref_rel = "voice/reference.wav"
        (out / "voice").mkdir()
        if isinstance(voice_ref_wav, np.ndarray):
            write_wav_file(out / ref_rel, voice_ref_wav, voice_ref_sample_rate)
        else:
            shutil.copyfile(voice_ref_wav, out / ref_rel)
        digests[ref_rel] = _sha256_file(out / ref_rel)

        manifest_obj = {
            "manifest_version": MANIFEST_VERSION,
            "avatar_id": avatar_id,
            "bound_shop_id": shopee_uid,
            "face_hash": face_hash,
            "resolution": [FRAME_W, FRAME_H],
            "fps": 25,
            "compositing_mode": "RGBA_ALPHA_LAYER",
            "frame_encoding": "RGBA8_RAW",
            "supported_engines": [e.value for e in supported_engines],
            "states": states,
            "voice_profile": {"engine": "vieneu_tts_v3_onnx", "reference_wav": ref_rel,
                              "speed_ratio": voice_speed_ratio},
            "created_at_ms": int(time.time() * 1000),
            "integrity": {"algorithm": "sha256", "files": digests},
        }
        if matting_model:
            manifest_obj["matting_model"] = matting_model
        if facemesh_gate is not None:
            manifest_obj["facemesh_gate"] = facemesh_gate
        manifest = AvatarManifest.model_validate(manifest_obj)  # ném ValidationError nếu sai hợp đồng
        (out / "manifest.json").write_text(
            manifest.model_dump_json(exclude_none=True, indent=2), encoding="utf-8")
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    return out
