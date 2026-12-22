from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import av
import numpy as np
import pytest
from avlive_contracts.enums import BroadcastState, EngineErrorCode

from broadcast_engine.output import (FFmpegNvencPusher, NvencRtmpPusher, PusherConfig, ReconnectConfig, VideoConfig,
                                     build_video_options, probe_nvenc, redact_url, resolve_profile)
from broadcast_engine.pacing import MonotonicFramePacer

PCM = (np.sin(np.arange(1764) * 0.07) * 3000).astype(np.int16)


def make_frame(i: int = 0) -> np.ndarray:
    f = np.empty((1920, 1080, 3), dtype=np.uint8)
    f[:] = np.linspace(30, 200, 1920, dtype=np.uint8)[:, None, None]
    f[:, :, 1] = 90
    f[300:900, (i * 9) % 900:(i * 9) % 900 + 120] = (30, 60, 240)       # khối chuyển động
    return f


def run_ticks(p: FFmpegNvencPusher, n: int, on_tick=None) -> MonotonicFramePacer:  # type: ignore[no-untyped-def]
    pacer = MonotonicFramePacer()
    pacer.start()
    frame = make_frame()
    for i in range(n):
        pacer.wait_next()
        frame[300:900, :120] = (i * 5 % 255, 60, 240)
        p.push(frame, PCM)
        if on_tick:
            on_tick(i)
    pacer.stop()
    return pacer


def probe(path: Path) -> dict:
    with av.open(str(path)) as c:
        v, a = c.streams.video[0], c.streams.audio[0]
        info = {"codec": v.codec_context.name, "w": v.width, "h": v.height, "fps": float(v.average_rate),
                "acodec": a.codec_context.name, "arate": a.rate, "ach": a.codec_context.channels,
                "duration": float(c.duration) / 1e6 if c.duration else 0.0, "size": path.stat().st_size}
        vp = ap = 0
        keys: list[float] = []
        for pkt in c.demux():
            if pkt.size == 0:
                continue
            if pkt.stream.type == "video":
                vp += 1
                if pkt.is_keyframe:
                    keys.append(float(pkt.pts * pkt.time_base))
            else:
                ap += 1
        info.update(video_packets=vp, audio_packets=ap, keyframes=keys)
    return info


# ----------------------------------------------------------------------------- thuần
def test_video_options_cpu_cbr_and_gop() -> None:
    o = build_video_options("cpu", VideoConfig(bitrate_kbps=4000, x264_preset="ultrafast"))
    assert o["preset"] == "ultrafast" and o["tune"] == "zerolatency" and o["bf"] == "0"
    assert o["b"] == o["maxrate"] == o["bufsize"] == "4000000"
    assert o["g"] == o["keyint_min"] == "50" and o["sc_threshold"] == "0"
    assert "nal-hrd=cbr" in o["x264-params"] and "keyint=50" in o["x264-params"] and "scenecut=0" in o["x264-params"]


def test_video_options_gpu_nvenc_same_cbr_and_gop() -> None:
    o = build_video_options("gpu", VideoConfig(bitrate_kbps=4500, nvenc_preset="p5"))
    assert o["preset"] == "p5" and o["rc"] == "cbr" and o["tune"] == "ll" and o["zerolatency"] == "1"
    assert o["g"] == "50" and o["forced-idr"] == "1" and o["bf"] == "0"
    assert o["b"] == o["maxrate"] == o["bufsize"] == "4500000"

    vt = build_video_options("gpu", VideoConfig(bitrate_kbps=4000, gop_frames=50), codec="h264_videotoolbox")
    assert vt["b"] == vt["maxrate"] == vt["bufsize"] == "4000000"
    assert vt["g"] == "50" and vt["realtime"] == "true" and vt["allow_sw"] == "1"


def test_redact_url_hides_stream_key_everywhere() -> None:
    assert redact_url("rtmp://live-push.shopee.vn/live/sk_live_ABC123") == "rtmp://live-push.shopee.vn/live/***"
    msg = redact_url("Connection refused: rtmps://h:443/app/SECRETKEY?x=1 (errno 111)")
    assert "SECRETKEY" not in msg and "rtmps://h:443/app/***" in msg
    assert redact_url("C:/tmp/out.flv") == "C:/tmp/out.flv"
    assert NvencRtmpPusher is FFmpegNvencPusher


def test_profile_auto_matches_real_probe() -> None:
    ok, why = probe_nvenc()
    p = resolve_profile("auto")
    assert (p.name == "gpu") == ok and p.nvenc_available == ok and p.codec == ("h264_nvenc" if ok else "libx264")
    cpu = resolve_profile("cpu")
    assert cpu.name == "cpu" and cpu.codec == "libx264"
    gpu = resolve_profile("gpu")
    assert gpu.name == "gpu" and gpu.nvenc_available == ok
    if not ok:
        assert why                                                    # lý do thật được ghi lại
    with pytest.raises(ValueError):
        resolve_profile("tpu")


# ----------------------------------------------------------------------------- encode thật
def test_encodes_3_seconds_to_flv_with_correct_codecs(tmp_path: Path) -> None:
    out = tmp_path / "dry.flv"
    p = FFmpegNvencPusher(PusherConfig(sink=str(out), profile="cpu", video=VideoConfig(bitrate_kbps=4000)))
    p.start()
    pacer = run_ticks(p, 75)
    assert p.stop(drain=True)
    st = pacer.stats()
    info = probe(out)
    print(f"\n[pusher 3s] {info}  encoded={p.frames_encoded} dropped={p.encoder_dropped} "
          f"max_push_ms={p.max_push_ms:.2f} measured_kbps_last={p.measured_bitrate_kbps:.0f} pacer_p99={st.lateness_p99_ms:.2f}ms "
          f"av_sync_ms={p.av_sync_error_ms:.3f}")
    assert info["codec"] == "h264" and (info["w"], info["h"]) == (1080, 1920) and info["fps"] == 25.0
    assert info["acodec"] == "aac" and info["arate"] == 44100 and info["ach"] == 2
    assert 2.8 <= info["duration"] <= 3.4
    assert p.encoder_dropped == 0 and p.frames_encoded == 75 and info["video_packets"] == 75
    k = info["keyframes"]
    assert len(k) == 2 and abs((k[1] - k[0]) - 2.0) < 0.002          # GOP = 50 khung = 2 s (lệch pha 23 ms do composition offset của FLV)
    kbps = info["size"] * 8 / info["duration"] / 1000
    assert 3000 <= kbps <= 5500, kbps
    assert abs(p.av_sync_error_ms) < 1.0
    assert p.max_push_ms < 20.0
    assert p.state == BroadcastState.STOPPED


def test_mp4_and_ts_sinks_work(tmp_path: Path) -> None:
    for ext in (".mp4", ".ts"):
        out = tmp_path / f"dry{ext}"
        p = FFmpegNvencPusher(PusherConfig(sink=str(out), profile="cpu", video=VideoConfig(width=540, height=960,
                                                                                            bitrate_kbps=1500)))
        p.start()
        f = np.zeros((960, 540, 3), np.uint8)
        for i in range(30):
            f[:, i * 10:i * 10 + 40] = 200
            p.push(f, PCM)
            time.sleep(0.01)
        assert p.stop()
        info = probe(out)
        assert info["codec"] == "h264" and (info["w"], info["h"]) == (540, 960), ext


def test_push_never_blocks_and_drops_oldest_when_writer_is_stalled(tmp_path: Path) -> None:
    out = tmp_path / "stall.flv"
    cfg = PusherConfig(sink=str(out), profile="cpu", reconnect=ReconnectConfig(5.0, 5.0, 3), queue_frames=25)
    p = FFmpegNvencPusher(cfg)
    p.start()
    p.push(make_frame(), PCM)
    time.sleep(0.5)
    p.inject_fault()
    p.push(make_frame(), PCM)                                         # writer nhận lỗi -> RECONNECTING (chờ 5 s)
    for _ in range(100):
        if p.state == BroadcastState.RECONNECTING:
            break
        time.sleep(0.02)
    assert p.state == BroadcastState.RECONNECTING and p.reconnect_attempt == 1
    f = make_frame()
    times = []
    for _ in range(100):
        t0 = time.perf_counter()
        assert p.push(f, PCM)
        times.append(time.perf_counter() - t0)
    assert max(times) < 0.050, max(times)
    assert p.queue_depth <= 25
    assert p.encoder_dropped >= 70                                    # 100 khung đẩy vào hàng đợi 25 => bỏ khung CŨ NHẤT
    t0 = time.perf_counter()
    assert p.stop(drain=False, timeout=5)
    assert time.perf_counter() - t0 < 4.0                             # stop ngắt được đợi backoff


def test_fault_injection_reconnects_new_segment_while_pacer_keeps_ticking(tmp_path: Path) -> None:
    out = tmp_path / "live.flv"
    states: list[tuple[BroadcastState, int]] = []
    errors: list[tuple[EngineErrorCode, bool]] = []
    cfg = PusherConfig(sink=str(out), profile="cpu", reconnect=ReconnectConfig(1.0, 2.0, 5))
    p = FFmpegNvencPusher(cfg, on_state=lambda s, a: states.append((s, a)), on_error=lambda c, m, f: errors.append((c, f)))
    p.start()
    t0 = time.perf_counter()
    pacer = run_ticks(p, 175, on_tick=lambda i: p.simulate_broken_pipe() if i == 50 else None)
    elapsed = time.perf_counter() - t0
    assert p.stop(timeout=15)
    st = pacer.stats()
    seg0, seg1 = out, tmp_path / "live_seg1.flv"
    print(f"\n[fault] states={[(s.value, a) for s, a in states]} elapsed={elapsed:.3f}s ticks={st.ticks} "
          f"lateness p50={st.lateness_p50_ms:.3f} p99={st.lateness_p99_ms:.3f} max={st.lateness_max_ms:.3f}ms "
          f"skipped={st.frames_skipped} max_push_ms={p.max_push_ms:.2f} dropped={p.encoder_dropped}")
    names = [s for s, _ in states]
    assert names[:3] == [BroadcastState.STARTING, BroadcastState.LIVE, BroadcastState.RECONNECTING]
    assert (BroadcastState.RECONNECTING, 1) in states
    assert BroadcastState.LIVE in names[names.index(BroadcastState.RECONNECTING):]
    assert p.reconnect_attempt == 0 and p.sessions_opened == 2
    assert errors == [(EngineErrorCode.RTMP_DISCONNECTED, False)]
    # vòng tick KHÔNG bị ảnh hưởng: 175 tick đúng 7.0 s, không bỏ khung, push không chặn
    assert abs(elapsed - 174 * 0.04) < 0.15
    assert st.frames_skipped == 0 and st.ticks == 175
    assert st.lateness_max_ms < 40.0, st.lateness_max_ms
    assert p.max_push_ms < 30.0
    a, b = probe(seg0), probe(seg1)
    assert a["codec"] == b["codec"] == "h264" and (b["w"], b["h"]) == (1080, 1920)
    assert a["video_packets"] >= 45 and b["video_packets"] >= 50       # cả hai đoạn đều tiếp tục có dữ liệu
    assert a["acodec"] == b["acodec"] == "aac"


def test_failed_after_max_attempts_reports_fatal_and_never_leaks_key(tmp_path: Path, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    errs: list[tuple[EngineErrorCode, str, bool]] = []
    states: list[BroadcastState] = []
    cfg = PusherConfig(sink="rtmp://127.0.0.1:1/live/SUPERSECRETKEY42", profile="cpu",
                       reconnect=ReconnectConfig(0.05, 0.1, 2), open_timeout_s=2.0)
    p = FFmpegNvencPusher(cfg, on_state=lambda s, a: states.append(s), on_error=lambda c, m, f: errs.append((c, m, f)))
    p.start()
    try:
        for _ in range(600):
            if p.state == BroadcastState.FAILED:
                break
            time.sleep(0.02)
        assert p.state == BroadcastState.FAILED
    finally:
        assert p.stop()
    assert errs[-1][0] == EngineErrorCode.RTMP_CONNECT_FAILED and errs[-1][2] is True
    assert all(c == EngineErrorCode.RTMP_CONNECT_FAILED for c, _, _ in errs)
    assert BroadcastState.RECONNECTING in states and states[-1] in (BroadcastState.FAILED, BroadcastState.STOPPED)
    blob = " ".join(m for _, m, _ in errs) + caplog.text
    assert "SUPERSECRETKEY42" not in blob


def test_thread_is_joined_and_pool_released(tmp_path: Path) -> None:
    before = {t.name for t in threading.enumerate()}
    p = FFmpegNvencPusher(PusherConfig(sink=str(tmp_path / "x.flv"), profile="cpu"))
    p.start()
    assert "avlive-pusher" in {t.name for t in threading.enumerate()}
    p.push(make_frame(), PCM)
    assert p.stop()
    assert {t.name for t in threading.enumerate()} == before
    assert p.push(make_frame(), PCM) is False                          # sau stop không nhận thêm
