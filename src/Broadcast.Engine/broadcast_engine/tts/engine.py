"""Giao diện ``TtsEngine``, giọng thử nghiệm ``SyntheticTts`` và hàm tiện ích đổi về PCM 44.1 kHz.

.. warning::
   ``SyntheticTts`` KHÔNG phải giọng nói thật. Nó là *giọng TEST* sinh tín hiệu giống-lời-nói
   (nghe được, độ dài tỉ lệ số âm tiết, đường bao biên độ theo nhịp âm tiết) để chạy dry-run
   trên máy CPU không có mô hình TTS. Không bao giờ phát sóng thật bằng giọng này.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Iterator, Protocol, runtime_checkable

import numpy as np

from .. import PCM_SAMPLE_RATE
from ..audio.pcm_io import StreamResampler, to_int16
from .text_utils import SYLLABLES_PER_SECOND

log = logging.getLogger("broadcast_engine.tts")


@runtime_checkable
class TtsEngine(Protocol):
    """Giao diện động cơ TTS. ``synthesize_stream`` là tuỳ chọn (kiểm tra bằng ``getattr``)."""

    name: str
    sample_rate: int
    is_test_voice: bool

    def synthesize(self, text: str) -> np.ndarray:
        """Trả về PCM int16 mono ở ``sample_rate``."""
        ...


_TOKEN = re.compile(r"[^\W_]+|[,.;:!?…]", re.UNICODE)
_PAUSE_S = {",": 0.15, ";": 0.2, ":": 0.2, ".": 0.3, "!": 0.3, "?": 0.3, "…": 0.35}


class SyntheticTts:
    """Giọng TEST xác định: mỗi âm tiết (= 1 từ) ~ 1/4.5 s; có tạm dừng ở dấu câu."""

    name = "SyntheticTts"
    is_test_voice = True

    def __init__(self, sample_rate: int = PCM_SAMPLE_RATE, *, syllables_per_second: float = SYLLABLES_PER_SECOND,
                 first_chunk_delay_s: float = 0.0, realtime_factor: float = 0.0, chunk_syllables: int = 4,
                 peak: float = 0.30) -> None:
        self.sample_rate = sample_rate
        self._syl_s = 1.0 / syllables_per_second
        self._delay = first_chunk_delay_s
        self._rtf = realtime_factor
        self._chunk_syl = max(1, chunk_syllables)
        self._peak = peak
        self.calls = 0

    # ------------------------------------------------------------------ tín hiệu
    def _syllable(self, word: str) -> np.ndarray:
        sr = self.sample_rate
        n_total = int(round(self._syl_s * sr))
        n_voiced = int(n_total * 0.85)
        h = sum(ord(c) for c in word)
        f0 = 110.0 + (h % 55)
        t = np.arange(n_voiced, dtype=np.float64) / sr
        x = np.arange(n_voiced, dtype=np.float64) / max(1, n_voiced - 1)
        inst_f = f0 * (1.0 + 0.08 * x)                      # lướt cao độ nhẹ
        phase = 2.0 * np.pi * np.cumsum(inst_f) / sr
        sig = np.zeros(n_voiced)
        for k, w in enumerate((1.0, 0.6, 0.4, 0.25, 0.15), start=1):
            sig += w * np.sin(k * phase + 0.3 * k)
        # công thanh (formant) thô: điều biến theo 'nguyên âm' suy ra từ hash
        sig *= 0.75 + 0.25 * np.sin(2 * np.pi * (3 + h % 4) * t)
        env = np.sin(np.pi * x) ** 0.7                       # đường bao theo nhịp âm tiết
        out = np.zeros(n_total)
        out[:n_voiced] = sig * env
        return out

    def duration_s(self, text: str) -> float:
        total = 0.0
        for tok in _TOKEN.findall(text):
            total += _PAUSE_S.get(tok, self._syl_s)
        return total

    def _tokens_to_chunks(self, text: str) -> Iterator[np.ndarray]:
        sr = self.sample_rate
        buf: list[np.ndarray] = []
        syl = 0
        for tok in _TOKEN.findall(text):
            if tok in _PAUSE_S:
                buf.append(np.zeros(int(_PAUSE_S[tok] * sr)))
            else:
                buf.append(self._syllable(tok.lower()))
                syl += 1
            if syl >= self._chunk_syl:
                yield self._finish(buf)
                buf, syl = [], 0
        if buf:
            yield self._finish(buf)

    def _finish(self, parts: list[np.ndarray]) -> np.ndarray:
        arr = np.concatenate(parts) * self._peak
        return to_int16(arr)

    # ------------------------------------------------------------------ API
    def synthesize(self, text: str) -> np.ndarray:
        self.calls += 1
        chunks = list(self._tokens_to_chunks(text))
        if self._delay > 0:
            time.sleep(self._delay)
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)

    def synthesize_stream(self, text: str) -> Iterator[np.ndarray]:
        self.calls += 1
        if self._delay > 0:
            time.sleep(self._delay)
        for chunk in self._tokens_to_chunks(text):
            if self._rtf > 0:
                time.sleep(chunk.shape[0] / self.sample_rate * self._rtf)
            yield chunk


# ============================================================================ tiện ích 44.1 kHz
def synthesize_pcm44k(engine: TtsEngine, text: str) -> np.ndarray:
    """Tổng hợp trọn câu và đổi về PCM nội bộ 44.1 kHz mono int16."""
    from ..audio.pcm_io import resample_int16
    return resample_int16(engine.synthesize(text), engine.sample_rate, PCM_SAMPLE_RATE)


def stream_pcm44k(engine: TtsEngine, text: str) -> Iterator[np.ndarray]:
    """Phát từng đoạn PCM 44.1 kHz; dùng ``synthesize_stream`` nếu động cơ có, không thì cả câu."""
    rs = StreamResampler(engine.sample_rate, PCM_SAMPLE_RATE)
    streamer = getattr(engine, "synthesize_stream", None)
    if streamer is None:
        out = rs.process(engine.synthesize(text))
        if out.size:
            yield out
    else:
        for chunk in streamer(text):
            out = rs.process(chunk)
            if out.size:
                yield out
    tail = rs.flush()
    if tail.size:
        yield tail


def create_tts(prefer: str = "auto") -> tuple[TtsEngine, str]:
    """Chọn TTS: ``vieneu`` (nếu cài đủ) hoặc ``synthetic``. Trả (engine, mô tả để log/gpu_name)."""
    from .vieneu import VieNeuTtsEngine

    prefer = prefer.lower()
    if prefer in ("auto", "vieneu"):
        ok, reason = VieNeuTtsEngine.is_available()
        if ok:
            eng = VieNeuTtsEngine()
            return eng, f"VieNeu-TTS ({eng.backend_desc})"
        if prefer == "vieneu":
            log.warning("VieNeu-TTS không khả dụng (%s) -> dùng SyntheticTts (giọng TEST)", reason)
        else:
            log.info("VieNeu-TTS không khả dụng: %s", reason)
    eng2 = SyntheticTts()
    return eng2, "SyntheticTts (TEST voice, not speech)"
