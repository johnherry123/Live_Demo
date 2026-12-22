"""Nạp & xác thực gói ``.avpkg``: manifest (hợp đồng), shop binding, sha256 từng tệp, memory-map khung hình."""
from __future__ import annotations

import hashlib
import logging
import mmap
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
from avlive_contracts.enums import AvatarState, EngineErrorCode
from avlive_contracts.manifest import AvatarManifest, StateClip
from pydantic import ValidationError

from .cursor import CursorStep, PingPongCursor

log = logging.getLogger("broadcast_engine.avpkg")

FRAME_H = 1920
FRAME_W = 1080
_FRAME_BYTES = FRAME_H * FRAME_W * 4

__all__ = ["AvpkgError", "LoadedAvatarPackage", "LoadedClip", "PingPongCursor", "CursorStep", "load_avpkg",
           "sha256_file"]


class AvpkgError(Exception):
    """Lỗi nạp gói; ``code`` là EngineErrorCode (AVPKG_INVALID | AVPKG_SHOP_MISMATCH)."""

    def __init__(self, code: EngineErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def sha256_file(path: Path, chunk: int = 8 << 20) -> str:
    """Băm sha256 dạng stream bằng bộ đệm tái sử dụng (không đọc nguyên tệp vào RAM)."""
    h = hashlib.sha256()
    buf = bytearray(chunk)
    mv = memoryview(buf)
    with path.open("rb", buffering=0) as f:
        while True:
            n = f.readinto(buf)
            if not n:
                break
            h.update(mv[:n])
    return h.hexdigest()


@dataclass
class LoadedClip:
    state: AvatarState
    spec: StateClip
    frames: np.ndarray              #: np.memmap uint8 [N,1920,1080,4] RGBA (chỉ đọc)
    bboxes: np.ndarray              #: [N,4] int32
    feather_masks: np.ndarray | None
    _mmap_obj: mmap.mmap | None = field(default=None, repr=False)
    _alpha_bounds: tuple[int, int, int, int] | None = field(default=None, repr=False)

    @property
    def frame_count(self) -> int:
        return int(self.frames.shape[0])

    def make_cursor(self) -> PingPongCursor:
        return PingPongCursor(self.frame_count, self.spec.crossfade_frames or 0, self.spec.loop_mode)

    def alpha_bounds(self) -> tuple[int, int, int, int]:
        """Hợp (union) hộp bao alpha>0 của MỌI khung: (x0, y0, x1, y1). Tính 1 lần, lấy mẫu 1/4 để nhanh."""
        if self._alpha_bounds is None:
            step = 4
            acc = np.zeros((FRAME_H // step, FRAME_W // step), dtype=np.uint8)
            for i in range(self.frame_count):
                np.maximum(acc, self.frames[i, ::step, ::step, 3], out=acc)
            ys, xs = np.nonzero(acc)
            if ys.size == 0:
                self._alpha_bounds = (0, 0, 0, 0)
            else:
                x0 = max(0, int(xs.min()) * step - step)
                y0 = max(0, int(ys.min()) * step - step)
                x1 = min(FRAME_W, (int(xs.max()) + 1) * step + step)
                y1 = min(FRAME_H, (int(ys.max()) + 1) * step + step)
                self._alpha_bounds = (x0, y0, x1, y1)
        return self._alpha_bounds


@dataclass
class LoadedAvatarPackage:
    root: Path
    manifest: AvatarManifest
    clips: dict[AvatarState, LoadedClip]
    verified: bool

    @property
    def avatar_id(self) -> str:
        return self.manifest.avatar_id

    @property
    def bound_shop_id(self) -> str:
        return self.manifest.bound_shop_id

    def clip_for(self, state: AvatarState) -> LoadedClip:
        """POINTING_CTA vắng -> rơi về SPEAKING_NORMAL (cùng quy tắc với manifest.clip_for)."""
        return self.clips.get(state) or self.clips[AvatarState.SPEAKING_NORMAL]

    def close(self) -> None:
        """Giải phóng memory-map (Windows cần đóng trước khi xoá tệp). Gọi nhiều lần an toàn."""
        for clip in self.clips.values():
            fr = clip.frames
            clip.frames = np.zeros((0, FRAME_H, FRAME_W, 4), dtype=np.uint8)
            mm = getattr(fr, "_mmap", None)
            del fr
            if mm is not None:
                try:
                    mm.close()
                except BufferError:
                    log.warning("memmap còn view đang dùng khi close(); sẽ được GC giải phóng")
        self.clips.clear()

    def __enter__(self) -> "LoadedAvatarPackage":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _safe_path(root: Path, rel: str) -> Path:
    p = (root / rel).resolve()
    try:
        p.relative_to(root)
    except ValueError as e:
        raise AvpkgError(EngineErrorCode.AVPKG_INVALID, f"đường dẫn thoát khỏi gói: {rel}") from e
    return p


def verify_integrity(root: Path, files: dict[str, str], workers: int = 4,
                     progress: Callable[[str], None] | None = None) -> None:
    """Băm song song (hashlib nhả GIL) và so khớp từng tệp. Ném AvpkgError(AVPKG_INVALID) nếu lệch."""
    def one(item: tuple[str, str]) -> None:
        rel, expected = item
        p = _safe_path(root, rel)
        if not p.is_file():
            raise AvpkgError(EngineErrorCode.AVPKG_INVALID, f"thiếu tệp: {rel}")
        actual = sha256_file(p)
        if actual != expected:
            raise AvpkgError(EngineErrorCode.AVPKG_INVALID, f"sai sha256 (tệp bị sửa/hỏng): {rel}")
        if progress:
            progress(rel)

    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="avpkg-hash") as pool:
        for fut in [pool.submit(one, it) for it in files.items()]:
            fut.result()


def load_avpkg(path: str | Path, expected_shop_id: str, *, verify: bool = True,
               hash_workers: int = 4) -> LoadedAvatarPackage:
    """Nạp gói. Thứ tự: manifest -> shop binding -> (tuỳ chọn) sha256 -> kích thước -> memory-map."""
    root = Path(path).resolve()
    mpath = root / "manifest.json"
    if not mpath.is_file():
        raise AvpkgError(EngineErrorCode.AVPKG_INVALID, f"không có manifest.json trong {root}")
    try:
        manifest = AvatarManifest.model_validate_json(mpath.read_bytes())
    except (ValidationError, ValueError) as e:
        raise AvpkgError(EngineErrorCode.AVPKG_INVALID, f"manifest không hợp lệ: {_short(e)}") from e

    if manifest.bound_shop_id != expected_shop_id:
        raise AvpkgError(EngineErrorCode.AVPKG_SHOP_MISMATCH,
                         f"gói gắn với {manifest.bound_shop_id}, yêu cầu {expected_shop_id}")

    if verify:
        verify_integrity(root, dict(manifest.integrity.files), workers=hash_workers)

    clips: dict[AvatarState, LoadedClip] = {}
    try:
        for state, spec in manifest.states.items():
            fp = _safe_path(root, spec.frames_bin)
            if not fp.is_file():
                raise AvpkgError(EngineErrorCode.AVPKG_INVALID, f"thiếu tệp: {spec.frames_bin}")
            expected_size = spec.frame_count * _FRAME_BYTES
            if fp.stat().st_size != expected_size:
                raise AvpkgError(EngineErrorCode.AVPKG_INVALID,
                                 f"{spec.frames_bin}: kích thước {fp.stat().st_size} != {expected_size}")
            bp = _safe_path(root, spec.bboxes_npy)
            if not bp.is_file():
                raise AvpkgError(EngineErrorCode.AVPKG_INVALID, f"thiếu tệp: {spec.bboxes_npy}")
            try:
                bboxes = np.load(bp, allow_pickle=False)
                feather = None
                if spec.feather_masks_npy:
                    fpth = _safe_path(root, spec.feather_masks_npy)
                    feather = np.load(fpth, allow_pickle=False)
            except (ValueError, OSError) as e:
                raise AvpkgError(EngineErrorCode.AVPKG_INVALID, f"không đọc được npy: {e}") from e
            if bboxes.shape != (spec.frame_count, 4):
                raise AvpkgError(EngineErrorCode.AVPKG_INVALID,
                                 f"{spec.bboxes_npy}: shape {bboxes.shape} != ({spec.frame_count}, 4)")
            frames = np.memmap(fp, dtype=np.uint8, mode="r", shape=(spec.frame_count, FRAME_H, FRAME_W, 4))
            clips[state] = LoadedClip(state, spec, frames, bboxes, feather)
    except BaseException:
        LoadedAvatarPackage(root, manifest, clips, verify).close()
        raise
    return LoadedAvatarPackage(root, manifest, clips, verified=verify)


def _short(e: Exception) -> str:
    s = re.sub(r"\s+", " ", str(e))
    return s[:400]
