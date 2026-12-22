from __future__ import annotations

import time

import pytest

from broadcast_engine import FRAME_INTERVAL_NS
from broadcast_engine.pacing import FrameTick, MonotonicFramePacer

MS = 1_000_000


class FakeClock:
    """Đồng hồ giả: sleeper luôn ngủ QUÁ ``overshoot_ns`` (mô phỏng jitter của OS)."""

    def __init__(self, overshoot_ns: int = 700_000) -> None:
        self.now = 10_000_000_000
        self.overshoot = overshoot_ns
        self.sleeps: list[float] = []

    def clock(self) -> int:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += int(seconds * 1e9) + self.overshoot

    def hint(self) -> None:
        self.now += 1_000   # mỗi vòng spin tốn 1 us


def make(fc: FakeClock, **kw) -> MonotonicFramePacer:  # type: ignore[no-untyped-def]
    return MonotonicFramePacer(clock=fc.clock, sleeper=fc.sleep, spin_hint=fc.hint, manage_timer_resolution=False, **kw)


def test_requires_start() -> None:
    p = make(FakeClock())
    with pytest.raises(RuntimeError):
        p.wait_next()


def test_absolute_deadlines_do_not_drift_despite_sleep_overshoot() -> None:
    fc = FakeClock(overshoot_ns=700_000)
    p = make(fc)
    p.start()
    t0 = fc.now
    ticks: list[FrameTick] = [p.wait_next() for _ in range(1000)]
    assert [t.index for t in ticks] == list(range(1000))
    for t in ticks:
        assert t.deadline_ns == t0 + t.index * FRAME_INTERVAL_NS      # deadline tuyệt đối, không cộng dồn
        assert 0 <= t.lateness_ns < 100_000                           # < 0.1 ms (spin bù phần ngủ quá)
    # thời gian trôi qua = đúng 999 chu kỳ (không trôi dù mỗi lần ngủ quá 0.7 ms)
    assert abs((fc.now - t0) - 999 * FRAME_INTERVAL_NS) < 1 * MS
    st = p.stats()
    assert st.frames_skipped == 0 and st.ticks == 1000
    assert st.lateness_p99_ms < 0.1
    assert abs(st.fps_actual - 25.0) < 0.05


def test_late_within_threshold_catches_up_without_skipping() -> None:
    fc = FakeClock()
    p = make(fc)
    p.start()
    for _ in range(5):
        p.wait_next()
    fc.now += 100 * MS                      # công việc quá lâu: 100 ms = 2.5 khung < 3 khung
    t5 = p.wait_next()
    assert t5.index == 5 and t5.skipped == 0
    assert t5.lateness_ns > 55 * MS         # 100ms - 40ms
    t6 = p.wait_next()
    t7 = p.wait_next()                      # đã bắt kịp lịch gốc -> chạy dồn rồi ổn định
    assert (t6.index, t7.index) == (6, 7)
    assert p.frames_skipped == 0
    for _ in range(5):
        t = p.wait_next()
    assert t.lateness_ns < 1 * MS


def test_resync_skips_frames_when_more_than_three_frames_late() -> None:
    fc = FakeClock()
    p = make(fc)
    p.start()
    t0 = fc.now
    for _ in range(3):
        p.wait_next()                                    # chỉ số 0,1,2 ; now ~ t0 + 80ms
    fc.now += 250 * MS                                   # trễ ~ 6 khung
    t = p.wait_next()                                    # khung 3 (deadline t0+120ms) trễ 210 ms
    assert t.skipped == 5
    assert t.index == 3 + 5
    assert t.deadline_ns == t0 + 8 * FRAME_INTERVAL_NS   # vẫn bám lịch gốc t0 + n*40ms
    assert 0 <= t.lateness_ns < FRAME_INTERVAL_NS
    assert p.frames_skipped == 5
    nxt = p.wait_next()
    assert nxt.index == 9 and nxt.skipped == 0           # không bỏ thêm


def test_stats_ring_is_bounded_and_p99_correct() -> None:
    fc = FakeClock(overshoot_ns=0)
    p = make(fc, ring_size=250)
    p.start()
    for i in range(400):
        if i % 100 == 99:
            fc.now += 3 * FRAME_INTERVAL_NS - MS    # lệch 2 khung+ nhưng < ngưỡng resync
        p.wait_next()
    st = p.stats()
    assert st.window == 250
    assert st.ticks == 400
    assert st.lateness_max_ms > 50.0                # có đợt trễ ~ 80 ms
    assert st.lateness_p99_ms >= st.lateness_p50_ms


@pytest.mark.slow
def test_real_clock_250_ticks_no_drift() -> None:
    p = MonotonicFramePacer()
    p.start()
    t_start = time.perf_counter()
    last = None
    for _ in range(250):
        last = p.wait_next()
    t_end = time.perf_counter()
    p.stop()
    assert last is not None and last.index == 249
    elapsed = t_end - t_start
    # 250 tick: tick đầu ngay lập tức, tick cuối ở t0 + 249*40 ms = 9.96 s => elapsed ~ 9.96 s ; +40ms = 10.0 s
    assert abs((elapsed + 0.040) - 10.0) < 0.050, elapsed
    st = p.stats()
    print(f"\n[pacer real-clock] elapsed={elapsed:.4f}s  p50={st.lateness_p50_ms:.3f}ms "
          f"p99={st.lateness_p99_ms:.3f}ms max={st.lateness_max_ms:.3f}ms fps={st.fps_actual:.3f} skipped={st.frames_skipped}")
    assert st.frames_skipped == 0
    assert st.lateness_p99_ms < 5.0
