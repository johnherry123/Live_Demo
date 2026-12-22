"""Chiếm micro (MIC_TAKEOVER): dùng ``sounddevice`` nếu import được; nếu không, báo không khả dụng."""
from __future__ import annotations

import importlib.util
import logging
import threading
from collections import deque
from typing import Any

import numpy as np

from .. import PCM_SAMPLE_RATE

log = logging.getLogger("broadcast_engine.audio.mic")


def mic_available() -> tuple[bool, str]:
    if importlib.util.find_spec("sounddevice") is None:
        return False, "gói 'sounddevice' chưa được cài (pip install sounddevice) nên không thể chiếm micro"
    return True, ""


class MicSource:
    """Nguồn PCM cho DualAudioQueue: callback của PortAudio đẩy vào, vòng tick đọc ra. Bộ đệm tối đa ~1 s."""

    def __init__(self, max_buffer_samples: int = PCM_SAMPLE_RATE) -> None:
        self._lock = threading.Lock()
        self._chunks: deque[np.ndarray] = deque()
        self._head = 0
        self._buffered = 0
        self._max = max_buffer_samples
        self.error: str | None = None
        self.overflow_chunks = 0

    def feed(self, chunk: np.ndarray) -> None:
        with self._lock:
            self._chunks.append(chunk)
            self._buffered += chunk.shape[0]
            while self._buffered > self._max and self._chunks:   # giới hạn: bỏ phần cũ nhất
                old = self._chunks.popleft()
                self._buffered -= old.shape[0] - self._head
                self._head = 0
                self.overflow_chunks += 1

    @property
    def available(self) -> int:
        return self._buffered

    @property
    def finished(self) -> bool:
        return False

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


class MicCapture:
    def __init__(self, device: str | None) -> None:
        import sounddevice as sd  # type: ignore[import-not-found]  # noqa: PLC0415

        self.source = MicSource()
        dev: Any = None if device in (None, "", "default") else device
        self._stream = sd.InputStream(samplerate=PCM_SAMPLE_RATE, channels=1, dtype="int16", device=dev,
                                      callback=self._cb)

    def _cb(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:  # pragma: no cover - cần phần cứng
        if status:
            log.debug("mic status: %s", status)
        self.source.feed(indata[:, 0].copy())

    def start(self) -> None:
        self._stream.start()

    def stop(self) -> None:
        try:
            self._stream.stop()
        finally:
            self._stream.close()
