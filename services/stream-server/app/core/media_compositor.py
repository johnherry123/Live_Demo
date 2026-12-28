"""Live 25 FPS Compositor:
- Giải mã Video Loop / Video Reply / TVC (PyAV / OpenCV) & Ảnh tĩnh
- Tách phông xanh (Chroma Green HSV) & thay Background
- Chèn Banner 4 góc, Thẻ Sản Phẩm Đã Ghim, Nhãn LIVE / AI / REPLY / TVC
- Tổng hợp giọng đọc tiếng Việt Edge-TTS có cache đĩa
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Sequence

import av
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..models import (
    BackgroundMode,
    BannerConfig,
    BannerPosition,
    LiveStreamChannel,
    ProductItem,
    SceneItem,
)
from .portrait_animator import PortraitAnimator
from .regions import format_price, get_region_spec, infer_gtts_lang

log = logging.getLogger("stream_server.compositor")


def _find_font(bold: bool = False) -> str | None:
    candidates = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for c in candidates:
        if Path(c).exists():
            return c
    return None


class _FontPack:
    def __init__(self) -> None:
        self._reg_path = _find_font(bold=False)
        self._bold_path = _find_font(bold=True) or self._reg_path
        self._cache: dict[tuple[bool, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    def get(self, size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        key = (bold, size)
        if key not in self._cache:
            path = self._bold_path if bold else self._reg_path
            self._cache[key] = ImageFont.truetype(path, size) if path else ImageFont.load_default()
        return self._cache[key]


_FONTS = _FontPack()


def _fit_cover(img_bgr: np.ndarray, w: int, h: int) -> np.ndarray:
    sh, sw = img_bgr.shape[:2]
    if sh == h and sw == w:
        return img_bgr
    scale = max(w / max(1, sw), h / max(1, sh))
    nw, nh = max(w, int(round(sw * scale))), max(h, int(round(sh * scale)))
    resized = cv2.resize(img_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    x0 = max(0, (nw - w) // 2)
    y0 = max(0, (nh - h) // 2)
    return np.ascontiguousarray(resized[y0 : y0 + h, x0 : x0 + w])


class _StreamingVideoReader:
    """Đọc video dài vô hạn ở nhịp 25 FPS theo luồng (không cắt 10s, không ngốn RAM)."""

    def __init__(self, path: Path, w: int, h: int) -> None:
        self.path = path
        self.w = w
        self.h = h
        self.has_motion = False
        self._container: Any = None
        self._iter: Any = None
        self._time_base = 1.0 / 25.0
        self._cur_frame: np.ndarray | None = None
        self._next_frame: np.ndarray | None = None
        self._next_pts_sec = 0.0
        self._playback_sec = 0.0
        self._last_tick = -1
        self._probe_motion()

    def _open_stream(self) -> None:
        self.close()
        try:
            self._container = av.open(str(self.path))
            if self._container.streams.video:
                vs = self._container.streams.video[0]
                if vs.time_base:
                    self._time_base = float(vs.time_base)
                self._iter = iter(self._container.decode(video=0))
            else:
                self._iter = None
        except Exception as exc:
            log.warning("Không mở được video %s: %s", self.path, exc)
            self.close()

    def _read_next_decoded(self) -> tuple[np.ndarray, float] | None:
        if self._iter is None:
            return None
        try:
            frame = next(self._iter)
            arr = _fit_cover(frame.to_ndarray(format="bgr24"), self.w, self.h)
            pts_sec = float(frame.pts * self._time_base) if frame.pts is not None else self._next_pts_sec + 0.04
            return arr, pts_sec
        except StopIteration:
            return None
        except Exception as exc:
            log.warning("Lỗi decode frame %s: %s", self.path, exc)
            return None

    def _probe_motion(self) -> None:
        self._open_stream()
        samples: list[np.ndarray] = []
        for _ in range(8):
            item = self._read_next_decoded()
            if item is None:
                break
            samples.append(item[0])
            if len(samples) == 1:
                self._cur_frame = item[0]
                self._playback_sec = item[1]
            elif len(samples) == 2:
                self._next_frame = item[0]
                self._next_pts_sec = item[1]
        if len(samples) >= 2:
            diffs = [float(np.mean(np.abs(s.astype(np.float32) - samples[0].astype(np.float32)))) for s in samples[1:]]
            self.has_motion = max(diffs) >= 2.0
        self.reset()

    def reset(self) -> None:
        self._open_stream()
        first = self._read_next_decoded()
        if first is None:
            self._cur_frame = None
            self._next_frame = None
            self._playback_sec = 0.0
            self._next_pts_sec = 0.0
            return
        self._cur_frame = first[0]
        self._playback_sec = first[1]
        nxt = self._read_next_decoded()
        if nxt is not None:
            self._next_frame, self._next_pts_sec = nxt
        else:
            self._next_frame = first[0]
            self._next_pts_sec = first[1] + 0.04
        self._last_tick = -1

    def get_frame(self, tick: int) -> np.ndarray | None:
        if self._cur_frame is None:
            return None
        if tick == self._last_tick:
            return self._cur_frame
        self._last_tick = tick
        self._playback_sec += 0.04

        guard = 0
        while self._next_frame is not None and self._next_pts_sec <= self._playback_sec + 1e-4 and guard < 12:
            guard += 1
            self._cur_frame = self._next_frame
            nxt = self._read_next_decoded()
            if nxt is None:
                self.reset()
                break
            self._next_frame, self._next_pts_sec = nxt
        return self._cur_frame

    def close(self) -> None:
        self._iter = None
        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
            self._container = None


class MediaSourcePool:
    """Bộ đệm đọc khung hình 25 FPS hiệu năng cao từ cả .mp4 (streaming không giới hạn độ dài) và .png/.jpg."""

    def __init__(self) -> None:
        self._img_cache: dict[tuple[str, int, int], np.ndarray] = {}
        self._vid_readers: dict[tuple[str, int, int], _StreamingVideoReader] = {}

    def clear(self) -> None:
        self._img_cache.clear()
        for r in self._vid_readers.values():
            r.close()
        self._vid_readers.clear()

    def reset_video(self, path_str: str) -> None:
        if not path_str:
            return
        try:
            resolved = str(Path(path_str).resolve())
        except Exception:
            resolved = path_str
        for (k_path, _, _), r in self._vid_readers.items():
            if k_path == resolved:
                r.reset()

    def get_frame(self, path_str: str, tick: int, w: int, h: int) -> np.ndarray | None:
        frame, _ = self.get_frame_with_meta(path_str, tick, w, h)
        return frame

    def get_frame_with_meta(self, path_str: str, tick: int, w: int, h: int) -> tuple[np.ndarray | None, bool]:
        """Trả về (frame_bgr, has_native_motion). Ảnh tĩnh hoặc video lặp giả tĩnh trả về False để PortraitAnimator tạo cử động."""
        if not path_str:
            return None, False
        p = Path(path_str)
        if not p.exists() or not p.is_file():
            return None, False
        ext = p.suffix.lower()
        key = (str(p.resolve()), w, h)
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            if key not in self._img_cache:
                data = np.fromfile(str(p), dtype=np.uint8)
                img = cv2.imdecode(data, cv2.IMREAD_COLOR)
                if img is None:
                    return None, False
                self._img_cache[key] = _fit_cover(img, w, h)
            return self._img_cache[key], False

        reader = self._vid_readers.get(key)
        if reader is None:
            reader = _StreamingVideoReader(p, w, h)
            self._vid_readers[key] = reader
        frame = reader.get_frame(tick)
        return frame, reader.has_motion

    def get_thumbnail_rgba(self, path_str: str, size: int) -> Image.Image | None:
        if not path_str:
            return None
        p = Path(path_str)
        if not p.exists():
            return None
        try:
            with Image.open(p) as im:
                im = im.convert("RGBA")
                im.thumbnail((size, size))
                canvas = Image.new("RGBA", (size, size), (245, 244, 240, 255))
                ox = (size - im.width) // 2
                oy = (size - im.height) // 2
                canvas.paste(im, (ox, oy), im)
                return canvas
        except Exception:
            return None


def apply_chroma_green(fg_bgr: np.ndarray, bg_bgr: np.ndarray) -> np.ndarray:
    """Tách phông xanh HSV nhẹ & ghép mượt lên nền mới."""
    hsv = cv2.cvtColor(fg_bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array([35, 55, 45]), np.array([88, 255, 255]))
    if np.count_nonzero(mask) < fg_bgr.shape[0] * fg_bgr.shape[1] * 0.02:
        # Không phát hiện vùng xanh lá rõ rệt -> ghép khung PiP hiện đại góc gọn bên nền mới
        out = bg_bgr.copy()
        h, w = fg_bgr.shape[:2]
        pw, ph = int(w * 0.78), int(h * 0.78)
        fg_small = cv2.resize(fg_bgr, (pw, ph), interpolation=cv2.INTER_LINEAR)
        x0 = (w - pw) // 2
        y0 = int((h - ph) * 0.35)
        out[y0 : y0 + ph, x0 : x0 + pw] = fg_small
        cv2.rectangle(out, (x0, y0), (x0 + pw, y0 + ph), (255, 255, 255), 3)
        return out
    mask_f = cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (7, 7), 0)[:, :, None]
    return np.clip(fg_bgr * (1.0 - mask_f) + bg_bgr * mask_f, 0, 255).astype(np.uint8)


def _hex_rgb(hex_color: str) -> tuple[int, int, int]:
    s = hex_color.strip().lstrip("#")
    if len(s) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    return (224, 20, 27)


def _make_studio_backdrop(w: int, h: int, title: str) -> np.ndarray:
    canvas = np.zeros((h, w, 3), dtype=np.uint8)
    y_grad = np.linspace(38, 18, h, dtype=np.uint8)[:, None]
    canvas[:, :, 0] = y_grad
    canvas[:, :, 1] = np.linspace(32, 16, h, dtype=np.uint8)[:, None]
    canvas[:, :, 2] = np.linspace(48, 28, h, dtype=np.uint8)[:, None]
    img = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(img)
    draw.text((w // 2 - 140, h // 2 - 20), title[:36], fill=(240, 240, 245), font=_FONTS.get(28, bold=True))
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


class LiveFrameCompositor:
    """Bộ trộn 5 lớp 25 FPS cho Luồng Live Server."""

    def __init__(self, width: int = 540, height: int = 960) -> None:
        self.width = width
        self.height = height
        self.sources = MediaSourcePool()
        self.animator = PortraitAnimator(width=width, height=height)
        self._default_bg = _make_studio_backdrop(width, height, "BYSTREAM STUDIO 24/7")
        self._ov_key: tuple | None = None
        self._ov_y0: int = 0
        self._ov_y1: int = 0
        self._ov_slices: list[tuple[int, int, np.ndarray, np.ndarray]] = []
        self._cutaway_cache: dict[tuple[str, int, int], np.ndarray] = {}

    def _build_overlay_slices(
        self,
        stream: LiveStreamChannel,
        scene: SceneItem | None,
        pinned_product: ProductItem | None,
        override_badge: str,
        override_progress: float,
    ) -> None:
        w, h = self.width, self.height
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # Top Status Pill: LIVE / DRY-RUN + Viewers + Scene/Reply Badge + AI Label
        spec = get_region_spec(stream.region)
        pad = max(14, int(w * 0.032))
        pill_h = max(28, int(h * 0.034))
        live_bg = (224, 20, 27, 235) if not stream.dry_run else (217, 119, 6, 235)
        live_txt = "LIVE" if not stream.dry_run else "DRY-RUN"
        draw.rounded_rectangle([pad, pad, pad + 88, pad + pill_h], radius=pill_h // 2, fill=live_bg)
        draw.ellipse([pad + 10, pad + pill_h // 2 - 4, pad + 18, pad + pill_h // 2 + 4], fill=(255, 255, 255, 255))
        draw.text((pad + 24, pad + 6), live_txt, fill=(255, 255, 255, 255), font=_FONTS.get(14, bold=True))

        v_str = f"{stream.metrics.viewers:,}".replace(",", ".") + f" {spec.watching_suffix}"
        draw.rounded_rectangle([pad + 96, pad, pad + 214, pad + pill_h], radius=pill_h // 2, fill=(15, 23, 42, 185))
        draw.text((pad + 108, pad + 6), v_str, fill=(255, 255, 255, 240), font=_FONTS.get(13, bold=True))

        if stream.ai_host.show_ai_badge:
            ai_w = 92
            draw.rounded_rectangle([w - pad - ai_w, pad, w - pad, pad + pill_h], radius=pill_h // 2, fill=(15, 23, 42, 175))
            draw.text((w - pad - ai_w + 12, pad + 7), "AI STUDIO", fill=(248, 250, 252, 235), font=_FONTS.get(12, bold=True))

        if override_badge:
            by = pad + pill_h + 10
            draw.rounded_rectangle([pad, by, w - pad, by + 36], radius=10, fill=(20, 20, 19, 205), outline=(224, 20, 27, 230), width=2)
            draw.text((pad + 12, by + 9), override_badge[:44], fill=(255, 255, 255, 255), font=_FONTS.get(13, bold=True))
            if override_progress > 0:
                bar_w = int((w - pad * 2 - 24) * min(1.0, max(0.0, override_progress)))
                draw.rounded_rectangle([pad + 12, by + 29, pad + 12 + bar_w, by + 33], radius=2, fill=(224, 20, 27, 255))
        elif scene:
            by = pad + pill_h + 8
            draw.rounded_rectangle([pad, by, pad + 150, by + 24], radius=12, fill=(15, 23, 42, 145))
            draw.text((pad + 10, by + 4), f"{scene.name}", fill=(248, 250, 252, 225), font=_FONTS.get(12, bold=True))

        if stream.banner.enabled and stream.banner.text.strip():
            self._draw_banner(draw, w, h, pad, pill_h, stream.banner)

        if pinned_product is not None:
            self._draw_pinned_product(overlay, draw, w, h, pad, pinned_product, stream.banner, stream.region)

        ov_np = np.array(overlay)
        row_has = np.any(ov_np[:, :, 3] > 0, axis=1)
        slices: list[tuple[int, int, np.ndarray, np.ndarray]] = []
        in_seg = False
        seg_start = 0
        for y in range(h + 1):
            active_y = y < h and bool(row_has[y])
            if active_y and not in_seg:
                seg_start = y
                in_seg = True
            elif not active_y and in_seg:
                sub = ov_np[seg_start:y]
                alpha = sub[:, :, 3:4].astype(np.float32) / 255.0
                fg_pre = sub[:, :, [2, 1, 0]].astype(np.float32) * alpha
                inv_a = 1.0 - alpha
                slices.append((seg_start, y, fg_pre, inv_a))
                in_seg = False
        self._ov_slices = slices

    def render_frame(
        self,
        stream: LiveStreamChannel,
        scene: SceneItem | None,
        pinned_product: ProductItem | None,
        tick: int,
        override_media_path: str = "",
        override_badge: str = "",
        override_progress: float = 0.0,
        speech_energy: float = 0.0,
        cutaway: bool = False,
    ) -> np.ndarray:
        w, h = self.width, self.height

        # 1) Layer nền: Override (Video Reply / TVC) -> Scene chính
        active_path = override_media_path or (scene.media_path if scene else "")
        frame, has_native_motion = self.sources.get_frame_with_meta(active_path, tick, w, h)
        if cutaway and active_path:
            # Cutaway cận sản phẩm: không áp chuyển động khuôn mặt lên ảnh sản phẩm
            has_native_motion = True
            if Path(active_path).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                card = self._cutaway_card(active_path, w, h)
                if card is not None:
                    frame = card
        if frame is None:
            frame = self._default_bg.copy()
        else:
            frame = frame.copy()

        # 2) Tạo chuyển động chân thực (chớp mắt, thở, lắc/gật đầu, mở miệng theo giọng nói) trước khi ghép khung nền
        if active_path and not has_native_motion:
            frame = self.animator.animate(frame, source_key=active_path, tick=tick, speech_energy=speech_energy)

        # 3) Tách phông xanh / ghép khung PiP lên nền mới sau cùng để viền khung luôn thẳng sắc nét
        if not override_media_path and scene and scene.background_mode == BackgroundMode.CHROMA_GREEN:
            bg = self.sources.get_frame(scene.chroma_bg_path, tick, w, h)
            if bg is not None:
                frame = apply_chroma_green(frame, bg)

        # 3) Kết hợp lớp đồ hoạ (PIL overlay được cache theo state -> chỉ tốn ~1ms/frame)
        key = (
            stream.region,
            stream.dry_run,
            stream.metrics.viewers,
            stream.ai_host.show_ai_badge,
            scene.name if scene else "",
            override_badge,
            round(override_progress, 2),
            stream.banner.model_dump_json(),
            pinned_product.id if pinned_product else "",
            pinned_product.name if pinned_product else "",
            pinned_product.price_vnd if pinned_product else 0,
            pinned_product.pin_index if pinned_product else 0,
            pinned_product.image_path if pinned_product else "",
        )
        if key != self._ov_key:
            self._build_overlay_slices(stream, scene, pinned_product, override_badge, override_progress)
            self._ov_key = key

        for y0, y1, fg_pre, inv_a in self._ov_slices:
            roi = frame[y0:y1].astype(np.float32)
            frame[y0:y1] = np.clip(fg_pre + roi * inv_a, 0, 255).astype(np.uint8)
        return frame

    def _cutaway_card(self, path: str, w: int, h: int) -> np.ndarray | None:
        """Ảnh sản phẩm nguyên vẹn (không cắt xén) đặt giữa nền mờ cùng tông -> khung cận cảnh 9:16."""
        key = (path, w, h)
        cached = self._cutaway_cache.get(key)
        if cached is not None:
            return cached
        img = cv2.imread(path, cv2.IMREAD_COLOR)
        if img is None:
            return None
        small = cv2.resize(_fit_cover(img, w // 4, h // 4), (w, h), interpolation=cv2.INTER_LINEAR)
        bg = cv2.GaussianBlur(small, (0, 0), 18)
        bg = (bg.astype(np.float32) * 0.55).astype(np.uint8)
        ih, iw = img.shape[:2]
        scale = min(w * 0.88 / iw, h * 0.58 / ih)
        nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
        fg = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
        x0, y0 = (w - nw) // 2, int(h * 0.12)
        bg[y0 : y0 + nh, x0 : x0 + nw] = fg
        cv2.rectangle(bg, (x0 - 3, y0 - 3), (x0 + nw + 2, y0 + nh + 2), (255, 255, 255), 3)
        if len(self._cutaway_cache) >= 12:
            self._cutaway_cache.clear()
        self._cutaway_cache[key] = bg
        return bg

    def _draw_banner(self, draw: ImageDraw.ImageDraw, w: int, h: int, pad: int, pill_h: int, banner: BannerConfig) -> None:
        bw = min(w - pad * 2, int(w * 0.62))
        bh = 74
        top_offset = pad + pill_h + 44
        bot_offset = pad + 14
        pos = banner.position
        if pos == BannerPosition.TOP_LEFT:
            x0, y0 = pad, top_offset
        elif pos == BannerPosition.TOP_RIGHT:
            x0, y0 = w - pad - bw, top_offset
        elif pos == BannerPosition.BOTTOM_RIGHT:
            x0, y0 = w - pad - bw, h - bot_offset - bh
        else:  # BOTTOM_LEFT
            x0, y0 = pad, h - bot_offset - bh

        r, g, b = _hex_rgb(banner.bg_color)
        draw.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=12, fill=(r, g, b, 232), outline=(255, 255, 255, 190), width=2)
        if banner.badge_text.strip():
            draw.rounded_rectangle([x0 + 10, y0 + 8, x0 + 108, y0 + 26], radius=6, fill=(255, 255, 255, 240))
            draw.text((x0 + 16, y0 + 10), banner.badge_text[:12], fill=(r, g, b, 255), font=_FONTS.get(11, bold=True))
        draw.text((x0 + 10, y0 + 30), banner.text[:30], fill=(255, 255, 255, 255), font=_FONTS.get(15, bold=True))
        if banner.subtext.strip():
            draw.text((x0 + 10, y0 + 52), banner.subtext[:36], fill=(255, 245, 245, 230), font=_FONTS.get(12, bold=False))

    def _draw_pinned_product(
        self,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        w: int,
        h: int,
        pad: int,
        product: ProductItem,
        banner: BannerConfig,
        region: str = "VN",
    ) -> None:
        cw = min(w - pad * 2, int(w * 0.88))
        ch = 84
        # Tránh đè Banner nếu Banner nằm ở góc dưới
        banner_at_bottom = banner.enabled and banner.position in (BannerPosition.BOTTOM_LEFT, BannerPosition.BOTTOM_RIGHT)
        y0 = h - pad - ch - (90 if banner_at_bottom else 14)
        x0 = (w - cw) // 2

        draw.rounded_rectangle([x0, y0, x0 + cw, y0 + ch], radius=14, fill=(255, 255, 255, 242), outline=(224, 20, 27, 220), width=2)
        thumb = self.sources.get_thumbnail_rgba(product.image_path, 64)
        if thumb is not None:
            overlay.paste(thumb, (x0 + 10, y0 + 10), thumb)
        else:
            draw.rounded_rectangle([x0 + 10, y0 + 10, x0 + 74, y0 + 74], radius=8, fill=(241, 245, 249, 255))
            draw.text((x0 + 22, y0 + 34), f"#{product.pin_index:02d}", fill=(224, 20, 27, 255), font=_FONTS.get(16, bold=True))

        spec = get_region_spec(region)
        tx = x0 + 84
        pin_label = f"{spec.pin_prefix} {product.pin_index:02d}" if spec.pin_prefix != "#" else f"#{product.pin_index:02d}"
        draw.rounded_rectangle([tx, y0 + 10, tx + 62, y0 + 28], radius=5, fill=(254, 226, 226, 255))
        draw.text((tx + 8, y0 + 12), pin_label, fill=(224, 20, 27, 255), font=_FONTS.get(11, bold=True))
        draw.text((tx + 70, y0 + 11), product.name[:26], fill=(20, 20, 19, 255), font=_FONTS.get(14, bold=True))
        draw.text((tx, y0 + 40), format_price(product.price_vnd, spec.code), fill=(224, 20, 27, 255), font=_FONTS.get(18, bold=True))

        btn_w = 82
        bx = x0 + cw - btn_w - 10
        draw.rounded_rectangle([bx, y0 + 44, bx + btn_w, y0 + 72], radius=8, fill=(224, 20, 27, 255))
        draw.text((bx + 12, y0 + 50), spec.pinned_label[:10], fill=(255, 255, 255, 255), font=_FONTS.get(13, bold=True))


def _split_tts_chunks(text: str, max_len: int = 160) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_len:
        return [clean] if clean else []
    chunks: list[str] = []
    cur = ""
    for part in re.split(r"(?<=[.!?,;:])\s+", clean):
        if len(part) > max_len:
            words = part.split(" ")
            for w in words:
                if len(cur) + len(w) + 1 <= max_len:
                    cur = f"{cur} {w}".strip()
                else:
                    if cur:
                        chunks.append(cur)
                    cur = w
        elif len(cur) + len(part) + 1 <= max_len:
            cur = f"{cur} {part}".strip()
        else:
            if cur:
                chunks.append(cur)
            cur = part
    if cur:
        chunks.append(cur)
    return chunks


def _decode_mp3_bytes_to_stereo44k(mp3_bytes: bytes) -> np.ndarray | None:
    if len(mp3_bytes) < 256:
        return None
    try:
        chunks: list[np.ndarray] = []
        resampler = av.AudioResampler(format="s16", layout="stereo", rate=44100)
        with av.open(io.BytesIO(mp3_bytes), format="mp3") as container:
            for frame in container.decode(audio=0):
                for rf in resampler.resample(frame):
                    chunks.append(rf.to_ndarray().reshape(-1, 2))
            for rf in resampler.resample(None):
                chunks.append(rf.to_ndarray().reshape(-1, 2))
        if chunks:
            return np.concatenate(chunks, axis=0).astype(np.int16)
    except Exception as exc:
        log.warning("Lỗi giải mã MP3 TTS: %s", exc)
    return None


def ensure_audio_wav_cache(media_path: str, cache_dir: Path) -> Path | None:
    """Trích xuất luồng âm thanh từ Video MP4 hoặc Audio MP3/WAV thành file WAV 44.1kHz stereo trên đĩa (không ngốn RAM)."""
    if not media_path:
        return None
    src = Path(media_path)
    if not src.exists() or not src.is_file():
        return None
    ext = src.suffix.lower()
    if ext not in (".mp4", ".mov", ".webm", ".mkv", ".wav", ".mp3", ".m4a"):
        return None
    cache_dir.mkdir(parents=True, exist_ok=True)
    st = src.stat()
    key = hashlib.sha1(f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:16]
    wav_path = cache_dir / f"track_{key}.wav"
    none_marker = cache_dir / f"track_{key}.none"
    if none_marker.exists():
        return None
    if wav_path.exists() and wav_path.stat().st_size >= 512:
        return wav_path

    tmp_wav = wav_path.with_suffix(".tmp.wav")
    wrote_frames = 0
    try:
        resampler = av.AudioResampler(format="s16", layout="stereo", rate=44100)
        with av.open(str(src)) as container:
            if not container.streams.audio:
                none_marker.write_text("no-audio", encoding="utf-8")
                return None
            with wave.open(str(tmp_wav), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(44100)
                for frame in container.decode(audio=0):
                    for rf in resampler.resample(frame):
                        arr = rf.to_ndarray().reshape(-1, 2).astype(np.int16)
                        if len(arr) > 0:
                            wf.writeframes(arr.tobytes())
                            wrote_frames += len(arr)
                for rf in resampler.resample(None):
                    arr = rf.to_ndarray().reshape(-1, 2).astype(np.int16)
                    if len(arr) > 0:
                        wf.writeframes(arr.tobytes())
                        wrote_frames += len(arr)
        if wrote_frames > 0 and tmp_wav.exists() and tmp_wav.stat().st_size >= 512:
            tmp_wav.replace(wav_path)
            return wav_path
        none_marker.write_text("empty-audio", encoding="utf-8")
        return None
    except Exception as exc:
        log.warning("Không giải mã được âm thanh gốc từ %s: %s", src.name, exc)
        return None
    finally:
        tmp_wav.unlink(missing_ok=True)


class AudioLoopReader:
    """Đọc vòng lặp vô hạn từng block 40ms (1764 stereo samples) trực tiếp từ file WAV trên đĩa."""

    def __init__(self, wav_path: Path | None) -> None:
        self.wav_path = wav_path
        self._wf: Any = None
        if wav_path and wav_path.exists():
            try:
                self._wf = wave.open(str(wav_path), "rb")
                if self._wf.getnchannels() != 2 or self._wf.getframerate() != 44100 or self._wf.getnframes() == 0:
                    self.close()
            except Exception:
                self.close()

    def reset(self) -> None:
        if self._wf is not None:
            try:
                self._wf.rewind()
            except Exception:
                pass

    def next_chunk(self, samples: int = 1764) -> np.ndarray | None:
        if self._wf is None:
            return None
        need = samples
        parts: list[np.ndarray] = []
        guards = 0
        while need > 0 and guards < 4:
            guards += 1
            raw = self._wf.readframes(need)
            if not raw:
                self._wf.rewind()
                raw = self._wf.readframes(need)
                if not raw:
                    break
            arr = np.frombuffer(raw, dtype=np.int16).reshape(-1, 2)
            parts.append(arr)
            need -= len(arr)
            if need > 0:
                self._wf.rewind()
        if not parts:
            return None
        out = parts[0] if len(parts) == 1 else np.concatenate(parts, axis=0)
        if len(out) < samples:
            pad = np.zeros((samples - len(out), 2), dtype=np.int16)
            out = np.concatenate([out, pad], axis=0)
        return out[:samples]

    def close(self) -> None:
        if self._wf is not None:
            try:
                self._wf.close()
            except Exception:
                pass
            self._wf = None


def _download_gtts_wav_sync(text: str, wav_path: Path, lang: str = "vi") -> bool:
    tmp_wav = wav_path.with_suffix(".tmp.wav")
    all_pcm: list[np.ndarray] = []
    try:
        for chunk in _split_tts_chunks(text):
            q = urllib.parse.urlencode({"ie": "UTF-8", "client": "tw-ob", "tl": lang, "q": chunk})
            req = urllib.request.Request(
                f"https://translate.googleapis.com/translate_tts?{q}",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                data = resp.read()
            pcm = _decode_mp3_bytes_to_stereo44k(data)
            if pcm is not None and len(pcm) > 0:
                all_pcm.append(pcm)
                # Ngắt hơi nhẹ 120ms giữa các câu
                all_pcm.append(np.zeros((5292, 2), dtype=np.int16))
        if not all_pcm:
            return False
        combined = np.concatenate(all_pcm, axis=0)
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(44100)
            wf.writeframes(combined.tobytes())
        if tmp_wav.exists() and tmp_wav.stat().st_size >= 512:
            tmp_wav.replace(wav_path)
            return True
    except Exception as exc:
        log.warning("Google TTS fallback lỗi (%s): %s", lang, exc)
    finally:
        tmp_wav.unlink(missing_ok=True)
    return False


async def synthesize_tts_with_file_async(
    text: str,
    voice_id: str,
    speed_pct: int,
    cache_dir: Path,
    region: str = "VN",
) -> tuple[np.ndarray | None, str | None]:
    """Tổng hợp giọng nói đa ngôn ngữ qua edge-tts (ưu tiên) hoặc Google Translate TTS (fallback) -> (PCM 44.1kHz stereo, audio_file)."""
    if not text.strip():
        return None, None
    cache_dir.mkdir(parents=True, exist_ok=True)
    rate_delta = speed_pct - 100
    rate_str = f"{rate_delta:+d}%"
    h = hashlib.sha1(f"{voice_id}|{rate_str}|{text}".encode("utf-8")).hexdigest()[:16]
    mp3_path = cache_dir / f"{h}.mp3"
    wav_path = cache_dir / f"{h}.wav"

    # Dọn tệp lỗi 0-byte nếu từng lưu trước đây
    for p in (mp3_path, wav_path):
        if p.exists() and p.stat().st_size < 256:
            p.unlink(missing_ok=True)

    # 1) Kiểm tra cache có sẵn
    if mp3_path.exists():
        pcm = _decode_mp3_bytes_to_stereo44k(mp3_path.read_bytes())
        if pcm is not None:
            return pcm, str(mp3_path)
        mp3_path.unlink(missing_ok=True)

    if wav_path.exists():
        try:
            with wave.open(str(wav_path), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
            arr = np.frombuffer(raw, dtype=np.int16).reshape(-1, 2)
            if len(arr) > 0:
                return arr, str(wav_path)
        except Exception:
            wav_path.unlink(missing_ok=True)

    # 2) Thử Edge-TTS bằng file tạm trước khi rename (tránh rác 0-byte)
    tmp_mp3 = cache_dir / f"{h}.tmp.mp3"
    try:
        import edge_tts  # type: ignore

        comm = edge_tts.Communicate(text, voice=voice_id, rate=rate_str)
        await asyncio.wait_for(comm.save(str(tmp_mp3)), timeout=6.0)
        if tmp_mp3.exists() and tmp_mp3.stat().st_size >= 256:
            tmp_mp3.replace(mp3_path)
            pcm = _decode_mp3_bytes_to_stereo44k(mp3_path.read_bytes())
            if pcm is not None:
                return pcm, str(mp3_path)
    except Exception as exc:
        log.info("Edge-TTS không khả dụng (%s), chuyển sang Google TTS fallback.", exc)
    finally:
        tmp_mp3.unlink(missing_ok=True)

    # 3) Fallback tin cậy sang Google TTS theo đúng ngôn ngữ -> cached WAV 44.1kHz
    gtts_lang = infer_gtts_lang(voice_id, region)
    ok_gtts = await asyncio.to_thread(_download_gtts_wav_sync, text, wav_path, gtts_lang)
    if ok_gtts and wav_path.exists():
        with wave.open(str(wav_path), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
        arr = np.frombuffer(raw, dtype=np.int16).reshape(-1, 2)
        if len(arr) > 0:
            return arr, str(wav_path)
    return None, None


async def synthesize_tts_pcm_async(text: str, voice_id: str, speed_pct: int, cache_dir: Path, region: str = "VN") -> np.ndarray | None:
    pcm, _ = await synthesize_tts_with_file_async(text, voice_id, speed_pct, cache_dir, region=region)
    return pcm
