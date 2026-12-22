"""MonotonicFramePacer — lập lịch khung hình theo *deadline tuyệt đối* (SRS FR-S2.3.1).

Nguyên tắc
----------
* ``deadline_n = t0 + n * interval`` (mặc định 40 ms). Không bao giờ cộng dồn ``sleep(40ms)`` nên
  không có trôi (drift): sai số của khung n không ảnh hưởng khung n+1.
* Chờ lai: ngủ thô (``sleep``) tới còn ``spin_ns + coarse_margin_ns`` rồi quay vòng (spin) phần
  còn lại để đạt độ chính xác dưới mili-giây. Trên Windows bật ``timeBeginPeriod(1)`` khi ``start()``
  và trả lại khi ``stop()``.
* Resync: nếu một tick trễ hơn ``resync_threshold_frames`` (mặc định 3) khung thì nhảy bỏ các khung
  đã lỡ để bắt kịp lịch gốc (``frames_skipped``), thay vì chạy dồn dập vô hạn.
* Đồng hồ và hàm ngủ có thể tiêm (inject) để test xác định (deterministic).
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from .. import FRAME_INTERVAL_NS


@dataclass(frozen=True, slots=True)
class FrameTick:
    """Kết quả của một lần ``wait_next``."""

    index: int          #: chỉ số khung (tính cả khung bị bỏ, tức là ~ thời gian thực / 40 ms)
    deadline_ns: int    #: deadline tuyệt đối (đồng hồ perf_counter_ns) của khung này
    lateness_ns: int    #: thời điểm thực tế trả về - deadline_ns (>= 0)
    skipped: int        #: số khung bị bỏ ngay trước tick này do resync


@dataclass(frozen=True, slots=True)
class PacerStats:
    ticks: int
    frames_skipped: int
    lateness_p50_ms: float
    lateness_p99_ms: float
    lateness_max_ms: float
    fps_actual: float
    window: int


class WindowsTimerResolution:
    """Context manager: timeBeginPeriod(period_ms) / ưu tiên lịch real-time trên Windows; ngoài Windows không làm gì."""

    def __init__(self, period_ms: int = 1) -> None:
        self._period = period_ms
        self._active = False
        self._saved_cls: tuple[int, int] | None = None
        self._saved_tprio: int | None = None

    @staticmethod
    def _k32():  # type: ignore[no-untyped-def]
        import ctypes.wintypes as w

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        k32.GetCurrentProcess.argtypes = []
        k32.GetCurrentProcess.restype = w.HANDLE
        k32.GetCurrentThread.argtypes = []
        k32.GetCurrentThread.restype = w.HANDLE
        k32.GetPriorityClass.argtypes = [w.HANDLE]
        k32.GetPriorityClass.restype = w.DWORD
        k32.SetPriorityClass.argtypes = [w.HANDLE, w.DWORD]
        k32.SetPriorityClass.restype = w.BOOL
        k32.GetThreadPriority.argtypes = [w.HANDLE]
        k32.GetThreadPriority.restype = ctypes.c_int
        k32.SetThreadPriority.argtypes = [w.HANDLE, ctypes.c_int]
        k32.SetThreadPriority.restype = w.BOOL
        k32.SetProcessInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        k32.SetProcessInformation.restype = w.BOOL
        return k32

    def begin(self) -> bool:
        if sys.platform != "win32" or self._active:
            return self._active
        try:
            # Windows 11 bỏ qua timeBeginPeriod ở tiến trình nền trừ khi tắt PowerThrottling (0x1|0x4)
            try:
                k32 = self._k32()
                proc_h = k32.GetCurrentProcess()
                thr_h = k32.GetCurrentThread()

                class _PowerThrottlingState(ctypes.Structure):
                    _fields_ = [
                        ("Version", ctypes.c_uint32),
                        ("ControlMask", ctypes.c_uint32),
                        ("StateMask", ctypes.c_uint32),
                    ]

                pts = _PowerThrottlingState(1, 0x1 | 0x4, 0)
                k32.SetProcessInformation(proc_h, 4, ctypes.byref(pts), ctypes.sizeof(pts))
                prev_tprio = int(k32.GetThreadPriority(thr_h))
                if prev_tprio != 2 and k32.SetThreadPriority(thr_h, 2):
                    self._saved_tprio = prev_tprio
                prev_cls = int(k32.GetPriorityClass(proc_h))
                if prev_cls in (0x20, 0x8000) and k32.SetPriorityClass(proc_h, 0x80):
                    self._saved_cls = (int(proc_h), prev_cls)
            except (OSError, AttributeError):
                pass
            res = ctypes.windll.winmm.timeBeginPeriod(self._period)  # type: ignore[attr-defined]
            self._active = res == 0  # TIMERR_NOERROR
        except (OSError, AttributeError):  # pragma: no cover - môi trường lạ
            self._active = False
        return self._active

    def end(self) -> None:
        if self._saved_tprio is not None:
            try:
                k32 = self._k32()
                k32.SetThreadPriority(k32.GetCurrentThread(), self._saved_tprio)
            except (OSError, AttributeError):
                pass
            self._saved_tprio = None
        if self._saved_cls is not None:
            try:
                import ctypes.wintypes as w

                proc_h, prev_cls = self._saved_cls
                self._k32().SetPriorityClass(w.HANDLE(proc_h), prev_cls)
            except (OSError, AttributeError):
                pass
            self._saved_cls = None
        if self._active:
            try:
                ctypes.windll.winmm.timeEndPeriod(self._period)  # type: ignore[attr-defined]
            finally:
                self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def __enter__(self) -> "WindowsTimerResolution":
        self.begin()
        return self

    def __exit__(self, *exc: object) -> None:
        self.end()


class MonotonicFramePacer:
    """Bộ nhịp 25 FPS. Gọi ``start()`` rồi lặp ``wait_next()`` trên MỘT thread."""

    def __init__(
        self,
        interval_ns: int = FRAME_INTERVAL_NS,
        *,
        clock: Callable[[], int] = time.perf_counter_ns,
        sleeper: Callable[[float], None] = time.sleep,
        spin_hint: Callable[[], None] | None = None,
        ring_size: int = 250,
        resync_threshold_frames: int = 3,
        spin_ns: int = 1_500_000,
        coarse_margin_ns: int = 1_000_000,
        manage_timer_resolution: bool = True,
    ) -> None:
        if interval_ns <= 0:
            raise ValueError("interval_ns phải > 0")
        self._interval = interval_ns
        self._clock = clock
        self._sleeper = sleeper
        self._spin_hint = spin_hint
        self._resync = resync_threshold_frames
        self._spin_ns = spin_ns
        self._coarse_margin_ns = coarse_margin_ns
        self._ring_size = ring_size
        self._lateness: deque[int] = deque(maxlen=ring_size)
        self._stamps: deque[int] = deque(maxlen=ring_size)
        self._lock = threading.Lock()
        self._timer = WindowsTimerResolution(1) if manage_timer_resolution else None
        self._t0 = 0
        self._next_index = 0
        self._started = False
        self._ticks = 0
        self._frames_skipped = 0

    # ------------------------------------------------------------------ lifecycle
    @property
    def interval_ns(self) -> int:
        return self._interval

    @property
    def frames_skipped(self) -> int:
        return self._frames_skipped

    @property
    def ticks(self) -> int:
        return self._ticks

    @property
    def t0_ns(self) -> int:
        return self._t0

    def start(self) -> None:
        """Đặt t0 = bây giờ (deadline khung 0 = t0) và bật độ phân giải timer 1 ms (Windows)."""
        if self._timer is not None:
            self._timer.begin()
        with self._lock:
            self._lateness.clear()
            self._stamps.clear()
            self._ticks = 0
            self._frames_skipped = 0
            self._next_index = 0
            self._t0 = self._clock()
            self._started = True

    def stop(self) -> None:
        self._started = False
        if self._timer is not None:
            self._timer.end()

    # ------------------------------------------------------------------ core
    def wait_next(self) -> FrameTick:
        """Chặn tới deadline của khung kế tiếp rồi trả ``FrameTick``."""
        if not self._started:
            raise RuntimeError("pacer chưa start()")
        clock = self._clock
        n = self._next_index
        deadline = self._t0 + n * self._interval

        remaining = deadline - clock()
        if remaining > 0:
            coarse = remaining - self._spin_ns - self._coarse_margin_ns
            if coarse > 0:
                self._sleeper(coarse / 1e9)
            # spin phần còn lại (giữ GIL rất ngắn, tối đa ~spin_ns + margin)
            hint = self._spin_hint
            while clock() < deadline:
                if hint is not None:
                    hint()

        now = clock()
        raw_lateness = max(0, now - deadline)
        skipped = 0
        if raw_lateness > self._resync * self._interval:
            # khung n..n+skipped-1 đã lỡ hoàn toàn; trả về khung gần nhất chưa trôi qua
            skipped = raw_lateness // self._interval
            n += skipped
            deadline = self._t0 + n * self._interval
        lateness = max(0, now - deadline)

        with self._lock:
            self._lateness.append(raw_lateness)  # p99 phản ánh độ trễ THẬT của khung được lên lịch
            self._stamps.append(now)
            self._ticks += 1
            self._frames_skipped += skipped
        self._next_index = n + 1
        return FrameTick(index=n, deadline_ns=deadline, lateness_ns=lateness, skipped=skipped)

    # ------------------------------------------------------------------ stats
    def stats(self) -> PacerStats:
        with self._lock:
            lat = list(self._lateness)
            stamps = list(self._stamps)
            ticks = self._ticks
            skipped = self._frames_skipped
        if not lat:
            return PacerStats(ticks, skipped, 0.0, 0.0, 0.0, 0.0, 0)
        srt = sorted(lat)
        p50 = srt[(len(srt) - 1) // 2]
        p99 = srt[min(len(srt) - 1, int(0.99 * len(srt)))]
        fps = 0.0
        if len(stamps) >= 2 and stamps[-1] > stamps[0]:
            fps = (len(stamps) - 1) * 1e9 / (stamps[-1] - stamps[0])
        return PacerStats(ticks, skipped, p50 / 1e6, p99 / 1e6, srt[-1] / 1e6, fps, len(lat))
