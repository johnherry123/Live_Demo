from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Iterator

import numpy as np
import pytest
from avlive_contracts.enums import InterruptPriority, SpeechPhase, SpeechSource

from broadcast_engine import SAMPLES_PER_TICK
from broadcast_engine.audio.dual_queue import (BaseSentenceSpec, DualAudioQueue, SpeechEvent, StreamingPcmSource)
from broadcast_engine.audio.pcm_io import write_pcm_file

SR = 44100
P0, P1 = InterruptPriority.P0, InterruptPriority.P1


class ConstTts:
    """TTS test: văn bản dạng 'v=7000 s=1.5' -> hằng số 7000 dài 1.5 s. ``gate`` chặn tới khi mở."""

    name = "ConstTts"
    sample_rate = SR
    is_test_voice = True

    def __init__(self, gate: threading.Event | None = None, fail: bool = False, chunk_s: float = 0.25) -> None:
        self.gate = gate
        self.fail = fail
        self.chunk_s = chunk_s

    def synthesize(self, text: str) -> np.ndarray:
        return np.concatenate(list(self.synthesize_stream(text)))

    def synthesize_stream(self, text: str) -> Iterator[np.ndarray]:
        if self.gate is not None:
            assert self.gate.wait(10), "gate không được mở"
        if self.fail:
            raise RuntimeError("TTS hỏng (test)")
        v = int(re.search(r"v=(\d+)", text).group(1))      # type: ignore[union-attr]
        s = float(re.search(r"s=([\d.]+)", text).group(1))  # type: ignore[union-attr]
        n = int(s * SR)
        step = int(self.chunk_s * SR)
        for i in range(0, n, step):
            yield np.full(min(step, n - i), v, dtype=np.int16)


def const_pcm(v: int, seconds: float) -> np.ndarray:
    return np.full(int(seconds * SR), v, dtype=np.int16)


def ans(v: int, s: float) -> str:
    return f"v={v} s={s}"


class Harness:
    def __init__(self, tmp: Path, tts: ConstTts | None = None, **kw) -> None:  # type: ignore[no-untyped-def]
        self.events: list[tuple[int, SpeechEvent]] = []
        self.tick = 0
        self.q = DualAudioQueue(tts or ConstTts(), on_event=lambda e: self.events.append((self.tick, e)),
                                normalizer=lambda t: t, **kw)
        self.q.start()
        self.tmp = tmp
        self.out = np.zeros(SAMPLES_PER_TICK, dtype=np.int16)

    def script(self, specs: list[tuple[str, int, float]], loop: bool = False, replace: bool = True,
               pin: int | None = 3) -> None:
        sentences = []
        for sid, v, secs in specs:
            p = self.tmp / f"{sid}.pcm"
            write_pcm_file(p, const_pcm(v, secs))
            sentences.append(BaseSentenceSpec(sid, f"câu {sid}", int(secs * 1000), str(p)))
        self.q.set_base_script(sentences, loop, replace, pin)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not all(u.pcm is not None for u in list(self.q.base._pending)):
            time.sleep(0.005)

    def pull(self, ticks: int) -> np.ndarray:
        chunks = []
        for _ in range(ticks):
            self.q.pull(self.out)
            chunks.append(self.out.copy())
            self.tick += 1
        return np.concatenate(chunks)

    def wait_tts(self, job) -> None:  # type: ignore[no-untyped-def]
        assert job.answer.closed or _wait(lambda: job.answer.closed)

    def close(self) -> None:
        self.q.close()


def _wait(pred, timeout: float = 5.0) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.005)
    return pred()


def rle(x: np.ndarray) -> list[tuple[int, int]]:
    idx = np.flatnonzero(np.diff(x) != 0) + 1
    starts = np.concatenate(([0], idx))
    ends = np.concatenate((idx, [x.size]))
    return [(int(x[s]), int(e - s)) for s, e in zip(starts, ends)]


@pytest.fixture()
def h(tmp_path: Path):
    hs: list[Harness] = []

    def make(**kw):  # type: ignore[no-untyped-def]
        x = Harness(tmp_path, **kw)
        hs.append(x)
        return x

    yield make
    for x in hs:
        x.close()


def test_idle_is_silence_and_not_speaking(h) -> None:
    x = h()
    out = x.pull(5)
    assert not out.any()
    assert not x.q.is_speaking
    assert x.q.base_depth == 0 and x.q.interrupt_depth == 0


def test_base_script_plays_sentences_in_order_then_loops(h) -> None:
    x = h()
    x.script([("a", 1000, 0.2), ("b", 2000, 0.2)], loop=True)
    out = x.pull(25)                                   # 1 s = 5 vòng 0.4 s
    segs = rle(out)
    assert [v for v, _ in segs[:4]] == [1000, 2000, 1000, 2000]
    assert segs[0][1] == int(0.2 * SR) and segs[1][1] == int(0.2 * SR)
    assert x.q.is_speaking and x.q.current_pin_index == 3


def test_base_without_loop_ends_in_silence(h) -> None:
    x = h()
    x.script([("a", 1000, 0.2)], loop=False)
    out = x.pull(10)
    assert rle(out) == [(1000, int(0.2 * SR)), (0, 10 * SAMPLES_PER_TICK - int(0.2 * SR))]
    assert not x.q.is_speaking


def test_interrupt_cuts_only_at_sentence_boundary_filler_then_answer_then_next_base(h) -> None:
    x = h()
    x.script([("a", 1000, 4.0), ("b", 2000, 3.0), ("c", 3000, 3.0)])
    pre = x.pull(10)                                    # đang giữa câu a (0.4 s / 4 s)
    assert set(np.unique(pre)) == {1000}
    job = x.q.enqueue_interrupt(text=ans(7000, 1.5), priority=P0, trace_id="cmt_1",
                                filler_pcm=const_pcm(5000, 1.0), filler_id="filler_check_size_01", pin_index=3,
                                received_ns=time.perf_counter_ns())
    x.wait_tts(job)
    rest = x.pull(int((4.0 + 1.0 + 1.5 + 3.0) * 25) + 4 - 10)
    full = np.concatenate([pre, rest])
    segs = rle(full)
    # câu a phát TRỌN VẸN (4 s) -> filler 1 s -> câu trả lời 1.5 s -> câu b (KHÔNG phát lại a) -> c
    assert segs[0] == (1000, 4 * SR)
    assert segs[1] == (5000, 1 * SR)
    assert segs[2] == (7000, int(1.5 * SR))
    assert segs[3] == (2000, 3 * SR)
    assert segs[4][0] == 3000


def test_events_sequence_and_latency_fields(h) -> None:
    fake = {"t": 0}
    x = h(clock_ns=lambda: fake["t"])
    x.script([("a", 1000, 0.4), ("b", 2000, 0.4)])
    x.pull(2)
    fake["t"] = 0
    job = x.q.enqueue_interrupt(text=ans(7000, 0.4), priority=P1, trace_id="cmt_20261222_00918",
                                filler_pcm=const_pcm(5000, 0.2), filler_id="filler_x", pin_index=7,
                                received_ns=0)
    x.wait_tts(job)
    fake["t"] = 1_500_000_000                           # 1.5 s sau khi nhận lệnh, lúc pull
    x.pull(40)
    seq = [(e.source, e.phase) for _, e in x.events]
    B, F, I = SpeechSource.BASE_SCRIPT, SpeechSource.FILLER, SpeechSource.INTERRUPT
    S, D = SpeechPhase.STARTED, SpeechPhase.FINISHED
    assert seq == [(B, S), (B, D), (F, S), (F, D), (I, S), (I, D), (B, S), (B, D)]
    by = {(e.source, e.phase, e.sentence_id): e for _, e in x.events}
    assert by[(B, S, "a")].latency_ms is None and by[(B, S, "a")].pin_index == 3
    f_started = next(e for _, e in x.events if e.source == F and e.phase == S)
    assert f_started.sentence_id == "filler_x" and f_started.pin_index == 7
    assert f_started.latency_ms == 1500 and f_started.trace_id == "cmt_20261222_00918"
    i_started = next(e for _, e in x.events if e.source == I and e.phase == S)
    assert i_started.latency_ms == 1500 and i_started.trace_id == "cmt_20261222_00918"


def test_no_filler_goes_straight_to_answer(h) -> None:
    x = h()
    x.script([("a", 1000, 0.4), ("b", 2000, 0.4)])
    x.pull(5)
    job = x.q.enqueue_interrupt(text=ans(7000, 0.4), priority=P0, trace_id="t1")
    x.wait_tts(job)
    segs = rle(x.pull(40))
    assert [v for v, _ in segs[:3]] == [1000, 7000, 2000]


def test_silence_when_tts_not_ready_after_filler_never_blocks_and_never_plays_base(h) -> None:
    gate = threading.Event()
    x = h(tts=ConstTts(gate=gate))
    x.script([("a", 1000, 0.4), ("b", 2000, 0.4)])
    x.pull(5)
    job = x.q.enqueue_interrupt(text=ans(7000, 0.4), priority=P0, trace_id="t1", filler_pcm=const_pcm(5000, 0.4),
                                filler_id="f")
    times = []
    parts = []
    for _ in range(40):                                 # 1.6 s: a còn lại, filler 0.4 s, sau đó IM LẶNG (TTS chưa sẵn sàng)
        t0 = time.perf_counter()
        x.q.pull(x.out)
        times.append(time.perf_counter() - t0)
        parts.append(x.out.copy())
    out = np.concatenate(parts)
    segs = rle(out)
    assert [v for v, _ in segs] == [1000, 5000, 0]       # b KHÔNG được chen vào
    assert max(times) < 0.020 and np.median(times) < 0.001
    assert x.q.underrun_ticks > 0
    gate.set()
    x.wait_tts(job)
    after = rle(x.pull(60))
    assert [v for v, _ in after if v != 0][:2] == [7000, 2000]


def test_p0_before_p1_and_fifo_within_priority(h) -> None:
    x = h()
    x.script([("a", 1000, 2.0), ("b", 2000, 0.4)])
    x.pull(5)
    jobs = [
        x.q.enqueue_interrupt(text=ans(7001, 0.2), priority=P1, trace_id="p1_first"),
        x.q.enqueue_interrupt(text=ans(7002, 0.2), priority=P1, trace_id="p1_second"),
        x.q.enqueue_interrupt(text=ans(8001, 0.2), priority=P0, trace_id="p0_first"),
        x.q.enqueue_interrupt(text=ans(8002, 0.2), priority=P0, trace_id="p0_second"),
    ]
    for j in jobs:
        x.wait_tts(j)
    segs = [v for v, _ in rle(x.pull(100)) if v != 0]
    assert segs[:6] == [1000, 8001, 8002, 7001, 7002, 2000]


def test_director_whisper_goes_to_head_without_filler(h) -> None:
    x = h()
    x.script([("a", 1000, 1.0), ("b", 2000, 0.4)])
    x.pull(5)
    j1 = x.q.enqueue_interrupt(text=ans(7000, 0.2), priority=P1, trace_id="i1", filler_pcm=const_pcm(5000, 0.2),
                               filler_id="f")
    jw = x.q.enqueue_whisper(text=ans(9000, 0.2), trace_id="w1", payload=None)
    x.wait_tts(j1)
    x.wait_tts(jw)
    assert x.q.interrupts.snapshot()[0] is jw
    segs = [v for v, _ in rle(x.pull(80)) if v != 0]
    assert segs[:5] == [1000, 9000, 5000, 7000, 2000]   # whisper (không filler) trước, rồi filler+answer của i1
    srcs = [(e.source, e.phase) for _, e in x.events if e.source == SpeechSource.DIRECTOR_WHISPER]
    assert srcs == [(SpeechSource.DIRECTOR_WHISPER, SpeechPhase.STARTED), (SpeechSource.DIRECTOR_WHISPER, SpeechPhase.FINISHED)]


def test_tts_failure_drops_job_and_returns_to_base(h) -> None:
    x = h(tts=ConstTts(fail=True))
    x.script([("a", 1000, 0.4), ("b", 2000, 0.4)])
    x.pull(3)
    job = x.q.enqueue_interrupt(text=ans(7000, 0.4), priority=P0, trace_id="boom", filler_pcm=const_pcm(5000, 0.2),
                                filler_id="f")
    x.wait_tts(job)
    segs = [v for v, _ in rle(x.pull(40)) if v != 0]
    assert segs[:3] == [1000, 5000, 2000]               # filler đã phát, answer bị loại, về base
    dropped = [e for _, e in x.events if e.phase == SpeechPhase.DROPPED]
    assert len(dropped) == 1 and dropped[0].source == SpeechSource.INTERRUPT and dropped[0].trace_id == "boom"


def test_tts_timeout_drops_and_returns_to_base(h) -> None:
    gate = threading.Event()
    x = h(tts=ConstTts(gate=gate), tts_timeout_s=0.3)
    x.script([("a", 1000, 0.2), ("b", 2000, 0.4)])
    x.pull(2)
    x.q.enqueue_interrupt(text=ans(7000, 0.4), priority=P0, trace_id="slow")
    time.sleep(0.45)                                    # quá hạn
    segs = [v for v, _ in rle(x.pull(40)) if v != 0]
    gate.set()
    assert segs[0] == 1000 and 2000 in segs
    assert any(e.phase == SpeechPhase.DROPPED and e.source == SpeechSource.INTERRUPT for _, e in x.events)


def test_replace_existing_waits_for_current_sentence(h) -> None:
    x = h()
    x.script([("a", 1000, 1.0), ("b", 2000, 1.0)])
    x.pull(5)
    x.script([("c", 3000, 0.4)], replace=True, pin=9)
    segs = [v for v, _ in rle(x.pull(40)) if v != 0]
    assert segs[:2] == [1000, 3000]                     # a trọn vẹn, b bị thay bằng c
    assert x.q.current_pin_index == 9


def test_pull_is_fast_and_o1(h) -> None:
    x = h(tts=ConstTts(chunk_s=0.1))
    x.script([("a", 1000, 3.0), ("b", 2000, 3.0)], loop=True)
    job = x.q.enqueue_interrupt(text=ans(7000, 5.0), priority=P1, trace_id="perf", filler_pcm=const_pcm(5000, 1.0),
                                filler_id="f")
    x.wait_tts(job)
    ts = []
    for _ in range(1500):
        t0 = time.perf_counter()
        x.q.pull(x.out)
        ts.append(time.perf_counter() - t0)
    ts_sorted = sorted(ts)
    p50, p99 = ts_sorted[len(ts) // 2], ts_sorted[int(0.99 * len(ts))]
    print(f"\n[dual_queue pull] p50={p50 * 1e6:.1f}us p99={p99 * 1e6:.1f}us max={max(ts) * 1e6:.1f}us")
    assert p50 < 0.001 and p99 < 0.005


def test_queue_depth_limit_rejects_when_full(h) -> None:
    from broadcast_engine.audio.dual_queue import InterruptQueueFull

    x = h(max_interrupt_depth=2)
    x.q.enqueue_interrupt(text=ans(1, 0.1), priority=P1, trace_id="a")
    x.q.enqueue_interrupt(text=ans(1, 0.1), priority=P1, trace_id="b")
    with pytest.raises(InterruptQueueFull):
        x.q.enqueue_interrupt(text=ans(1, 0.1), priority=P1, trace_id="c")


def test_mic_takeover_overrides_output_and_emits_events(h) -> None:
    from broadcast_engine.audio.mic import MicSource

    x = h()
    x.script([("a", 1000, 1.0)])
    x.pull(2)
    mic = MicSource()
    mic.feed(np.full(SAMPLES_PER_TICK * 3, 4242, dtype=np.int16))
    x.q.set_mic_source(mic)
    out = x.pull(4)
    assert (out[:3 * SAMPLES_PER_TICK] == 4242).all() and (out[3 * SAMPLES_PER_TICK:] == 0).all()
    x.q.set_mic_source(None)
    assert x.pull(1).max() == 1000                       # base tiếp tục đúng chỗ dở
    mic_events = [(e.source, e.phase) for _, e in x.events if e.source == SpeechSource.MIC_TAKEOVER]
    assert mic_events == [(SpeechSource.MIC_TAKEOVER, SpeechPhase.STARTED), (SpeechSource.MIC_TAKEOVER, SpeechPhase.FINISHED)]


def test_streaming_source_semantics() -> None:
    s = StreamingPcmSource()
    dst = np.zeros(10, dtype=np.int16)
    assert s.read_into(dst, 10) == 0 and not s.finished
    s.feed(np.arange(1, 6, dtype=np.int16))
    s.feed(np.arange(6, 9, dtype=np.int16))
    assert s.read_into(dst, 10) == 8 and dst[:8].tolist() == list(range(1, 9))
    assert not s.finished
    s.close()
    assert s.finished


def test_base_unit_without_pcm_path_is_synthesized_by_tts(h) -> None:
    x = h()
    x.q.set_base_script([BaseSentenceSpec("s1", ans(1234, 0.4), 800, None)], False, True, 2)
    assert _wait(lambda: all(u.pcm is not None for u in list(x.q.base._pending)))
    out = x.pull(20)
    assert rle(out)[0] == (1234, int(0.4 * SR))
