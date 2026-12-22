"""Trộn giọng (voice) + nhạc nền (BGM) lặp vòng với độ lợi dB. Gọi trên thread tick, O(n) nhỏ."""
from __future__ import annotations

import threading

import numpy as np

from .. import SAMPLES_PER_TICK


class BgmMixer:
    """BGM lặp vô hạn, mix vào PCM giọng nói. ``set_bgm`` có thể gọi từ thread khác."""

    def __init__(self, gain_db: float = -26.0, chunk: int = SAMPLES_PER_TICK) -> None:
        self._lock = threading.Lock()
        self._pcm: np.ndarray | None = None
        self._gain = 10.0 ** (gain_db / 20.0)
        self._gain_db = gain_db
        self._pos = 0
        self._chunk = chunk
        self._f32 = np.zeros(chunk, dtype=np.float32)
        self._bgm_f32 = np.zeros(chunk, dtype=np.float32)

    @property
    def gain_db(self) -> float:
        return self._gain_db

    @property
    def has_bgm(self) -> bool:
        return self._pcm is not None and self._pcm.size > 0

    def set_bgm(self, pcm: np.ndarray | None, gain_db: float) -> None:
        with self._lock:
            self._pcm = pcm if pcm is not None and pcm.size > 0 else None
            self._gain = 10.0 ** (gain_db / 20.0)
            self._gain_db = gain_db
            self._pos = 0

    def mix(self, voice: np.ndarray, out: np.ndarray) -> np.ndarray:
        """``out = clip(voice + gain * bgm)``; không cấp phát mảng mới (dùng bộ đệm dựng sẵn)."""
        n = voice.shape[0]
        with self._lock:
            pcm, gain, pos = self._pcm, self._gain, self._pos
            if pcm is None:
                np.copyto(out[:n], voice)
                return out
            f = self._bgm_f32[:n]
            filled = 0
            while filled < n:
                take = min(n - filled, pcm.shape[0] - pos)
                f[filled:filled + take] = pcm[pos:pos + take]
                filled += take
                pos += take
                if pos >= pcm.shape[0]:
                    pos = 0
            self._pos = pos
        acc = self._f32[:n]
        np.multiply(f, gain, out=acc)
        acc += voice
        np.clip(acc, -32768.0, 32767.0, out=acc)
        out[:n] = acc  # float32 -> int16 (cắt phần thập phân)
        return out
