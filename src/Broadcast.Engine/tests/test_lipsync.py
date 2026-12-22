from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from avlive_contracts.enums import AvatarState, EngineType

import helpers
from broadcast_engine.avpkg import load_avpkg
from broadcast_engine.lipsync import BASELINE_GPU_NAME, BaselineClipRenderer, available_engines, create_backend, probe_engines


def marker(frame) -> tuple[int, int]:  # type: ignore[no-untyped-def]
    px = frame.rgba[720, 320]
    return int(px[0]), int(px[1])


@pytest.fixture(scope="module")
def pkg(avpkg_dir: Path):
    p = load_avpkg(avpkg_dir, helpers.SHOP, verify=False)
    yield p
    p.close()


def test_idle_then_speaking_then_back_with_smooth_switch(pkg) -> None:
    r = BaselineClipRenderer(hangover_ticks=3, switch_blend_ticks=4)
    r.load(pkg)
    for _ in range(10):
        _, code = marker(r.render(False, AvatarState.SPEAKING_NORMAL))
        assert code == 10                                   # IDLE
    codes = [marker(r.render(True, AvatarState.SPEAKING_NORMAL))[1] for _ in range(12)]
    assert codes[-1] == 20                                  # đã sang SPEAKING_NORMAL
    mid = [c for c in codes if c not in (10, 20)]
    assert mid, "phải có các khung hoà trộn trung gian (chuyển state mượt)"
    assert codes == sorted(codes)                           # đơn điệu 10 -> ... -> 20, không nhấp nháy
    assert r.state_switches == 1
    # im lặng: hangover 3 tick rồi mới về idle
    back = [marker(r.render(False, AvatarState.SPEAKING_NORMAL))[1] for _ in range(14)]
    assert back[:3] == [20, 20, 20] and back[-1] == 10
    assert r.state_switches == 2


def test_cursor_advances_pingpong_per_state(pkg) -> None:
    r = BaselineClipRenderer(hangover_ticks=0, switch_blend_ticks=1)
    r.load(pkg)
    idx = [marker(r.render(False, AvatarState.IDLE_LISTENING))[0] // 5 for _ in range(110)]
    assert idx[:50] == list(range(50)) and idx[50:55] == [48, 47, 46, 45, 44]
    assert idx[98] == 0


def test_bounds_come_from_clip_and_cover_body(pkg) -> None:
    r = BaselineClipRenderer()
    r.load(pkg)
    f = r.render(False, AvatarState.IDLE_LISTENING)
    x0, y0, x1, y1 = f.bounds
    assert x0 <= 300 and x1 >= 780 and y1 >= 1800 and f.rgba.shape == (1920, 1080, 4)


def test_pointing_cta_falls_back_to_speaking_when_absent(pkg) -> None:
    r = BaselineClipRenderer(hangover_ticks=0, switch_blend_ticks=1)
    r.load(pkg)
    codes = [marker(r.render(True, AvatarState.POINTING_CTA))[1] for _ in range(8)]
    assert codes[-1] == 20


def test_registry_is_honest_about_unavailable_engines(capsys) -> None:
    assert available_engines() == []
    assert {p.engine for p in probe_engines()} == set(EngineType)
    assert all(not p.available and p.reason for p in probe_engines())
    backend, desc = create_backend("auto", EngineType.MUSETALK_V15_FP16)
    assert desc == BASELINE_GPU_NAME == "CPU baseline clip renderer (no neural lip-sync)"
    assert isinstance(backend, BaselineClipRenderer)
    err = capsys.readouterr().err
    assert "musetalk_v15_fp16" in err and "CẢNH BÁO" in err      # cảnh báo ra stderr
    with pytest.raises(ValueError):
        create_backend("musetalk")
