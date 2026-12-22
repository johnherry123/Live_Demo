from __future__ import annotations

import mmap
import time
from pathlib import Path

import av
import numpy as np
import pytest
from avlive_contracts import ipc
from avlive_contracts.enums import AvatarState, BroadcastState, EngineErrorCode, EngineType, InterruptPriority
from avlive_contracts.preview import PreviewHeader

import helpers
from broadcast_engine.audio.mixer import BgmMixer
from broadcast_engine.engine import BroadcastEngine, EngineCommandError, EngineConfig
from broadcast_engine.output.profile import EncoderProfile, probe_nvenc, resolve_profile
from broadcast_engine.preview import read_preview_frame


def make_engine(tmp: Path, **kw) -> BroadcastEngine:  # type: ignore[no-untyped-def]
    base = dict(profile=resolve_profile("cpu"), lipsync_mode="baseline", dry_run_sink=str(tmp / "o.flv"),
                tts_prefer="synthetic", x264_preset="ultrafast", verify_avpkg=False)
    base.update(kw)
    e = BroadcastEngine(EngineConfig(**base))
    (tmp / "data").mkdir(exist_ok=True)
    e.start()
    e.attach_session(helpers.SHOP, str(tmp / "data"))
    return e


def preview_pixel(name: str, x: int, y: int) -> tuple[int, int, int]:
    hdr = PreviewHeader(width=360, height=640)
    mm = mmap.mmap(-1, hdr.total_size, tagname=name)
    try:
        got = read_preview_frame(mm)
        assert got is not None
        px = got[1][y, x]
        return int(px[0]), int(px[1]), int(px[2])
    finally:
        mm.close()


def close(c: tuple[int, int, int], exp: tuple[int, int, int], tol: int = 14) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(c, exp))


def test_forced_gpu_profile_without_nvenc_rejects_start_with_nvenc_unavailable(tmp_path: Path, avpkg_dir: Path) -> None:
    ok, why = probe_nvenc()
    prof = resolve_profile("gpu")
    e = make_engine(tmp_path, profile=prof)
    try:
        e.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
        if ok:
            pytest.skip("máy này có NVENC; nhánh lỗi không áp dụng")
        with pytest.raises(EngineCommandError) as ei:
            e.start_broadcast(helpers.start_cmd())
        assert ei.value.code == EngineErrorCode.NVENC_UNAVAILABLE and why.split(":")[0] in ei.value.message
    finally:
        e.shutdown(1000)


def test_start_without_avatar_is_invalid_state(tmp_path: Path) -> None:
    e = make_engine(tmp_path)
    try:
        with pytest.raises(EngineCommandError) as ei:
            e.start_broadcast(helpers.start_cmd())
        assert ei.value.code == EngineErrorCode.INVALID_STATE
    finally:
        e.shutdown(1000)


def test_avatar_state_follows_speech_in_preview_and_returns_to_idle(tmp_path: Path, avpkg_dir: Path) -> None:
    e = make_engine(tmp_path)
    try:
        e.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
        name = e.preview_name
        assert name == f"avlive_preview_{helpers.SHOP}"
        # thân MC nằm ở (300..780, 700..1800); tâm preview (1/3) = (180, 417). Idle = xanh dương (R40,G90,B220 -> BGR 220,90,40)
        assert helpers.wait_until(lambda: close(preview_pixel(name, 180, 417), (220, 90, 40)), 5)
        e.enqueue_interrupt(ipc.EnqueueInterruptSpeech(
            trace_id="st_1", priority=InterruptPriority.P0, tts_text_normalized="Dạ có ạ cả nhà ơi mã này còn đủ size nha",
            avatar_state=AvatarState.SPEAKING_NORMAL, scene_overlay=helpers.scene()), time.perf_counter_ns())
        # đang nói = cam (R240,G140,B30 -> BGR 30,140,240)
        assert helpers.wait_until(lambda: close(preview_pixel(name, 180, 417), (30, 140, 240)), 5)
        assert e.snapshot_state().avatar_state == AvatarState.SPEAKING_NORMAL
        # nói xong -> hangover + chuyển mượt -> về idle
        assert helpers.wait_until(lambda: close(preview_pixel(name, 180, 417), (220, 90, 40)), 10)
        assert e.snapshot_state().avatar_state == AvatarState.IDLE_LISTENING
    finally:
        e.shutdown(1000)


def test_cpu_scale_half_encodes_540x960_end_to_end(tmp_path: Path, avpkg_dir: Path) -> None:
    sink = tmp_path / "half.flv"
    e = make_engine(tmp_path, cpu_scale=0.5, dry_run_sink=str(sink))
    try:
        e.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
        e.start_broadcast(helpers.start_cmd())
        assert helpers.wait_until(lambda: e.snapshot_state().broadcast_state == BroadcastState.LIVE, 15)
        time.sleep(3.0)
        m = e.detailed_metrics()
        assert e.stop_broadcast()
    finally:
        e.shutdown(1000)
    print(f"\n[cpu-scale 0.5] compositor median={m['compositor_median_ms']:.2f}ms fps={m['fps_actual']:.2f}")
    with av.open(str(sink)) as c:
        v = c.streams.video[0]
        assert (v.width, v.height, float(v.average_rate)) == (540, 960, 25.0)
        assert float(c.duration) / 1e6 > 2.0


def test_idle_tick_loop_runs_before_and_after_broadcast_and_preview_advances(tmp_path: Path, avpkg_dir: Path) -> None:
    e = make_engine(tmp_path)
    try:
        e.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
        t0, f0 = time.monotonic(), e._preview.frame_seq  # type: ignore[union-attr]
        time.sleep(1.0)
        rate = (e._preview.frame_seq - f0) / (time.monotonic() - t0)  # type: ignore[union-attr]
        assert 20 <= rate <= 27, rate
        e.start_broadcast(helpers.start_cmd())
        assert e.stop_broadcast()
        f1, t1 = e._preview.frame_seq, time.monotonic()  # type: ignore[union-attr]
        time.sleep(0.6)
        assert (e._preview.frame_seq - f1) / (time.monotonic() - t1) > 15      # sau STOP vòng lặp vẫn chạy
        assert e.snapshot_state().broadcast_state == BroadcastState.STOPPED
        # có thể START lại sau STOP
        e.start_broadcast(helpers.start_cmd())
        assert helpers.wait_until(lambda: e.snapshot_state().broadcast_state == BroadcastState.LIVE, 10)
        assert e.stop_broadcast()
    finally:
        e.shutdown(1000)


# ----------------------------------------------------------------------------- mixer BGM -26 dB
def test_bgm_mixer_gain_loop_and_clip() -> None:
    m = BgmMixer(gain_db=-26.0)
    bgm = np.full(1000, 20000, dtype=np.int16)
    m.set_bgm(bgm, -26.0)
    voice = np.zeros(1764, dtype=np.int16)
    out = np.zeros(1764, dtype=np.int16)
    m.mix(voice, out)
    assert abs(int(out[0]) - round(20000 * 10 ** (-26 / 20))) <= 1 and out.min() == out.max()     # lặp vòng liền mạch
    voice[:] = 1000
    m.mix(voice, out)
    assert abs(int(out[5]) - (1000 + round(20000 * 10 ** (-26 / 20)))) <= 1
    m.set_bgm(np.full(100, 30000, dtype=np.int16), -20.0)
    voice[:] = 32000
    m.mix(voice, out)
    assert out.max() == 32767                                                       # chặn bão hoà, không tràn số
    m.set_bgm(None, -26.0)
    m.mix(voice, out)
    assert np.array_equal(out, voice)


def test_scene_overlay_from_speech_is_built_off_the_tick_thread(tmp_path: Path, avpkg_dir: Path) -> None:
    import threading

    e = make_engine(tmp_path)
    threads: list[str] = []
    real = e.compositor.set_scene

    def spy(ov):  # type: ignore[no-untyped-def]
        threads.append(threading.current_thread().name)
        real(ov)

    e.compositor.set_scene = spy  # type: ignore[method-assign]
    try:
        e.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
        chart = ipc.SizeChartTable(title="Bảng size", headers=["Size", "Cao"], rows=[["L", "165"], ["XL", "170"]])
        e.enqueue_interrupt(ipc.EnqueueInterruptSpeech(
            trace_id="sc_1", priority=InterruptPriority.P0, tts_text_normalized="Dạ bảng size đây ạ cả nhà ơi nhìn nha",
            avatar_state=AvatarState.SPEAKING_NORMAL,
            scene_overlay=helpers.scene(show_size_chart=True, size_chart=chart, price_badge_text="599.000đ")),
            time.perf_counter_ns())
        assert helpers.wait_until(lambda: e.compositor.panel_kind == "chart", 5)
        assert threads and "avlive-tick" not in threads and threads[0] == "avlive-scene"
    finally:
        e.shutdown(1000)
