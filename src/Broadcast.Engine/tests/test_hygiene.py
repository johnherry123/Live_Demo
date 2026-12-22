from __future__ import annotations

import gc
import threading
import time
from pathlib import Path

import numpy as np
import psutil
import pytest
from avlive_contracts import ipc
from avlive_contracts.enums import AvatarState, BroadcastState, EngineType, InterruptPriority, PrecacheKind

import helpers
from broadcast_engine.engine import BroadcastEngine, EngineConfig
from broadcast_engine.output.profile import resolve_profile


def thread_names() -> set[str]:
    return {t.name for t in threading.enumerate() if t is not threading.main_thread()}


def rss_mb() -> float:
    gc.collect()
    return psutil.Process().memory_info().rss / 1e6


def one_cycle(tmp: Path, avpkg_dir: Path, seconds: float, label: str) -> list[str]:
    sink = tmp / f"{label}.flv"
    data = tmp / f"data_{label}"
    data.mkdir()
    eng = BroadcastEngine(EngineConfig(profile=resolve_profile("cpu"), lipsync_mode="baseline", dry_run_sink=str(sink),
                                       tts_prefer="synthetic", x264_preset="ultrafast", verify_avpkg=False))
    eng.start()
    eng.attach_session(helpers.SHOP, str(data))
    eng.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
    results: list = []
    eng.precache("pcm_cache", [ipc.PrecacheItem(kind=PrecacheKind.FILLER, ref_id="filler_check_size_01",
                                                text_normalized="Dạ anh chị đợi em một nhịp nha")],
                 False, lambda d, t, last, r: results.extend(r))
    assert results and results[0].ok
    eng.set_base_script(ipc.SetBaseScript(pin_index=3, loop=True, replace_existing=True, sentences=[
        ipc.BaseSentence(sentence_id="s1", text_normalized="Chào cả nhà em giới thiệu mã số ba áo polo nè", est_duration_ms=3000),
        ipc.BaseSentence(sentence_id="s2", text_normalized="Chất cotton co giãn bốn chiều mặc cả ngày không bí", est_duration_ms=3500)]))
    eng.start_broadcast(helpers.start_cmd())
    assert helpers.wait_until(lambda: eng.snapshot_state().broadcast_state == BroadcastState.LIVE, 20)
    present = thread_names()
    for need in ("avlive-tick", "avlive-pusher", "avlive-audio-prep", "avlive-tts", "avlive-scene"):
        assert need in present, (need, present)
    t_end = time.monotonic() + seconds
    k = 0
    while time.monotonic() < t_end:
        eng.enqueue_interrupt(ipc.EnqueueInterruptSpeech(
            trace_id=f"hyg_{k}", priority=InterruptPriority.P1, filler_wav_id="filler_check_size_01",
            tts_text_normalized="Dạ có ạ cả nhà ơi mã này còn đủ size", avatar_state=AvatarState.SPEAKING_NORMAL,
            scene_overlay=helpers.scene(price_badge_text="599.000đ", highlight_viewer="@anh_minh")), time.perf_counter_ns())
        k += 1
        time.sleep(min(2.5, max(0.0, t_end - time.monotonic())))
    assert eng.stop_broadcast(timeout=15)
    leftovers = eng.shutdown(3000)
    return leftovers


@pytest.mark.slow
def test_threads_and_rss_return_to_baseline_after_10s_run(tmp_path: Path, avpkg_dir: Path) -> None:
    # vòng khởi động: nạp lazy-import, font, codec, allocator -> loại bỏ chi phí một lần khỏi phép so sánh
    assert one_cycle(tmp_path, avpkg_dir, 2.0, "warm") == []
    time.sleep(0.5)
    base_threads, base_rss = thread_names(), rss_mb()

    assert one_cycle(tmp_path, avpkg_dir, 10.0, "measured") == []
    time.sleep(1.0)
    after_threads, after_rss = thread_names(), rss_mb()
    print(f"\n[hygiene] threads before={sorted(base_threads)} after={sorted(after_threads)}  "
          f"RSS before={base_rss:.1f}MB after={after_rss:.1f}MB delta={after_rss - base_rss:+.1f}MB")
    assert after_threads == base_threads, f"thread rò rỉ: {after_threads - base_threads}"
    assert after_rss - base_rss < 80.0, f"RSS tăng {after_rss - base_rss:.1f} MB sau shutdown (mong đợi ~0)"
    # đầu ra hợp lệ & có dữ liệu
    import av
    with av.open(str(tmp_path / "measured.flv")) as c:
        assert float(c.duration) / 1e6 > 9.0
