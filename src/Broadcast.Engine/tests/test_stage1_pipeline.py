"""Kiểm thử Công đoạn 1: FaceMesh Gate (FR-S1.3.1), Tách nền RGBA (FR-S1.3.2), và nhúng facemesh_gate vào .avpkg."""
from __future__ import annotations

import numpy as np
import pytest
from avlive_contracts.enums import AvatarState
from pydantic import ValidationError

import helpers
from broadcast_engine.avpkg import ClipSpec, build_avpkg, load_avpkg
from broadcast_engine.avpkg.facemesh_gate import FaceMeshGateChecker
from broadcast_engine.avpkg.matting import BorderFloodMatting


def _portrait_frame(shift_x: int = 0, occlude_mouth: bool = False) -> np.ndarray:
    """Tạo khung RGBA 1080x1920 mô phỏng chân dung nhìn thẳng cân đối (trán, mắt, mũi, miệng)."""
    fr = np.zeros((1920, 1080, 4), dtype=np.uint8)
    fr[350:1850, 260:820, :3] = (180, 150, 130)
    fr[350:1850, 260:820, 3] = 255
    cx = 540 + shift_x
    # hai mắt đối xứng + mũi + miệng khép
    fr[500:530, cx - 90:cx - 40, :3] = (40, 30, 30)
    fr[500:530, cx + 40:cx + 90, :3] = (40, 30, 30)
    fr[580:650, cx - 15:cx + 15, :3] = (140, 100, 90)
    fr[680:705, cx - 55:cx + 55, :3] = (160, 70, 70)
    if occlude_mouth:
        fr[630:780, cx - 120:cx + 120, :3] = (20, 240, 20)     # bàn tay/vật cản lớn che vùng miệng
    return fr


def test_facemesh_gate_passes_frontal_and_rejects_occluded_or_blank() -> None:
    checker = FaceMeshGateChecker()
    good_frames = [_portrait_frame() for _ in range(5)]
    rep, bboxes = checker.check_frames(good_frames)
    assert rep.passed and rep.frames_checked == 5 and rep.frames_rejected == 0
    assert len(bboxes) == 5 and all(b[2] > b[0] and b[3] > b[1] for b in bboxes)

    # Khung bị che miệng đột ngột -> phải bị loại
    occluded = [_portrait_frame(), _portrait_frame(), _portrait_frame(occlude_mouth=True)]
    rep_occ, _ = checker.check_frames(occluded)
    assert not rep_occ.passed and rep_occ.frames_rejected >= 1

    # Khung trống (alpha=0) -> bị loại
    rep_empty, _ = checker.check_frames([np.zeros((1920, 1080, 4), dtype=np.uint8)])
    assert not rep_empty.passed and rep_empty.frames_rejected == 1


def test_border_flood_matting_separates_studio_background() -> None:
    bgr = np.full((320, 240, 3), 235, dtype=np.uint8)
    bgr[60:280, 70:170] = (40, 80, 190)   # chủ thể ở giữa
    rgba = BorderFloodMatting(tolerance=12, feather_px=3).extract_rgba(bgr)
    assert rgba.shape == (320, 240, 4) and rgba.dtype == np.uint8
    assert rgba[10, 10, 3] == 0            # góc nền ngoài -> trong suốt
    assert rgba[170, 120, 3] == 255        # thân chủ thể -> đục


def test_build_avpkg_records_facemesh_gate_and_rejects_failed_gate(tmp_path) -> None:
    good = _portrait_frame()
    frames = np.repeat(good[None, ...], 50, axis=0)
    rep, bboxes = FaceMeshGateChecker().check_frames(frames)
    assert rep.passed
    out = tmp_path / "gated.avpkg"
    build_avpkg(
        out, helpers.SHOP, "av_gated_v1", helpers.FACE_HASH,
        {
            AvatarState.IDLE_LISTENING: ClipSpec(frames, bboxes=np.asarray(bboxes, dtype=np.int32)),
            AvatarState.SPEAKING_NORMAL: ClipSpec(frames, bboxes=np.asarray(bboxes, dtype=np.int32)),
        },
        np.zeros(2400, np.int16),
        matting_model="birefnet",
        facemesh_gate=rep.to_manifest_dict(),
    )
    with load_avpkg(out, helpers.SHOP) as pkg:
        assert pkg.manifest.facemesh_gate is not None and pkg.manifest.facemesh_gate.passed
        assert pkg.manifest.matting_model == "birefnet"

    # facemesh_gate.passed = False phải bị từ chối bởi hợp đồng AvatarManifest
    bad_out = tmp_path / "failed_gate.avpkg"
    with pytest.raises(ValidationError):
        build_avpkg(
            bad_out, helpers.SHOP, "av_bad_gate", helpers.FACE_HASH,
            {AvatarState.IDLE_LISTENING: frames, AvatarState.SPEAKING_NORMAL: frames},
            np.zeros(2400, np.int16),
            facemesh_gate={"passed": False, "frames_checked": 50, "frames_rejected": 5,
                           "max_abs_yaw_deg": 22.0, "max_abs_pitch_deg": 4.0},
        )
    assert not bad_out.exists()
