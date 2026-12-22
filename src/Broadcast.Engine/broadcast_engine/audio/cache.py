"""Bộ nhớ đệm âm thanh TTS: LRU trong RAM + tệp PCM trên đĩa (khoá = sha256(engine|rate|text))."""
from __future__ import annotations

import hashlib
import logging
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np

from ..tts.engine import TtsEngine, synthesize_pcm44k
from .pcm_io import read_pcm_file, write_pcm_file

log = logging.getLogger("broadcast_engine.audio.cache")


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class AudioCache:
    def __init__(self, tts: TtsEngine, cache_dir: Path | None = None, max_items: int = 128) -> None:
        self._tts = tts
        self._dir = cache_dir
        self._max = max_items
        self._mem: OrderedDict[str, np.ndarray] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def _key(self, text: str) -> str:
        return text_sha256(f"{self._tts.name}|{self._tts.sample_rate}|{text}")

    def synthesize(self, text: str) -> np.ndarray:
        """Trả PCM 44.1k mono int16 (chỉ đọc). Được gọi ở thread nền, KHÔNG gọi trong vòng tick."""
        key = self._key(text)
        with self._lock:
            hit = self._mem.get(key)
            if hit is not None:
                self._mem.move_to_end(key)
                self.hits += 1
                return hit
        path = self._dir / f"tts_{key[:32]}.pcm" if self._dir else None
        if path is not None and path.is_file():
            pcm = read_pcm_file(path)
        else:
            pcm = synthesize_pcm44k(self._tts, text)
            if path is not None:
                try:
                    write_pcm_file(path, pcm)
                except OSError as e:  # đĩa lỗi không được làm hỏng phát sóng
                    log.warning("không ghi được cache %s: %s", path, e)
        pcm.setflags(write=False)
        with self._lock:
            self.misses += 1
            self._mem[key] = pcm
            while len(self._mem) > self._max:
                self._mem.popitem(last=False)
        return pcm
