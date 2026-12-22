"""Dựng bitmap chữ (PIL) cho Layer 2/4/5: pill, thẻ giá, thanh trạng thái, bảng size. Có cache theo nội dung.

Font Windows: Segoe UI (hỗ trợ đầy đủ dấu tiếng Việt) / Arial Bold. Nếu không tìm thấy font nào,
dùng font mặc định của PIL (KHÔNG có dấu tiếng Việt) và ghi cảnh báo.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("broadcast_engine.compositing")

_WIN_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_MAC_FONTS = [
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Tahoma.ttf",
    "/System/Library/Fonts/SFNS.ttf",
    "/Library/Fonts/Arial.ttf",
]
_MAC_BOLD_FONTS = [
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Tahoma Bold.ttf",
    "/System/Library/Fonts/SFNS.ttf",
    "/Library/Fonts/Arial Bold.ttf",
]
_REGULAR = [str(_WIN_FONTS / "segoeui.ttf"), str(_WIN_FONTS / "arial.ttf"), *_MAC_FONTS, "DejaVuSans.ttf"]
_BOLD = [str(_WIN_FONTS / "segoeuib.ttf"), str(_WIN_FONTS / "arialbd.ttf"), *_MAC_BOLD_FONTS, "DejaVuSans-Bold.ttf"]

_font_cache: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_font_lock = threading.Lock()
_warned = False


def load_font(px: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    global _warned
    key = (px, bold)
    with _font_lock:
        f = _font_cache.get(key)
        if f is not None:
            return f
        for cand in (_BOLD if bold else _REGULAR):
            try:
                f = ImageFont.truetype(cand, px)
                break
            except OSError:
                continue
        if f is None:
            if not _warned:
                log.warning("không tìm thấy font TrueType hỗ trợ tiếng Việt; dùng font mặc định PIL")
                _warned = True
            f = ImageFont.load_default()
        _font_cache[key] = f
        return f


@dataclass(frozen=True)
class Sprite:
    """Bitmap đã nhân sẵn alpha: ``out = out * inv3 / 255 + premult``. Chỉ 2 phép cv2 khi vẽ."""

    premult: np.ndarray   # (h,w,3) uint8 BGR * alpha/255
    inv3: np.ndarray      # (h,w,3) uint8 = 255 - alpha
    alpha: np.ndarray     # (h,w) uint8 (để test/kiểm tra)

    @property
    def width(self) -> int:
        return int(self.premult.shape[1])

    @property
    def height(self) -> int:
        return int(self.premult.shape[0])


def _sprite_from_rgba(img: Image.Image) -> Sprite:
    arr = np.asarray(img.convert("RGBA"), dtype=np.uint8)
    a = arr[..., 3]
    rgb = arr[..., :3].astype(np.uint16)
    premult_rgb = ((rgb * a[..., None].astype(np.uint16) + 127) // 255).astype(np.uint8)
    premult_bgr = np.ascontiguousarray(premult_rgb[..., ::-1])
    inv = np.ascontiguousarray(np.repeat((255 - a)[..., None], 3, axis=2))
    return Sprite(premult_bgr, inv, np.ascontiguousarray(a))


def render_pill(text: str, font_px: int, fg: tuple[int, int, int, int] = (255, 255, 255, 255),
                bg: tuple[int, int, int, int] = (0, 0, 0, 150), pad_x: int | None = None, pad_y: int | None = None,
                radius: int | None = None, bold: bool = False, min_width: int = 0) -> Sprite:
    """Viên thuốc bo góc chứa một dòng chữ."""
    font = load_font(font_px, bold)
    pad_x = pad_x if pad_x is not None else font_px // 2
    pad_y = pad_y if pad_y is not None else font_px // 4
    probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    l, t, r, b = probe.textbbox((0, 0), text, font=font)
    tw, th = r - l, b - t
    w = max(min_width, tw + 2 * pad_x)
    h = th + 2 * pad_y + font_px // 5
    base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius if radius is not None else h // 2, fill=bg)
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(((w - tw) // 2 - l, pad_y - t + font_px // 10), text, font=font, fill=fg)
    return _sprite_from_rgba(Image.alpha_composite(base, layer))


class SpriteCache:
    """Cache bitmap chữ (khoá = tham số dựng); giới hạn kích thước, LRU."""

    def __init__(self, max_items: int = 64) -> None:
        self._max = max_items
        self._d: OrderedDict[tuple, Sprite] = OrderedDict()
        self._lock = threading.Lock()
        self.builds = 0

    def get(self, key: tuple, build) -> Sprite:  # type: ignore[no-untyped-def]
        with self._lock:
            s = self._d.get(key)
            if s is not None:
                self._d.move_to_end(key)
                return s
        s = build()
        with self._lock:
            self.builds += 1
            self._d[key] = s
            while len(self._d) > self._max:
                self._d.popitem(last=False)
        return s


def table_hash(table_json: dict, w: int, h: int) -> str:
    raw = json.dumps([table_json, w, h], sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def render_size_chart(table: dict, width: int, height: int) -> np.ndarray:
    """Bảng size -> ảnh BGR đục (height,width,3). ``table`` = SizeChartTable.model_dump()."""
    s = width / 1000.0
    img = Image.new("RGB", (width, height), (250, 250, 252))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, width - 1, height - 1), outline=(255, 107, 53), width=max(2, int(6 * s)))
    pad = int(28 * s)
    y = pad
    title = table.get("title")
    if title:
        f = load_font(int(46 * s), True)
        d.text((pad, y), title, font=f, fill=(30, 30, 40))
        y += int(46 * s * 1.6)
    headers: list[str] = table["headers"]
    rows: list[list[str]] = table["rows"]
    ncols = len(headers)
    n_lines = len(rows) + 1
    avail = height - y - pad
    row_h = min(int(84 * s), max(8, avail // max(1, n_lines)))
    font_px = max(12, int(row_h * 0.52))
    f_head = load_font(font_px, True)
    f_cell = load_font(font_px, False)
    f_cell_b = load_font(font_px, True)
    col_w = (width - 2 * pad) // ncols
    hl = table.get("highlight_row_index")
    # hàng tiêu đề
    d.rectangle((pad, y, width - pad, y + row_h), fill=(255, 107, 53))
    for c, h in enumerate(headers):
        d.text((pad + c * col_w + int(14 * s), y + (row_h - font_px) // 2 - 2), h, font=f_head, fill=(255, 255, 255))
    y += row_h
    for r, row in enumerate(rows):
        is_hl = hl is not None and r == hl
        fill = (255, 236, 179) if is_hl else ((238, 240, 245) if r % 2 == 0 else (250, 250, 252))
        d.rectangle((pad, y, width - pad, y + row_h), fill=fill)
        for c, cell in enumerate(row):
            d.text((pad + c * col_w + int(14 * s), y + (row_h - font_px) // 2 - 2), cell,
                   font=f_cell_b if is_hl else f_cell, fill=(25, 25, 35))
        y += row_h
    arr = np.asarray(img, dtype=np.uint8)
    return np.ascontiguousarray(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR))


class ChartCache:
    def __init__(self, max_items: int = 8) -> None:
        self._max = max_items
        self._d: OrderedDict[str, np.ndarray] = OrderedDict()
        self._lock = threading.Lock()
        self.builds = 0

    def get(self, table: dict, width: int, height: int) -> np.ndarray:
        key = table_hash(table, width, height)
        with self._lock:
            hit = self._d.get(key)
            if hit is not None:
                self._d.move_to_end(key)
                return hit
        img = render_size_chart(table, width, height)
        with self._lock:
            self.builds += 1
            self._d[key] = img
            while len(self._d) > self._max:
                self._d.popitem(last=False)
        return img


def load_image_bgr(path: str | Path) -> np.ndarray:
    """Đọc ảnh bằng np.fromfile (an toàn với đường dẫn Unicode trên Windows)."""
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"không đọc được ảnh: {path}")
    return img


def cover_resize(img: np.ndarray, width: int, height: int) -> np.ndarray:
    """Co giãn kiểu 'cover' rồi cắt giữa về đúng (height,width)."""
    h, w = img.shape[:2]
    sc = max(width / w, height / h)
    nw, nh = max(width, int(round(w * sc))), max(height, int(round(h * sc)))
    r = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if sc < 1 else cv2.INTER_LINEAR)
    x0, y0 = (nw - width) // 2, (nh - height) // 2
    return np.ascontiguousarray(r[y0:y0 + height, x0:x0 + width])
