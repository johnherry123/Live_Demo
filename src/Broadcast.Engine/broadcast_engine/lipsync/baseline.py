"""BaselineClipRenderer — baseline CPU KHÔNG có lip-sync thần kinh.

Chọn clip theo trạng thái nói của AudioQueue: IDLE_LISTENING khi im lặng, SPEAKING_NORMAL / POINTING_CTA khi
đang nói; mỗi state có một ``PingPongCursor`` riêng. Chuyển state mượt: hoà trộn tuyến tính
``switch_blend_ticks`` tick giữa khung đang chạy của state cũ và state mới; "hangover" giữ trạng thái nói thêm
``hangover_ticks`` tick để không nhấp nháy giữa các câu liền nhau.
"""
from __future__ import annotations

import cv2
import numpy as np
from avlive_contracts.enums import AvatarState

from ..avpkg.cursor import PingPongCursor
from ..avpkg.loader import FRAME_H, FRAME_W, LoadedAvatarPackage, LoadedClip
from .base import RenderedFrame


class BaselineClipRenderer:
    name = "baseline_clip"
    description = "CPU baseline clip renderer (no neural lip-sync)"

    def __init__(self, hangover_ticks: int = 6, switch_blend_ticks: int = 5) -> None:
        self._hang_ticks = hangover_ticks
        self._blend_ticks = max(1, switch_blend_ticks)
        self._pkg: LoadedAvatarPackage | None = None
        self._cursors: dict[AvatarState, PingPongCursor] = {}
        self._hold = 0
        self._state: AvatarState = AvatarState.IDLE_LISTENING
        self._prev_state: AvatarState | None = None
        self._blend_left = 0
        self._scr_a = np.zeros((FRAME_H, FRAME_W, 4), dtype=np.uint8)   # khung hoà trộn trong clip (cursor crossfade)
        self._scr_b = np.zeros((FRAME_H, FRAME_W, 4), dtype=np.uint8)
        self._scr_out = np.zeros((FRAME_H, FRAME_W, 4), dtype=np.uint8)  # khung chuyển state
        self.state_switches = 0

    # ------------------------------------------------------------------ vòng đời
    def load(self, package: LoadedAvatarPackage) -> None:
        self._pkg = package
        self._cursors = {s: c.make_cursor() for s, c in package.clips.items()}
        for c in package.clips.values():
            c.alpha_bounds()  # tính trước (ngoài đường nóng)
        self._state = AvatarState.IDLE_LISTENING
        self._prev_state = None
        self._blend_left = 0
        self._hold = 0
        self.state_switches = 0

    def unload(self) -> None:
        self._pkg = None
        self._cursors = {}

    @property
    def current_state(self) -> AvatarState:
        return self._state

    # ------------------------------------------------------------------ chọn state
    def _target_state(self, speaking: bool, requested: AvatarState) -> AvatarState:
        if speaking:
            self._hold = self._hang_ticks
        elif self._hold > 0:
            self._hold -= 1
            speaking = True
        if not speaking:
            return AvatarState.IDLE_LISTENING
        assert self._pkg is not None
        if requested == AvatarState.POINTING_CTA and AvatarState.POINTING_CTA in self._pkg.clips:
            return AvatarState.POINTING_CTA
        return AvatarState.SPEAKING_NORMAL

    def _clip_frame(self, state: AvatarState, scratch: np.ndarray) -> tuple[np.ndarray, LoadedClip]:
        assert self._pkg is not None
        key = state if state in self._cursors else AvatarState.SPEAKING_NORMAL
        clip = self._pkg.clips[key]
        step = self._cursors[key].next()
        base = clip.frames[step.index]
        if step.blend_index is None or step.blend_weight <= 0.0:
            return base, clip
        x0, y0, x1, y1 = clip.alpha_bounds()
        w = step.blend_weight
        cv2.addWeighted(clip.frames[step.blend_index][y0:y1, x0:x1], w, base[y0:y1, x0:x1], 1.0 - w, 0.0,
                        dst=scratch[y0:y1, x0:x1])
        return scratch, clip

    # ------------------------------------------------------------------ render
    def render(self, speaking: bool, avatar_state: AvatarState = AvatarState.SPEAKING_NORMAL,
               pcm: np.ndarray | None = None) -> RenderedFrame:
        if self._pkg is None:
            raise RuntimeError("chưa load avatar")
        target = self._target_state(speaking, avatar_state)
        if target != self._state:
            self._prev_state = self._state
            self._state = target
            self._blend_left = self._blend_ticks
            self.state_switches += 1

        frame, clip = self._clip_frame(self._state, self._scr_a)
        bounds = clip.alpha_bounds()
        if self._blend_left > 0 and self._prev_state is not None:
            prev_frame, prev_clip = self._clip_frame(self._prev_state, self._scr_b)
            w = 1.0 - self._blend_left / (self._blend_ticks + 1)   # trọng số của state MỚI, tăng dần
            pb = prev_clip.alpha_bounds()
            ub = (min(bounds[0], pb[0]), min(bounds[1], pb[1]), max(bounds[2], pb[2]), max(bounds[3], pb[3]))
            x0, y0, x1, y1 = ub
            cv2.addWeighted(frame[y0:y1, x0:x1], w, prev_frame[y0:y1, x0:x1], 1.0 - w, 0.0,
                            dst=self._scr_out[y0:y1, x0:x1])
            frame, bounds = self._scr_out, ub
            self._blend_left -= 1
            if self._blend_left == 0:
                self._prev_state = None
        return RenderedFrame(frame, bounds)
