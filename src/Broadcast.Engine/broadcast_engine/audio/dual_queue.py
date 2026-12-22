"""DualAudioQueue = BaseScriptQueue + PriorityInterruptQueue (SRS FR-S2.3.2).

Hành vi
-------
* PCM nội bộ 44.1 kHz mono int16; mỗi tick ``pull`` đúng 1764 mẫu (40 ms).
* BaseScript phát theo từng câu (3-5 s). Khi có ENQUEUE_INTERRUPT_SPEECH:
  câu base HIỆN TẠI phát cho hết (chỉ cắt ở ranh giới câu) -> filler (nếu có, ~1 s) phát ngay
  trong lúc TTS câu trả lời được tổng hợp ở worker thread và đẩy dần vào ``StreamingPcmSource``
  -> câu trả lời -> quay lại câu base kế tiếp.
* Nếu TTS chưa sẵn sàng khi filler kết thúc: phát im lặng (BGM do mixer lo), KHÔNG chặn tick.
* Trong hàng đợi ngắt: DIRECTOR_WHISPER ở đầu (không filler) > P0 > P1, FIFO trong cùng mức.
* ``pull`` O(1) (copy 1764 mẫu), không I/O, không chờ; mọi việc nặng ở worker thread.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import numpy as np
from avlive_contracts.enums import InterruptPriority, SpeechPhase, SpeechSource

from .. import SAMPLES_PER_TICK
from ..tts.engine import TtsEngine, stream_pcm44k
from ..tts.normalizer import normalize_vi
from ..tts.text_utils import split_script
from .cache import AudioCache
from .pcm_io import read_pcm_file

log = logging.getLogger("broadcast_engine.audio")

__all__ = ["ArrayPcmSource", "BaseScriptQueue", "BaseSentenceSpec", "DualAudioQueue", "InterruptJob",
           "InterruptQueueFull", "PriorityInterruptQueue", "SpeechEvent", "StreamingPcmSource"]


# ============================================================================ sự kiện
@dataclass(frozen=True, slots=True)
class SpeechEvent:
    source: SpeechSource
    phase: SpeechPhase
    sentence_id: str | None = None
    pin_index: int | None = None
    latency_ms: int | None = None     #: từ lúc nhận lệnh tới mẫu đầu tiên của lời nói này
    trace_id: str | None = None
    payload: Any = None               #: dữ liệu đính kèm lúc enqueue (scene_overlay, avatar_state, ...)


class InterruptQueueFull(Exception):
    """Hàng đợi ngắt lời đã đạt giới hạn tối đa."""


# ============================================================================ nguồn PCM
class PcmSource(Protocol):
    @property
    def available(self) -> int: ...
    @property
    def finished(self) -> bool: ...
    @property
    def error(self) -> str | None: ...
    def read_into(self, dest: np.ndarray, n: int) -> int: ...


class ArrayPcmSource:
    """Nguồn PCM từ mảng có sẵn (câu base, filler)."""

    __slots__ = ("_pcm", "_pos")

    def __init__(self, pcm: np.ndarray) -> None:
        self._pcm = pcm
        self._pos = 0

    @property
    def available(self) -> int:
        return self._pcm.shape[0] - self._pos

    @property
    def finished(self) -> bool:
        return self._pos >= self._pcm.shape[0]

    @property
    def error(self) -> str | None:
        return None

    def read_into(self, dest: np.ndarray, n: int) -> int:
        k = min(n, self._pcm.shape[0] - self._pos)
        if k > 0:
            dest[:k] = self._pcm[self._pos:self._pos + k]
            self._pos += k
        return max(k, 0)


class StreamingPcmSource:
    """Nguồn PCM được worker TTS đẩy dần vào (producer) và vòng tick đọc (consumer)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chunks: deque[np.ndarray] = deque()
        self._head = 0
        self._buffered = 0
        self._closed = False
        self._error: str | None = None
        self.total_fed = 0

    def feed(self, chunk: np.ndarray) -> None:
        if chunk.size == 0:
            return
        with self._lock:
            if self._closed:
                return
            self._chunks.append(chunk)
            self._buffered += chunk.shape[0]
            self.total_fed += chunk.shape[0]

    def close(self, error: str | None = None) -> None:
        with self._lock:
            self._closed = True
            if error:
                self._error = error

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def available(self) -> int:
        return self._buffered

    @property
    def finished(self) -> bool:
        with self._lock:
            return self._closed and self._buffered == 0

    @property
    def error(self) -> str | None:
        return self._error

    def read_into(self, dest: np.ndarray, n: int) -> int:
        got = 0
        with self._lock:
            while got < n and self._chunks:
                head = self._chunks[0]
                k = min(n - got, head.shape[0] - self._head)
                dest[got:got + k] = head[self._head:self._head + k]
                got += k
                self._head += k
                if self._head >= head.shape[0]:
                    self._chunks.popleft()
                    self._head = 0
            self._buffered -= got
        return got


# ============================================================================ Base script
@dataclass(frozen=True, slots=True)
class BaseSentenceSpec:
    sentence_id: str
    text: str
    est_duration_ms: int
    pcm_path: str | None = None


@dataclass(eq=False)
class BaseUnit:
    sentence_id: str
    text: str
    est_duration_ms: int
    pcm_path: str | None
    pcm: np.ndarray | None = None
    error: str | None = None


class BaseScriptQueue:
    """Hàng đợi câu base. ``pop_next`` không chặn: câu chưa chuẩn bị xong -> None (im lặng)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: deque[BaseUnit] = deque()
        self._cycle: list[BaseUnit] = []
        self.loop = False
        self.pin_index: int | None = None

    def set_script(self, units: list[BaseUnit], loop: bool, replace_existing: bool, pin_index: int | None) -> None:
        with self._lock:
            if replace_existing:
                self._pending = deque(units)
                self._cycle = list(units)
            else:
                self._pending.extend(units)
                self._cycle.extend(units)
            self.loop = loop
            if pin_index is not None or replace_existing:
                self.pin_index = pin_index

    def clear(self) -> None:
        with self._lock:
            self._pending.clear()
            self._cycle.clear()

    def depth(self) -> int:
        with self._lock:
            return len(self._pending)

    def pop_next(self) -> BaseUnit | None:
        with self._lock:
            if not self._pending and self.loop and self._cycle:
                self._pending = deque(self._cycle)
            if not self._pending:
                return None
            head = self._pending[0]
            if head.error is not None:
                self._pending.popleft()
                if head in self._cycle:
                    self._cycle.remove(head)
                return head
            if head.pcm is None:
                return None  # chưa sẵn sàng
            self._pending.popleft()
            return head


# ============================================================================ Interrupt
@dataclass(eq=False)
class InterruptJob:
    kind: SpeechSource                      # INTERRUPT | DIRECTOR_WHISPER
    priority: InterruptPriority | None
    trace_id: str | None
    text: str
    received_ns: int
    answer: StreamingPcmSource
    filler: np.ndarray | None = None
    filler_id: str | None = None
    pin_index: int | None = None
    payload: Any = None
    submitted_ns: int = 0
    ttfa_ms: float | None = None
    cancelled: bool = False


class PriorityInterruptQueue:
    """Đầu (whisper) > P0 > P1; FIFO trong cùng mức. Có giới hạn độ sâu."""

    def __init__(self, max_depth: int = 16) -> None:
        self._lock = threading.Lock()
        self._head: deque[InterruptJob] = deque()
        self._p0: deque[InterruptJob] = deque()
        self._p1: deque[InterruptJob] = deque()
        self._max = max_depth

    def __len__(self) -> int:
        return len(self._head) + len(self._p0) + len(self._p1)

    def push(self, job: InterruptJob) -> None:
        with self._lock:
            if len(self) >= self._max:
                raise InterruptQueueFull(f"hàng đợi ngắt đầy ({self._max})")
            (self._p0 if job.priority == InterruptPriority.P0 else self._p1).append(job)

    def push_head(self, job: InterruptJob) -> None:
        with self._lock:
            if len(self) >= self._max:
                raise InterruptQueueFull(f"hàng đợi ngắt đầy ({self._max})")
            self._head.append(job)  # nhiều whisper: FIFO giữa chúng, đều trước P0/P1

    def pop(self) -> InterruptJob | None:
        with self._lock:
            for q in (self._head, self._p0, self._p1):
                while q:
                    job = q.popleft()
                    if not job.cancelled:
                        return job
        return None

    def snapshot(self) -> list[InterruptJob]:
        with self._lock:
            return [*self._head, *self._p0, *self._p1]

    def clear(self) -> list[InterruptJob]:
        with self._lock:
            jobs = self.snapshot_unlocked()
            self._head.clear()
            self._p0.clear()
            self._p1.clear()
            return jobs

    def snapshot_unlocked(self) -> list[InterruptJob]:
        return [*self._head, *self._p0, *self._p1]


# ============================================================================ trạng thái phát
@dataclass(eq=False)
class _Playing:
    source: PcmSource
    speech_source: SpeechSource
    sentence_id: str | None
    pin_index: int | None
    job: InterruptJob | None
    is_filler: bool = False
    started: bool = False
    prebuffer: int = 0
    last_progress_ns: int = 0
    payload: Any = None


_STOP = object()


class DualAudioQueue:
    def __init__(
        self,
        tts: TtsEngine,
        *,
        on_event: Callable[[SpeechEvent], None] | None = None,
        clock_ns: Callable[[], int] = time.perf_counter_ns,
        cache: AudioCache | None = None,
        max_interrupt_depth: int = 16,
        tts_timeout_s: float = 15.0,
        prebuffer_ms: int = 120,
        normalizer: Callable[[str], str] = normalize_vi,
    ) -> None:
        self._tts = tts
        self._emit_cb = on_event
        self._clock = clock_ns
        self._cache = cache or AudioCache(tts)
        self._timeout_ns = int(tts_timeout_s * 1e9)
        self._prebuffer = int(prebuffer_ms * 44.1)
        self._normalize = normalizer

        self.base = BaseScriptQueue()
        self.interrupts = PriorityInterruptQueue(max_interrupt_depth)

        self._lock = threading.Lock()
        self._cur: _Playing | None = None
        self._speaking = False
        self._mic: PcmSource | None = None
        self._last_ttfa_ms: float | None = None

        self._stop = threading.Event()
        self._prep_q: queue.Queue[Any] = queue.Queue(maxsize=1024)
        self._tts_q: queue.PriorityQueue[Any] = queue.PriorityQueue(maxsize=64)
        self._seq = 0
        self._threads: list[threading.Thread] = []
        self.underrun_ticks = 0

    # ------------------------------------------------------------------ vòng đời
    def start(self) -> None:
        if self._threads:
            return
        self._stop.clear()
        for name, target in (("avlive-audio-prep", self._prep_loop), ("avlive-tts", self._tts_loop)):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def close(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._prep_q.put(_STOP)
        self._tts_q.put((-1, -1, _STOP))
        for t in self._threads:
            t.join(timeout)
        alive = [t.name for t in self._threads if t.is_alive()]
        self._threads.clear()
        if alive:
            log.error("thread âm thanh chưa dừng sau %.1fs: %s", timeout, alive)

    # ------------------------------------------------------------------ trạng thái
    @property
    def is_speaking(self) -> bool:
        return self._speaking

    @property
    def current_source(self) -> SpeechSource | None:
        cur = self._cur
        return cur.speech_source if cur else None

    @property
    def current_pin_index(self) -> int | None:
        cur = self._cur
        if cur is not None and cur.pin_index is not None:
            return cur.pin_index
        return self.base.pin_index

    @property
    def base_depth(self) -> int:
        return self.base.depth()

    @property
    def interrupt_depth(self) -> int:
        cur = self._cur
        busy = 1 if cur is not None and cur.job is not None else 0
        return len(self.interrupts) + busy

    @property
    def last_tts_ttfa_ms(self) -> float | None:
        return self._last_ttfa_ms

    # ------------------------------------------------------------------ phát sự kiện
    def _emit(self, ev: SpeechEvent) -> None:
        if self._emit_cb is not None:
            try:
                self._emit_cb(ev)
            except Exception:  # noqa: BLE001 - callback lỗi không được phá vòng tick
                log.exception("on_event callback lỗi")

    # ------------------------------------------------------------------ BaseScript
    def set_base_script(self, sentences: list[BaseSentenceSpec], loop: bool, replace_existing: bool,
                        pin_index: int | None) -> int:
        """Đưa câu base vào hàng đợi; chuẩn bị PCM (đọc tệp / tổng hợp) ở thread nền. Trả số đơn vị."""
        units: list[BaseUnit] = []
        for s in sentences:
            if s.pcm_path is None and s.est_duration_ms > 5500:
                for k, (txt, secs) in enumerate(split_script(s.text), start=1):
                    units.append(BaseUnit(f"{s.sentence_id}#p{k}", txt, max(500, int(secs * 1000)), None))
            else:
                units.append(BaseUnit(s.sentence_id, s.text, s.est_duration_ms, s.pcm_path))
        self.base.set_script(units, loop, replace_existing, pin_index)
        for u in units:
            try:
                self._prep_q.put_nowait(u)
            except queue.Full:
                u.error = "prep queue đầy"
        return len(units)

    def _prep_loop(self) -> None:
        while not self._stop.is_set():
            u = self._prep_q.get()
            if u is _STOP:
                break
            assert isinstance(u, BaseUnit)
            try:
                if u.pcm_path:
                    u.pcm = read_pcm_file(u.pcm_path)
                else:
                    u.pcm = self._cache.synthesize(self._normalize(u.text))
                if u.pcm is None or u.pcm.size == 0:
                    raise ValueError("PCM rỗng")
            except Exception as e:  # noqa: BLE001
                log.warning("câu base %s không chuẩn bị được: %s", u.sentence_id, e)
                u.error = str(e)

    # ------------------------------------------------------------------ Interrupt
    def enqueue_interrupt(self, *, text: str, priority: InterruptPriority, trace_id: str,
                          filler_pcm: np.ndarray | None = None, filler_id: str | None = None,
                          pin_index: int | None = None, payload: Any = None,
                          received_ns: int | None = None) -> InterruptJob:
        job = InterruptJob(SpeechSource.INTERRUPT, priority, trace_id, text,
                           received_ns if received_ns is not None else self._clock(), StreamingPcmSource(),
                           filler_pcm, filler_id, pin_index, payload, self._clock())
        self._submit(job, head=False)
        return job

    def enqueue_whisper(self, *, text: str, trace_id: str, pin_index: int | None = None, payload: Any = None,
                        received_ns: int | None = None) -> InterruptJob:
        job = InterruptJob(SpeechSource.DIRECTOR_WHISPER, None, trace_id, text,
                           received_ns if received_ns is not None else self._clock(), StreamingPcmSource(),
                           None, None, pin_index, payload, self._clock())
        self._submit(job, head=True)
        return job

    def _submit(self, job: InterruptJob, head: bool) -> None:
        # đặt vào hàng đợi phát trước (kiểm tra đầy), rồi mới nhờ worker TTS
        if head:
            self.interrupts.push_head(job)
        else:
            self.interrupts.push(job)
        self._seq += 1
        rank = 0 if head else (1 if job.priority == InterruptPriority.P0 else 2)
        try:
            self._tts_q.put_nowait((rank, self._seq, job))
        except queue.Full:
            job.cancelled = True
            job.answer.close(error="tts queue đầy")
            raise InterruptQueueFull("hàng đợi TTS đầy") from None

    def _tts_loop(self) -> None:
        while True:
            _, _, job = self._tts_q.get()
            if job is _STOP or self._stop.is_set():
                break
            assert isinstance(job, InterruptJob)
            if job.cancelled:
                job.answer.close()
                continue
            first = True
            try:
                for chunk in stream_pcm44k(self._tts, self._normalize(job.text)):
                    if self._stop.is_set() or job.cancelled:
                        break
                    if first:
                        job.ttfa_ms = (self._clock() - job.submitted_ns) / 1e6
                        self._last_ttfa_ms = job.ttfa_ms
                        first = False
                    job.answer.feed(chunk)
                job.answer.close()
            except Exception as e:  # noqa: BLE001
                log.exception("TTS lỗi cho trace_id=%s", job.trace_id)
                job.answer.close(error=f"{type(e).__name__}: {e}")

    # ------------------------------------------------------------------ MIC
    def set_mic_source(self, source: PcmSource | None) -> None:
        with self._lock:
            prev, self._mic = self._mic, source
        if source is not None and prev is None:
            self._emit(SpeechEvent(SpeechSource.MIC_TAKEOVER, SpeechPhase.STARTED))
        elif source is None and prev is not None:
            self._emit(SpeechEvent(SpeechSource.MIC_TAKEOVER, SpeechPhase.FINISHED))

    # ------------------------------------------------------------------ vòng tick
    def pull(self, out: np.ndarray) -> np.ndarray:
        """Điền ``out`` (1764 mẫu int16) và trả về nó. Không chặn, không I/O."""
        n = out.shape[0]
        events: list[SpeechEvent] = []
        now = self._clock()
        with self._lock:
            mic = self._mic
            if mic is not None:
                got = mic.read_into(out, n)
                if got < n:
                    out[got:] = 0
                self._speaking = got > 0
                return out
            pos = 0
            voiced = 0
            guard = 0
            starving = False
            while pos < n and guard < 16:
                guard += 1
                cur = self._cur
                if cur is None:
                    cur = self._select_locked(now, events)
                    if cur is None:
                        break
                src = cur.source
                if not cur.started and src.available < cur.prebuffer and not self._is_closed(src):
                    if cur.job is not None and now - cur.last_progress_ns > self._timeout_ns:
                        self._drop_locked(cur, "TTS timeout", events)
                        continue
                    starving = True
                    break
                got = src.read_into(out[pos:], n - pos)
                if got > 0:
                    if not cur.started:
                        cur.started = True
                        events.append(self._ev(cur, SpeechPhase.STARTED, now))
                    cur.last_progress_ns = now
                    pos += got
                    voiced += got
                if src.finished:
                    self._finish_locked(cur, now, events)
                    continue
                if pos < n:  # chưa hết mà đã cạn dữ liệu -> underrun giữa chừng
                    starving = True
                    if cur.job is not None and now - cur.last_progress_ns > self._timeout_ns:
                        self._drop_locked(cur, "TTS stalled", events)
                        continue
                    break
            if pos < n:
                out[pos:] = 0
            if starving:
                self.underrun_ticks += 1
            self._speaking = voiced > 0
        for ev in events:
            self._emit(ev)
        return out

    @staticmethod
    def _is_closed(src: PcmSource) -> bool:
        return isinstance(src, StreamingPcmSource) and src.closed

    def _ev(self, cur: _Playing, phase: SpeechPhase, now: int) -> SpeechEvent:
        job = cur.job
        latency = None
        if job is not None and phase == SpeechPhase.STARTED:
            latency = max(0, int((now - job.received_ns) / 1e6))
        return SpeechEvent(cur.speech_source, phase, cur.sentence_id, cur.pin_index, latency,
                           job.trace_id if job else None,
                           job.payload if (job and phase == SpeechPhase.STARTED) else None)

    def _select_locked(self, now: int, events: list[SpeechEvent]) -> _Playing | None:
        job = self.interrupts.pop()
        if job is not None:
            if job.filler is not None and job.filler.size > 0:
                self._cur = _Playing(ArrayPcmSource(job.filler), SpeechSource.FILLER, job.filler_id, job.pin_index,
                                     job, is_filler=True, last_progress_ns=now)
            else:
                self._cur = self._answer_playing(job, now)
            return self._cur
        for _ in range(8):
            unit = self.base.pop_next()
            if unit is None:
                return None
            if unit.error is not None or unit.pcm is None:
                events.append(SpeechEvent(SpeechSource.BASE_SCRIPT, SpeechPhase.DROPPED, unit.sentence_id,
                                          self.base.pin_index))
                continue
            self._cur = _Playing(ArrayPcmSource(unit.pcm), SpeechSource.BASE_SCRIPT, unit.sentence_id,
                                 self.base.pin_index, None, last_progress_ns=now)
            return self._cur
        return None

    def _answer_playing(self, job: InterruptJob, now: int) -> _Playing:
        # mốc timeout = lúc gửi job (thời gian chờ TTS tính từ khi nhận lệnh, không phải từ khi tới lượt phát)
        return _Playing(job.answer, job.kind, None, job.pin_index, job, prebuffer=self._prebuffer,
                        last_progress_ns=job.submitted_ns or now)

    def _finish_locked(self, cur: _Playing, now: int, events: list[SpeechEvent]) -> None:
        err = cur.source.error
        if cur.started and not err:
            events.append(self._ev(cur, SpeechPhase.FINISHED, now))
        else:
            events.append(self._ev(cur, SpeechPhase.DROPPED, now))
            if err:
                log.warning("lời nói bị loại (%s): %s", cur.speech_source.value, err)
        if cur.is_filler and cur.job is not None:
            self._cur = self._answer_playing(cur.job, now)   # filler xong -> câu trả lời của CHÍNH job đó
        else:
            self._cur = None

    def _drop_locked(self, cur: _Playing, reason: str, events: list[SpeechEvent]) -> None:
        log.warning("loại lời nói %s: %s", cur.speech_source.value, reason)
        if cur.job is not None:
            cur.job.cancelled = True
            cur.job.answer.close(error=reason)
        events.append(self._ev(cur, SpeechPhase.DROPPED, 0))
        self._cur = None

    # ------------------------------------------------------------------ tiện ích kiểm thử/vận hành
    def clear_interrupts(self) -> int:
        jobs = self.interrupts.clear()
        for j in jobs:
            j.cancelled = True
            j.answer.close(error="cleared")
        return len(jobs)
