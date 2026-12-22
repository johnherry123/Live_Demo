"""Real Packshot Compositing (SRS FR-S1.1.2) — ghép ảnh sản phẩm THẬT lên bàn, khoá cứng pixel sản phẩm.

Nguyên tắc:
  1. Sản phẩm = PNG RGBA (mask alpha). Vùng lõi mask (đã co 2px) được dán NGUYÊN VẸN, không chỉnh màu/sáng.
  2. Ánh sáng/bóng (contact shadow, bóng đổ, phản chiếu mặt bàn) chỉ được vẽ LÊN ẢNH NỀN, TRƯỚC khi dán sản phẩm,
     nên tuyệt đối không chạm vào pixel sản phẩm.
  3. Sau khi ghép, script tự kiểm chứng: (a) lõi mask == ảnh sản phẩm đã resize; (b) pixel ngoài vùng hiệu ứng == ảnh nền.

Dùng:  python tools/compose_packshot.py --base BASE.png --product PRODUCT.png --out OUT.png
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter


# ----------------------------------------------------------------------------- cutout
def cutout_from_white_background(src: Image.Image, tol: int = 10) -> Image.Image:
    """Tách nền trắng bằng flood-fill từ 4 góc (nền liên thông với biên ảnh), rồi lấp lỗ.
    Chỉ dùng khi ảnh chưa có alpha; ảnh PNG đã có alpha thì dùng thẳng."""
    rgb = src.convert("RGB")
    marker = (255, 0, 255)
    work = rgb.copy()
    for xy in [(0, 0), (work.width - 1, 0), (0, work.height - 1), (work.width - 1, work.height - 1)]:
        if work.getpixel(xy) != marker:
            ImageDraw.floodfill(work, xy, marker, thresh=tol)
    bg = np.all(np.asarray(work) == marker, axis=2)
    fg = Image.fromarray((~bg * 255).astype(np.uint8), "L")
    # loại nhiễu nhỏ rồi làm đầy lỗ nhỏ: mở/đóng bằng MinFilter/MaxFilter
    fg = fg.filter(ImageFilter.MedianFilter(5))
    fg = fg.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(7))
    bbox = fg.getbbox()
    out = rgb.convert("RGBA")
    out.putalpha(fg)
    return out.crop(bbox)


# ----------------------------------------------------------------------------- effects
def _ellipse_layer(size, cx, cy, rx, ry, blur):
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=255)
    return m.filter(ImageFilter.GaussianBlur(blur))


def _scale_mask(mask: Image.Image, opacity: float) -> np.ndarray:
    return np.asarray(mask, dtype=np.float32) / 255.0 * opacity


def compose(base: Image.Image, product: Image.Image, *, height: int, cx: int, base_y: int,
            shadow_color=(28, 16, 8)) -> tuple[Image.Image, Image.Image, dict]:
    W, H = base.size
    scale = height / product.height
    pw = round(product.width * scale)
    prod = product.resize((pw, height), Image.LANCZOS)  # lần resample DUY NHẤT của pixel sản phẩm
    alpha = prod.getchannel("A")
    x0, y0 = cx - pw // 2, base_y - height
    x1 = x0 + pw

    canvas = np.asarray(base.convert("RGB"), dtype=np.float32)
    sc = np.array(shadow_color, dtype=np.float32)

    def darken(opacity_map: np.ndarray) -> None:
        nonlocal canvas
        a = opacity_map[..., None]
        canvas = canvas * (1 - a) + sc * a

    size = (W, H)
    # (1) bóng môi trường rộng, mềm, lệch phải (đèn key phía trên-trái)
    darken(_scale_mask(_ellipse_layer(size, cx + pw * 0.14, base_y + 6, pw * 0.78, 20, 16), 0.32))
    # (2) bóng đổ ra phía sau-phải: hình bình hành mờ
    cast = Image.new("L", size, 0)
    ImageDraw.Draw(cast).polygon(
        [(x1 - 6, base_y + 2), (x1 + pw * 0.62, base_y - 20), (x1 + pw * 0.70, base_y - 38), (x1 - 6, base_y - 34)], fill=255)
    darken(_scale_mask(cast.filter(ImageFilter.GaussianBlur(9)), 0.22))
    # (3) contact shadow: mảnh, đậm, sát chân hộp
    darken(_scale_mask(_ellipse_layer(size, cx + 2, base_y + 1, pw * 0.52, 5, 3.2), 0.62))

    # (4) phản chiếu mờ trên mặt gỗ bóng nhẹ: lật dọc phần chân sản phẩm, mờ dần
    refl_h = int(height * 0.26)
    strip = prod.crop((0, height - refl_h, pw, height)).transpose(Image.FLIP_TOP_BOTTOM)
    ramp = np.linspace(0.20, 0.0, refl_h, dtype=np.float32)[:, None]
    ra = (np.asarray(strip.getchannel("A"), dtype=np.float32) / 255.0) * ramp
    ra_img = Image.fromarray((ra * 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(1.6))
    rgb_blur = strip.convert("RGB").filter(ImageFilter.GaussianBlur(1.6))
    ry0 = base_y + 3
    ra_full = np.zeros((H, W), np.float32)
    rgb_full = np.zeros((H, W, 3), np.float32)
    hh = min(refl_h, H - ry0)
    ra_full[ry0:ry0 + hh, x0:x1] = np.asarray(ra_img, dtype=np.float32)[:hh] / 255.0
    rgb_full[ry0:ry0 + hh, x0:x1] = np.asarray(rgb_blur, dtype=np.float32)[:hh]
    a = ra_full[..., None]
    canvas = canvas * (1 - a) + rgb_full * a

    # (5) ánh phản chiếu đèn key ấm trên mặt bàn, cạnh trái sản phẩm (screen nhẹ)
    glow = _scale_mask(_ellipse_layer(size, x0 - pw * 0.55, base_y + 14, pw * 0.7, 10, 12), 0.10)[..., None]
    warm = np.array([255, 226, 180], np.float32)
    canvas = 255 - (255 - canvas) * (255 - warm * glow) / 255.0

    effects_only = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), "RGB")

    # (6) dán sản phẩm CUỐI CÙNG. Lõi (alpha co 2px) = 255 tuyệt đối; chỉ rìa 2px có anti-alias.
    core = alpha.point(lambda v: 255 if v > 250 else 0).filter(ImageFilter.MinFilter(5))
    locked_alpha = ImageChops.lighter(alpha, core)
    result = effects_only.copy()
    result.paste(prod.convert("RGB"), (x0, y0), locked_alpha)

    full_mask = Image.new("L", size, 0)
    full_mask.paste(core, (x0, y0))
    meta = {"x0": x0, "y0": y0, "w": pw, "h": height, "scale": scale, "effects_only": effects_only,
            "prod": prod, "core": core}
    return result, full_mask, meta


def verify(base: Image.Image, result: Image.Image, mask: Image.Image, meta: dict) -> dict:
    x0, y0 = meta["x0"], meta["y0"]
    r = np.asarray(result.convert("RGB"))
    p = np.asarray(meta["prod"].convert("RGB"))
    m = np.asarray(meta["core"]) > 0
    h, w = p.shape[:2]
    region = r[y0:y0 + h, x0:x0 + w]
    diff = np.abs(region.astype(int) - p.astype(int)).max(axis=2)
    locked_total = int(m.sum())
    locked_diff = int((diff[m] > 0).sum())
    b = np.asarray(base.convert("RGB")).astype(int)
    changed = (np.abs(r.astype(int) - b).max(axis=2) > 0)
    ys, xs = np.where(changed)
    return {
        "locked_product_pixels": locked_total,
        "locked_pixels_differing_from_packshot": locked_diff,
        "locked_pixels_identical": locked_diff == 0,
        "locked_region_sha256": hashlib.sha256(p[m].tobytes()).hexdigest(),
        "pixels_changed_vs_base": int(changed.sum()),
        "changed_bbox_xyxy": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if len(xs) else None,
        "changed_pixels_outside_effect_zone": int(changed[:int(meta["y0"] - 5)].sum()),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--product", required=True, help="PNG RGBA; nếu không có alpha sẽ tách nền trắng")
    ap.add_argument("--out", required=True)
    ap.add_argument("--height", type=int, default=340)
    ap.add_argument("--cx", type=int, default=880)
    ap.add_argument("--base-y", type=int, default=1815)
    ap.add_argument("--save-cutout")
    a = ap.parse_args()

    base = Image.open(a.base).convert("RGB")
    prod = Image.open(a.product)
    has_alpha = prod.mode == "RGBA" and prod.getchannel("A").getextrema()[0] < 250
    prod = prod.convert("RGBA") if has_alpha else cutout_from_white_background(prod)
    if a.save_cutout:
        prod.save(a.save_cutout)

    result, mask, meta = compose(base, prod, height=a.height, cx=a.cx, base_y=a.base_y)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    result.save(out)
    mask.save(out.with_name(out.stem + "_product_mask.png"))
    # lớp hiệu ứng riêng (không có sản phẩm) — dùng làm nền cho Static Mask ở bước I2V
    meta["effects_only"].save(out.with_name(out.stem + "_effects_only.png"))
    report = verify(base, result, mask, meta)
    out.with_name(out.stem + "_verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
