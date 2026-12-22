from __future__ import annotations

import json
import shutil
from pathlib import Path

import jsonschema
import numpy as np
import pytest
from avlive_contracts.enums import AvatarState, EngineErrorCode, LoopMode
from avlive_contracts.manifest import AvatarManifest

import helpers
from broadcast_engine.avpkg import (AvpkgError, ClipSpec, PingPongCursor, build_avpkg, load_avpkg)
from broadcast_engine.avpkg.loader import sha256_file

SCHEMA = Path(__file__).resolve().parents[3] / "shared" / "contracts" / "schemas" / "avpkg-manifest.schema.json"


def test_manifest_written_by_builder_is_valid_for_contract_and_schema(avpkg_dir: Path) -> None:
    raw = (avpkg_dir / "manifest.json").read_text(encoding="utf-8")
    manifest = AvatarManifest.model_validate_json(raw)
    assert manifest.bound_shop_id == helpers.SHOP
    assert [e.value for e in manifest.supported_engines] == ["ultralight_onnx"]
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(json.loads(raw))
    # integrity phủ mọi tệp tham chiếu & hash khớp tệp thật (kiểm trên tệp nhỏ; tệp lớn kiểm trong test load)
    for rel, digest in manifest.integrity.files.items():
        if rel.endswith((".npy", ".wav")):
            assert sha256_file(avpkg_dir / rel) == digest


def test_load_roundtrip_memmap_pixels_and_bounds(avpkg_dir: Path) -> None:
    with load_avpkg(avpkg_dir, helpers.SHOP) as pkg:
        assert pkg.verified and pkg.avatar_id == "av_test_studio"
        idle = pkg.clips[AvatarState.IDLE_LISTENING]
        spk = pkg.clips[AvatarState.SPEAKING_NORMAL]
        assert idle.frames.shape == (50, 1920, 1080, 4) and idle.frames.dtype == np.uint8
        assert isinstance(idle.frames, np.memmap)
        assert not idle.frames.flags.writeable
        for i in (0, 7, 49):
            px = idle.frames[i, 720, 320]
            assert (px[0], px[1], px[3]) == (i * 5, 10, 255)
        assert spk.frames[3, 720, 320][1] == 20
        assert idle.bboxes.shape == (50, 4) and idle.bboxes.dtype == np.int32
        assert idle.feather_masks is not None and idle.feather_masks.shape[0] == 50
        x0, y0, x1, y1 = idle.alpha_bounds()
        assert x0 <= 300 and x1 >= 780 and y0 <= 360 and y1 >= 1800
        assert x0 > 200 and y0 > 200                      # hộp bao thật sự chặt, không phải cả khung
        # POINTING_CTA vắng -> rơi về SPEAKING_NORMAL
        assert pkg.clip_for(AvatarState.POINTING_CTA) is spk
    assert pkg.clips == {}                                # close() đã giải phóng


def test_shop_mismatch_is_reported_before_hashing(avpkg_dir: Path) -> None:
    with pytest.raises(AvpkgError) as ei:
        load_avpkg(avpkg_dir, "shopee_vn_999")
    assert ei.value.code == EngineErrorCode.AVPKG_SHOP_MISMATCH
    assert helpers.SHOP in ei.value.message


def test_tampered_file_is_detected(avpkg_dir: Path) -> None:
    target = avpkg_dir / "states" / "idle_listening" / "bboxes.npy"
    original = target.read_bytes()
    try:
        tampered = bytearray(original)
        tampered[-1] ^= 0xFF
        target.write_bytes(bytes(tampered))
        with pytest.raises(AvpkgError) as ei:
            load_avpkg(avpkg_dir, helpers.SHOP)
        assert ei.value.code == EngineErrorCode.AVPKG_INVALID
        assert "bboxes.npy" in ei.value.message and "sha256" in ei.value.message
    finally:
        target.write_bytes(original)
    with load_avpkg(avpkg_dir, helpers.SHOP) as reloaded:               # khôi phục -> nạp lại được
        assert reloaded.verified


def test_missing_file_and_missing_manifest(avpkg_dir: Path, tmp_path: Path) -> None:
    f = avpkg_dir / "voice" / "reference.wav"
    hidden = f.with_suffix(".bak")
    f.rename(hidden)
    try:
        with pytest.raises(AvpkgError) as ei:
            load_avpkg(avpkg_dir, helpers.SHOP)
        assert ei.value.code == EngineErrorCode.AVPKG_INVALID and "reference.wav" in ei.value.message
    finally:
        hidden.rename(f)
    with pytest.raises(AvpkgError) as ei:
        load_avpkg(tmp_path, helpers.SHOP)
    assert ei.value.code == EngineErrorCode.AVPKG_INVALID


def test_invalid_manifest_json_and_wrong_frame_size(avpkg_dir: Path, tmp_path: Path) -> None:
    d = tmp_path / "bad.avpkg"
    d.mkdir()
    (d / "manifest.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(AvpkgError) as ei:
        load_avpkg(d, helpers.SHOP)
    assert ei.value.code == EngineErrorCode.AVPKG_INVALID

    # manifest hợp lệ nhưng frames.bin bị cắt cụt (bỏ qua băm để tới bước kiểm kích thước)
    shutil.copyfile(avpkg_dir / "manifest.json", d / "manifest.json")
    for rel in ("states/idle_listening", "states/speaking_normal"):
        (d / rel).mkdir(parents=True)
        (d / rel / "frames.bin").write_bytes(b"\0" * 1000)
    with pytest.raises(AvpkgError) as ei:
        load_avpkg(d, helpers.SHOP, verify=False)
    assert ei.value.code == EngineErrorCode.AVPKG_INVALID and "kích thước" in ei.value.message


def test_builder_rejects_bad_frames_and_cleans_up(tmp_path: Path) -> None:
    out = tmp_path / "x.avpkg"
    bad = np.zeros((50, 100, 100, 4), dtype=np.uint8)
    with pytest.raises(ValueError):
        build_avpkg(out, helpers.SHOP, "av_bad_one", helpers.FACE_HASH,
                    {AvatarState.IDLE_LISTENING: bad, AvatarState.SPEAKING_NORMAL: bad}, np.zeros(100, np.int16))
    assert not out.exists()
    with pytest.raises(ValueError, match="thiếu clip"):
        build_avpkg(out, helpers.SHOP, "av_bad_one", helpers.FACE_HASH, {AvatarState.IDLE_LISTENING: bad},
                    np.zeros(100, np.int16))
    assert not out.exists()


def test_builder_rejects_too_few_frames_by_contract(tmp_path: Path) -> None:
    from pydantic import ValidationError

    out = tmp_path / "few.avpkg"
    few = ClipSpec(helpers.synthetic_clip(AvatarState.IDLE_LISTENING, 10), frame_count=10)
    few2 = ClipSpec(helpers.synthetic_clip(AvatarState.SPEAKING_NORMAL, 10), frame_count=10)
    with pytest.raises(ValidationError):                  # hợp đồng: frame_count >= 50
        build_avpkg(out, helpers.SHOP, "av_few_frames", helpers.FACE_HASH,
                    {AvatarState.IDLE_LISTENING: few, AvatarState.SPEAKING_NORMAL: few2}, np.zeros(100, np.int16))
    assert not out.exists()


# ----------------------------------------------------------------------------- cursor
def test_pingpong_sequence_has_no_repeated_end_frames() -> None:
    c = PingPongCursor(4)
    seq = [c.next().index for _ in range(14)]
    assert seq == [0, 1, 2, 3, 2, 1, 0, 1, 2, 3, 2, 1, 0, 1]
    c = PingPongCursor(50)
    seq = [c.next().index for _ in range(98 * 2)]
    assert seq[:50] == list(range(50)) and seq[50:98] == list(range(48, 0, -1))
    assert all(a != b for a, b in zip(seq, seq[1:]))      # không bao giờ lặp khung liền kề (không "dừng" ở đầu/cuối)
    assert seq[98] == 0 and seq[98 + 49] == 49


def test_pingpong_crossfade_eases_toward_pivot() -> None:
    c = PingPongCursor(50, crossfade_frames=5)
    steps = [c.next() for _ in range(60)]
    assert steps[10].blend_index is None
    assert steps[49].index == 49 and steps[49].blend_index is None          # tại pivot: không cần blend
    near = steps[47]                                                       # cách pivot 2 khung
    assert near.index == 47 and near.blend_index == 49 and 0.0 < near.blend_weight < 1.0
    assert steps[46].blend_weight < steps[47].blend_weight < steps[48].blend_weight   # tiến dần tới pivot
    assert steps[44].blend_index is None


def test_forward_crossfade_blends_tail_into_head() -> None:
    c = PingPongCursor(10, crossfade_frames=3, loop_mode=LoopMode.FORWARD)
    steps = [c.next() for _ in range(12)]
    assert [s.index for s in steps] == [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0, 1]
    assert steps[7].blend_index == 0 and steps[8].blend_index == 1 and steps[9].blend_index == 2
    assert steps[7].blend_weight < steps[8].blend_weight < steps[9].blend_weight < 1.0
