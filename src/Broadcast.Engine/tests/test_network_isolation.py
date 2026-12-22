"""Hồi quy DEFECT A: mọi thao tác kết nối/ghi mạng KHÔNG được làm trễ thread tick (GIL), kể cả khi đích bị từ chối,
bị "black-hole", hoặc nhận TCP rồi im lặng. Kèm test đường vui qua RTMP thật (ffmpeg CLI làm máy chủ nghe nếu có)."""
from __future__ import annotations

import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import av
import numpy as np
import pytest
from avlive_contracts.enums import BroadcastState, EngineErrorCode, EngineType

import helpers
from broadcast_engine.engine import BroadcastEngine, EngineConfig
from broadcast_engine.output import FFmpegNvencPusher, PusherConfig, ReconnectConfig, VideoConfig
from broadcast_engine.output.profile import resolve_profile
from broadcast_engine.pacing import MonotonicFramePacer

PCM = (np.sin(np.arange(1764) * 0.07) * 3000).astype(np.int16)
KEY = "SUPERSECRETKEY777"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class SilentServer:
    """Nhận TCP rồi im lặng mãi (handshake RTMP không bao giờ hoàn tất)."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.conns: list[socket.socket] = []
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self) -> None:
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.conns.append(c)

    def close(self) -> None:
        self.sock.close()
        for c in self.conns:
            c.close()


class TickLoop:
    """Thread tick giả: pacer 25 fps + push() như Engine; đo lateness trong lúc pusher hỏng."""

    def __init__(self, pusher: FFmpegNvencPusher, seconds: float) -> None:
        self.p, self.seconds = pusher, seconds
        self.pacer = MonotonicFramePacer()
        self.thread = threading.Thread(target=self._run, name="fake-tick")

    def _run(self) -> None:
        from broadcast_engine.engine import _restore_priority_class, _set_thread_priority_high

        saved = _set_thread_priority_high()
        frame = np.full((1920, 1080, 3), 90, np.uint8)
        self.pacer.start()
        try:
            n = int(self.seconds * 25)
            for i in range(n):
                self.pacer.wait_next()
                frame[300:900, (i * 7) % 900:(i * 7) % 900 + 100] = 200
                self.p.push(frame, PCM)
        finally:
            self.pacer.stop()
            _restore_priority_class(saved)

    def run(self) -> None:
        self.thread.start()
        self.thread.join()


def run_against(url: str, seconds: float, open_timeout: float = 2.0, attempts: int = 3):  # type: ignore[no-untyped-def]
    states: list[tuple[BroadcastState, int]] = []
    errors: list[tuple[EngineErrorCode, str, bool]] = []
    cfg = PusherConfig(sink=url, profile="cpu", reconnect=ReconnectConfig(0.5, 1.0, attempts), open_timeout_s=open_timeout)
    p = FFmpegNvencPusher(cfg, on_state=lambda s, a: states.append((s, a)), on_error=lambda c, m, f: errors.append((c, m, f)))
    t0 = time.perf_counter()
    p.start()
    start_ms = (time.perf_counter() - t0) * 1000
    loop = TickLoop(p, seconds)
    loop.run()
    t1 = time.perf_counter()
    assert p.stop(drain=False, timeout=15)
    stop_s = time.perf_counter() - t1
    return p, loop.pacer.stats(), states, errors, start_ms, stop_s


def assert_ticks_healthy(st, label: str) -> None:  # type: ignore[no-untyped-def]
    print(f"\n[{label}] ticks={st.ticks} lateness p50={st.lateness_p50_ms:.3f} p99={st.lateness_p99_ms:.3f} "
          f"max={st.lateness_max_ms:.3f}ms skipped={st.frames_skipped} fps={st.fps_actual:.3f}")
    assert st.frames_skipped == 0
    assert st.lateness_max_ms < 10.0, st.lateness_max_ms
    assert abs(st.fps_actual - 25.0) < 0.3


def no_relay_leftovers() -> bool:
    return not [t for t in threading.enumerate() if t.name.startswith("avlive-relay") or t.name == "avlive-pusher"]


def test_refused_port_does_not_stall_ticks_and_reports_connect_failed() -> None:
    port = free_port()                                               # không ai nghe -> bị từ chối
    p, st, states, errors, start_ms, stop_s = run_against(f"rtmp://127.0.0.1:{port}/live/{KEY}", 8.0)
    assert_ticks_healthy(st, "refused")
    assert start_ms < 200                                            # start() trả về ngay
    names = [s for s, _ in states]
    assert BroadcastState.RECONNECTING in names and BroadcastState.LIVE not in names
    assert errors and all(c == EngineErrorCode.RTMP_CONNECT_FAILED for c, _, _ in errors)
    assert KEY not in " ".join(m for _, m, _ in errors)
    assert p.max_push_ms < 30
    assert no_relay_leftovers()


def test_black_hole_target_does_not_stall_ticks() -> None:
    p, st, states, errors, start_ms, stop_s = run_against(f"rtmp://10.255.255.1/live/{KEY}", 9.0, open_timeout=2.0)
    assert_ticks_healthy(st, "black-hole 10.255.255.1")
    assert start_ms < 200 and stop_s < 6.0
    assert errors and all(c == EngineErrorCode.RTMP_CONNECT_FAILED for c, _, _ in errors)
    assert KEY not in " ".join(m for _, m, _ in errors)
    assert no_relay_leftovers()


def test_silent_server_hangs_handshake_but_ticks_stay_healthy_and_stop_is_fast() -> None:
    srv = SilentServer()
    try:
        p, st, states, errors, start_ms, stop_s = run_against(f"rtmp://127.0.0.1:{srv.port}/live/{KEY}", 8.0,
                                                              open_timeout=2.0, attempts=5)
        assert_ticks_healthy(st, "silent server")
        assert stop_s < 6.0
        assert errors and errors[0][0] == EngineErrorCode.RTMP_CONNECT_FAILED          # watchdog giết relay treo
        assert no_relay_leftovers()
    finally:
        srv.close()


def test_stop_during_hung_connect_joins_quickly_and_kills_child() -> None:
    srv = SilentServer()
    try:
        cfg = PusherConfig(sink=f"rtmp://127.0.0.1:{srv.port}/live/{KEY}", profile="cpu", open_timeout_s=30.0,
                           reconnect=ReconnectConfig(1.0, 2.0, 5))
        p = FFmpegNvencPusher(cfg)
        p.start()
        for i in range(30):
            p.push(np.zeros((1920, 1080, 3), np.uint8), PCM)
            time.sleep(0.04)
        t0 = time.perf_counter()
        assert p.stop(drain=False, timeout=15)
        assert time.perf_counter() - t0 < 8.0                         # không đợi hết 30 s timeout kết nối
        assert no_relay_leftovers()
    finally:
        srv.close()


def test_engine_start_broadcast_acks_promptly_and_tick_loop_survives_unreachable_rtmp(tmp_path: Path, avpkg_dir: Path) -> None:
    """Tái hiện Gate5 ở mức Engine: START_BROADCAST không dry-run tới 127.0.0.1:1."""
    from avlive_contracts import ipc

    eng = BroadcastEngine(EngineConfig(profile=resolve_profile("cpu"), lipsync_mode="baseline", tts_prefer="synthetic",
                                       x264_preset="ultrafast", verify_avpkg=False))
    (tmp_path / "data").mkdir()
    eng.start()
    eng.attach_session(helpers.SHOP, str(tmp_path / "data"))
    try:
        eng.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
        time.sleep(1.0)
        cmd = helpers.start_cmd()
        cmd = cmd.model_copy(update={"rtmp_url": "rtmp://127.0.0.1:1/live", "stream_key": KEY})
        assert isinstance(cmd, ipc.StartBroadcast)
        t0 = time.perf_counter()
        eng.start_broadcast(cmd)
        assert time.perf_counter() - t0 < 0.5
        time.sleep(9.0)
        m = eng.detailed_metrics()
        s = eng.snapshot_stats()
        print(f"\n[engine vs unreachable rtmp] fps={s['fps_actual']:.3f} p99={m['lateness_p99_ms']:.3f}ms "
              f"max={m['lateness_max_ms']:.3f}ms skipped={m['frames_skipped']} dropped={s['frames_dropped']} state={m['pusher_state']}")
        assert m["frames_skipped"] == 0 and m["lateness_max_ms"] < 10.0
        assert 24.5 <= s["fps_actual"] <= 25.5
        assert m["pusher_state"] in ("RECONNECTING", "STARTING", "FAILED")
    finally:
        assert eng.shutdown(2000) == []
    assert no_relay_leftovers()


# ----------------------------------------------------------------------------- đường vui: RTMP thật qua ffmpeg CLI
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="không có ffmpeg CLI để làm máy chủ RTMP nghe")
def test_happy_path_real_rtmp_through_relay_process(tmp_path: Path) -> None:
    port = free_port()
    out = tmp_path / "received.flv"
    srv = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-listen", "1", "-i",
                            f"rtmp://127.0.0.1:{port}/live/{KEY}", "-c", "copy", "-f", "flv", str(out)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        time.sleep(1.0)                                              # đợi ffmpeg bắt đầu nghe
        states: list[BroadcastState] = []
        cfg = PusherConfig(sink=f"rtmp://127.0.0.1:{port}/live/{KEY}", profile="cpu", open_timeout_s=10.0,
                           video=VideoConfig(x264_preset="ultrafast"), reconnect=ReconnectConfig(1.0, 2.0, 3))
        p = FFmpegNvencPusher(cfg, on_state=lambda s, a: states.append(s))
        p.start()
        loop = TickLoop(p, 8.0)
        loop.run()
        st = loop.pacer.stats()
        assert BroadcastState.LIVE in states
        assert p.stop(drain=True, timeout=20)
        srv.wait(timeout=20)
    finally:
        if srv.poll() is None:
            srv.kill()
    assert_ticks_healthy(st, "happy rtmp")
    with av.open(str(out)) as c:
        v, a = c.streams.video[0], c.streams.audio[0]
        assert (v.codec_context.name, v.width, v.height) == ("h264", 1080, 1920)
        assert a.codec_context.name == "aac" and a.rate == 44100
        dur = float(c.duration) / 1e6
        n = sum(1 for pkt in c.demux(video=0) if pkt.size)
    print(f"[happy rtmp] received duration={dur:.2f}s video_packets={n} (đẩy 8 s)")
    assert 4.0 <= dur <= 9.0 and n >= 90
    assert no_relay_leftovers()
