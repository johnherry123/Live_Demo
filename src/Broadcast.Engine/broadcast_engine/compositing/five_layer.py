"""FiveLayerCompositor — ghép 5 lớp trên CPU, nhanh và không cấp phát mảng lớn trong đường nóng.

Thứ tự lớp (dưới -> trên):
  1. Nền shop (ảnh tĩnh hoặc gradient) — dựng sẵn MỘT lần.
  2. B-Roll (video giải mã nền) HOẶC bảng size (PIL, cache theo hash nội dung). Bảng size được ưu tiên khi
     ``show_size_chart=true`` và có ``size_chart``; ngược lại hiển thị B-Roll nếu có ``broll_media_path``.
  3. Lớp MC RGBA: toàn thân (không có panel) hoặc picture-in-corner (0.4x, góc dưới-phải) khi có panel.
  4. Thẻ giá động + thanh trạng thái "Đang tư vấn cho @ten_khach" (bitmap chữ cache theo nội dung).
  5. Nhãn minh bạch "AI-generated Content" — LUÔN bật, vẽ sau cùng.

Hiệu năng: blend alpha số nguyên uint8 bằng cv2 (mixChannels/multiply/add) chỉ trên hộp bao alpha của clip;
sprite chữ đã nhân sẵn alpha (2 phép cv2). Đầu ra BGR24 (H,W,3) nằm trong bộ đệm nội bộ — người gọi phải sao
chép nếu cần giữ (pusher.push() sao chép).
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from avlive_contracts.ipc import SceneOverlay

from .. import CANVAS_HEIGHT, CANVAS_WIDTH
from ..lipsync.base import RenderedFrame
from .broll import BRollPlayer
from .text_render import (ChartCache, Sprite, SpriteCache, cover_resize, load_image_bgr, render_pill)

log = logging.getLogger("broadcast_engine.compositing")

LABEL_TEXT = "AI-generated Content"

# Hình học cơ sở ở độ phân giải 1080x1920 (nhân với ``scale`` cho --cpu-scale)
_PANEL = (40, 120, 1000, 880)      # x, y, w, h
_PIP_SCALE = 0.40
_PIP_RIGHT_MARGIN = 30
_PIP_Y = 1010
_BADGE_XY = (40, 1640)
_VIEWER_Y = 1800
_LABEL_MARGIN = 28


def _even(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


@dataclass(frozen=True)
class PlacedSprite:
    sprite: Sprite
    x: int
    y: int


@dataclass(frozen=True)
class _Scene:
    pin_index: int | None
    panel_kind: str | None                 # None | "broll" | "chart"
    chart: np.ndarray | None
    broll: BRollPlayer | None
    badge: PlacedSprite | None
    viewer: PlacedSprite | None


class FiveLayerCompositor:
    def __init__(self, *, scale: float = 1.0, background: str | Path | np.ndarray | None = None,
                 preview_size: tuple[int, int] = (360, 640),
                 resolve_path: Callable[[str], Path] = Path,
                 show_clock: bool = True) -> None:
        if not 0.25 <= scale <= 1.0:
            raise ValueError("scale phải trong [0.25, 1.0]")
        self.scale = scale
        self.width = _even(CANVAS_WIDTH * scale) if scale != 1.0 else CANVAS_WIDTH
        self.height = _even(CANVAS_HEIGHT * scale) if scale != 1.0 else CANVAS_HEIGHT
        self.preview_w, self.preview_h = preview_size
        self._resolve = resolve_path
        s = scale

        self._bg = self._make_background(background)
        self._out = np.empty((self.height, self.width, 3), dtype=np.uint8)
        np.copyto(self._out, self._bg)
        # bộ đệm blend dựng sẵn (kích thước tối đa = cả canvas)
        h, w = self.height, self.width
        self._bgr = np.empty((h, w, 3), np.uint8)
        self._a = np.empty((h, w, 1), np.uint8)
        self._a3 = np.empty((h, w, 3), np.uint8)
        self._inv = np.empty((h, w, 3), np.uint8)
        self._t1 = np.empty((h, w, 3), np.uint8)
        self._rs = np.empty((h, w, 4), np.uint8)
        self._prev_bgr = np.empty((self.preview_h, self.preview_w, 3), np.uint8)

        px, py, pw, ph = _PANEL
        self._panel = (_even(px * s), _even(py * s), _even(pw * s), _even(ph * s))
        self._pip_scale = _PIP_SCALE * s
        self._pip_off = (int(round(self.width - _PIP_RIGHT_MARGIN * s - CANVAS_WIDTH * _PIP_SCALE * s)),
                         int(round(_PIP_Y * s)))

        self._sprites = SpriteCache()
        self._charts = ChartCache()
        self._label = self._place_label()
        self._show_clock = show_clock
        self._clock_sec: str = ""
        self._clock_sprite: PlacedSprite | None = None
        self._scene = _Scene(None, None, None, None, None, None)
        self._scene_lock = threading.Lock()
        self.frames = 0
        self._ms: deque[float] = deque(maxlen=250)
        self.last_ms = 0.0

    # ------------------------------------------------------------------ nền
    def _make_background(self, bg: str | Path | np.ndarray | None) -> np.ndarray:
        if isinstance(bg, np.ndarray):
            img = bg if bg.ndim == 3 else cv2.cvtColor(bg, cv2.COLOR_GRAY2BGR)
            return cover_resize(img, self.width, self.height)
        if bg is not None:
            return cover_resize(load_image_bgr(bg), self.width, self.height)
        top = np.array([58, 24, 26], dtype=np.float32)       # BGR: xanh navy đậm
        bottom = np.array([120, 52, 78], dtype=np.float32)   # tím-tím nhạt
        t = np.linspace(0.0, 1.0, self.height, dtype=np.float32)[:, None]
        col = (top + (bottom - top) * t).astype(np.uint8)    # (h,3)
        return np.ascontiguousarray(np.broadcast_to(col[:, None, :], (self.height, self.width, 3)))

    def set_background(self, bg: str | Path | np.ndarray | None) -> None:
        self._bg = self._make_background(bg)

    # ------------------------------------------------------------------ sprite
    def _sprite(self, kind: str, text: str, build: Callable[[], Sprite]) -> Sprite:
        return self._sprites.get((kind, text, self.scale), build)

    def _place_label(self) -> PlacedSprite:
        s = self.scale
        sp = self._sprite("label", LABEL_TEXT, lambda: render_pill(
            LABEL_TEXT, max(12, int(28 * s)), fg=(255, 255, 255, 255), bg=(0, 0, 0, 150), bold=False))
        return PlacedSprite(sp, self.width - sp.width - int(_LABEL_MARGIN * s), int(_LABEL_MARGIN * s))

    def _place_badge(self, text: str) -> PlacedSprite:
        s = self.scale
        sp = self._sprite("badge", text, lambda: render_pill(
            text, max(14, int(64 * s)), fg=(255, 255, 255, 255), bg=(229, 57, 70, 240), bold=True,
            pad_x=int(36 * s), pad_y=int(14 * s)))
        return PlacedSprite(sp, int(_BADGE_XY[0] * s), int(_BADGE_XY[1] * s))

    def _place_viewer(self, viewer: str) -> PlacedSprite:
        s = self.scale
        name = viewer.lstrip("@")
        text = f"Đang tư vấn cho @{name}"
        sp = self._sprite("viewer", text, lambda: render_pill(
            text, max(14, int(42 * s)), fg=(255, 255, 255, 255), bg=(0, 0, 0, 170), bold=True,
            pad_x=int(40 * s), pad_y=int(16 * s)))
        return PlacedSprite(sp, (self.width - sp.width) // 2, int(_VIEWER_Y * s))

    def _current_clock(self) -> PlacedSprite:
        now_sec = time.strftime("%H:%M:%S")
        if now_sec != self._clock_sec or self._clock_sprite is None:
            s = self.scale
            sp = render_pill(f"LIVE  {now_sec}", max(12, int(26 * s)), fg=(255, 255, 255, 255),
                             bg=(15, 23, 42, 165), bold=True, pad_x=int(18 * s), pad_y=int(8 * s))
            self._clock_sec = now_sec
            self._clock_sprite = PlacedSprite(sp, int(_LABEL_MARGIN * s), int(_LABEL_MARGIN * s))
        return self._clock_sprite

    # ------------------------------------------------------------------ cảnh
    def set_scene(self, overlay: SceneOverlay | None) -> None:
        """Dựng trước mọi thứ nặng (PIL, mở video) ở thread gọi; thread tick chỉ đọc tham chiếu."""
        old = self._scene
        if overlay is None:
            new = _Scene(None, None, None, None, None, None)
        else:
            px, py, pw, ph = self._panel
            kind: str | None = None
            chart = None
            broll: BRollPlayer | None = None
            if overlay.show_size_chart and overlay.size_chart is not None:
                kind = "chart"
                chart = self._charts.get(overlay.size_chart.model_dump(exclude_none=True), pw, ph)
            elif overlay.broll_media_path:
                if old.broll is not None and str(old.broll.path) == str(self._resolve(overlay.broll_media_path)):
                    broll = old.broll   # cùng B-Roll: giữ nguyên player
                else:
                    try:
                        broll = BRollPlayer(self._resolve(overlay.broll_media_path), pw, ph)
                        broll.start()
                    except (OSError, ValueError) as e:
                        log.warning("B-Roll bị bỏ qua: %s", e)
                if broll is not None:
                    kind = "broll"
            badge = self._place_badge(overlay.price_badge_text) if overlay.price_badge_text else None
            viewer = self._place_viewer(overlay.highlight_viewer) if overlay.highlight_viewer else None
            new = _Scene(overlay.active_pin_index, kind, chart, broll, badge, viewer)
        with self._scene_lock:
            self._scene = new
        if old.broll is not None and old.broll is not new.broll:
            old.broll.stop()

    @property
    def panel_kind(self) -> str | None:
        return self._scene.panel_kind

    # ------------------------------------------------------------------ blend
    def _blend_rgba(self, dst: np.ndarray, src: np.ndarray) -> None:
        """dst (BGR view) = dst*(255-a)/255 + src.rgb*a/255, tất cả uint8 trong bộ đệm dựng sẵn."""
        h, w = src.shape[:2]
        b = self._bgr[:h, :w]
        a = self._a[:h, :w]
        cv2.mixChannels([src], [b, a], [2, 0, 1, 1, 0, 2, 3, 3])   # RGBA -> BGR + A
        # Đường nhanh khi toàn bộ clip đục (alpha=255 ở mọi pixel): kiểm tra nhanh 2 góc trước khi quét minMaxLoc.
        if int(a[0, 0, 0]) == 255 and int(a[-1, -1, 0]) == 255 and cv2.minMaxLoc(a)[0] >= 255.0:
            np.copyto(dst, b)
            return
        a3 = self._a3[:h, :w]
        iv = self._inv[:h, :w]
        t1 = self._t1[:h, :w]
        cv2.mixChannels([a], [a3], [0, 0, 0, 1, 0, 2])
        cv2.bitwise_not(a3, iv)
        cv2.multiply(b, a3, t1, scale=1.0 / 255.0)
        cv2.multiply(dst, iv, dst, scale=1.0 / 255.0)
        cv2.add(dst, t1, dst)

    def _blit_sprite(self, ps: PlacedSprite) -> None:
        sp = ps.sprite
        x0, y0 = max(0, ps.x), max(0, ps.y)
        x1, y1 = min(self.width, ps.x + sp.width), min(self.height, ps.y + sp.height)
        if x1 <= x0 or y1 <= y0:
            return
        sx0, sy0 = x0 - ps.x, y0 - ps.y
        roi = self._out[y0:y1, x0:x1]
        cv2.multiply(roi, sp.inv3[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)], roi, scale=1.0 / 255.0)
        cv2.add(roi, sp.premult[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)], roi)

    def _blit_mc(self, mc: RenderedFrame, sc: float, ox: int, oy: int) -> None:
        x0, y0, x1, y1 = mc.bounds
        if x1 <= x0 or y1 <= y0:
            return
        crop = mc.rgba[y0:y1, x0:x1]
        if sc == 1.0:
            src, dx, dy = crop, x0 + ox, y0 + oy
        else:
            dw = max(1, int(round((x1 - x0) * sc)))
            dh = max(1, int(round((y1 - y0) * sc)))
            dst = self._rs[:dh, :dw]
            cv2.resize(crop, (dw, dh), dst=dst, interpolation=cv2.INTER_AREA)
            src, dx, dy = dst, int(round(x0 * sc)) + ox, int(round(y0 * sc)) + oy
        h, w = src.shape[:2]
        cx0, cy0 = max(0, dx), max(0, dy)
        cx1, cy1 = min(self.width, dx + w), min(self.height, dy + h)
        if cx1 <= cx0 or cy1 <= cy0:
            return
        src = src[cy0 - dy:cy1 - dy, cx0 - dx:cx1 - dx]
        self._blend_rgba(self._out[cy0:cy1, cx0:cx1], src)

    # ------------------------------------------------------------------ compose
    def compose(self, mc: RenderedFrame | None) -> np.ndarray:
        """Ghép một khung. Trả về bộ đệm BGR nội bộ (H,W,3)."""
        t0 = time.perf_counter()
        scene = self._scene
        out = self._out
        np.copyto(out, self._bg)                                            # Lớp 1

        if scene.panel_kind is not None:                                    # Lớp 2
            px, py, pw, ph = self._panel
            if scene.panel_kind == "chart" and scene.chart is not None:
                np.copyto(out[py:py + ph, px:px + pw], scene.chart)
            elif scene.broll is not None:
                fr = scene.broll.next_frame()
                if fr is not None:
                    np.copyto(out[py:py + ph, px:px + pw], fr)

        if mc is not None:                                                  # Lớp 3
            if scene.panel_kind is None:
                self._blit_mc(mc, self.scale, 0, 0)
            else:
                self._blit_mc(mc, self._pip_scale, self._pip_off[0], self._pip_off[1])

        if scene.badge is not None:                                         # Lớp 4
            self._blit_sprite(scene.badge)
        if scene.viewer is not None:
            self._blit_sprite(scene.viewer)
        if self._show_clock:
            self._blit_sprite(self._current_clock())
        self._blit_sprite(self._label)                                      # Lớp 5 (luôn bật)

        dt = (time.perf_counter() - t0) * 1000.0
        self.last_ms = dt
        self._ms.append(dt)
        self.frames += 1
        return out

    def write_preview(self, dst_bgra: np.ndarray) -> None:
        """Thu nhỏ khung hiện tại thành BGRA (preview_h, preview_w, 4) ghi thẳng vào ``dst_bgra``."""
        cv2.resize(self._out, (self.preview_w, self.preview_h), dst=self._prev_bgr, interpolation=cv2.INTER_AREA)
        cv2.cvtColor(self._prev_bgr, cv2.COLOR_BGR2BGRA, dst=dst_bgra)

    # ------------------------------------------------------------------ thống kê / dọn dẹp
    def stats(self) -> dict[str, float]:
        ms = sorted(self._ms)
        if not ms:
            return {"frames": float(self.frames), "median_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0}
        return {"frames": float(self.frames), "median_ms": ms[(len(ms) - 1) // 2],
                "p99_ms": ms[min(len(ms) - 1, int(0.99 * len(ms)))], "max_ms": ms[-1]}

    def close(self) -> None:
        b = self._scene.broll
        self._scene = _Scene(None, None, None, None, None, None)
        if b is not None:
            b.stop()
