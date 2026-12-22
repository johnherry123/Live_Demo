"""Con trỏ khung hình cho clip lặp: ping-pong (0..N-1..1, không lặp khung đầu/cuối) hoặc forward."""
from __future__ import annotations

import math
from dataclasses import dataclass

from avlive_contracts.enums import LoopMode


@dataclass(frozen=True, slots=True)
class CursorStep:
    index: int                 #: khung chính
    blend_index: int | None    #: khung hoà trộn (None = không blend)
    blend_weight: float        #: trọng số của ``blend_index`` trong [0, 1]


class PingPongCursor:
    """Chuỗi chỉ số ping-pong: N=4 -> 0,1,2,3,2,1,0,1,2,3,2,...

    ``crossfade_frames`` (c > 0):
      * PING_PONG: trong c khung quanh mỗi điểm quay đầu, khung ``i`` được hoà trộn với khung điểm-quay
        (``w = (1+cos(pi*d/c))/2``, d = khoảng cách tới điểm quay) -> vận tốc giảm êm về 0 tại điểm quay
        thay vì đổi chiều đột ngột (ease-in/ease-out).
      * FORWARD: c khung cuối được hoà dần sang c khung đầu (che đường nối vòng lặp).
    """

    def __init__(self, frame_count: int, crossfade_frames: int = 0, loop_mode: LoopMode = LoopMode.PING_PONG) -> None:
        if frame_count < 1:
            raise ValueError("frame_count phải >= 1")
        self.frame_count = frame_count
        self.loop_mode = loop_mode
        self.crossfade = max(0, min(crossfade_frames or 0, (frame_count - 1) // 2 if frame_count > 2 else 0))
        self._period = 2 * (frame_count - 1) if loop_mode == LoopMode.PING_PONG and frame_count > 1 else frame_count
        self._pos = 0

    @property
    def position(self) -> int:
        return self._pos

    def reset(self, position: int = 0) -> None:
        self._pos = position % self._period if self._period else 0

    def peek_index(self) -> int:
        return self._index_at(self._pos)

    def _index_at(self, p: int) -> int:
        n = self.frame_count
        if n == 1:
            return 0
        if self.loop_mode == LoopMode.PING_PONG:
            return p if p < n else self._period - p
        return p

    def next(self) -> CursorStep:
        p = self._pos
        self._pos = (p + 1) % self._period if self._period > 0 else 0
        n = self.frame_count
        idx = self._index_at(p)
        c = self.crossfade
        if c <= 0 or n < 3:
            return CursorStep(idx, None, 0.0)
        if self.loop_mode == LoopMode.PING_PONG:
            d_end = n - 1 - idx
            d_start = idx
            if d_end < c:
                pivot, d = n - 1, d_end
            elif d_start < c:
                pivot, d = 0, d_start
            else:
                return CursorStep(idx, None, 0.0)
            w = 0.5 * (1.0 + math.cos(math.pi * d / c))
            return CursorStep(idx, pivot, w) if d > 0 else CursorStep(idx, None, 0.0)
        # FORWARD
        tail_start = n - c
        if idx >= tail_start:
            k = idx - tail_start
            return CursorStep(idx, k, (k + 1) / (c + 1))
        return CursorStep(idx, None, 0.0)
