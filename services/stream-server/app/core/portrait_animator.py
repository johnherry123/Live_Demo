"""Real-time 25 FPS Portrait Animator:
Tự động nhận diện khuôn mặt, mắt, chính xác rãnh môi (lip-parting seam) và trục cổ của MC:
- Thở, nghiêng/gật đầu & nhấc nhẹ vai/cánh tay giao tiếp theo nhịp nói (giữ nguyên bàn gỗ dưới & kệ nền)
- Chớp mắt tự nhiên bằng warp da mí mắt (không vẽ nét giả)
- Mở miệng rõ theo rãnh môi tự nhiên + vòm răng ngà dịu & hạ cằm đồng bộ âm lượng tiếng nói AI (Audio Lip-Sync)
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import cv2
import numpy as np


@dataclass(frozen=True)
class PortraitAnchors:
    cx: int
    le: tuple[int, int]
    re: tuple[int, int]
    mouth: tuple[int, int]
    iod: int
    neck_y: int


def detect_portrait_anchors(img_bgr: np.ndarray) -> PortraitAnchors | None:
    """Phát hiện chính xác toạ độ mắt trái/phải, rãnh môi chia 2 bờ môi và trục cổ trên khung hình 9:16."""
    h, w = img_bgr.shape[:2]
    y0, y1 = int(h * 0.12), int(h * 0.48)
    x0, x1 = int(w * 0.24), int(w * 0.76)
    roi = img_bgr[y0:y1, x0:x1]
    if roi.size == 0:
        return None

    ycrcb = cv2.cvtColor(roi, cv2.COLOR_BGR2YCrCb)
    skin = cv2.inRange(ycrcb, np.array([65, 141, 85]), np.array([255, 178, 128]))
    skin = cv2.morphologyEx(skin, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    num, labels, stats, _ = cv2.connectedComponentsWithStats(skin)
    if num <= 1:
        return None

    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    bx, by, bw, bh, area = stats[best]
    if area < (w * h * 0.015) or bw < 32 or bh < 32:
        return None

    fx0, fy0 = x0 + int(bx), y0 + int(by)
    fw = int(bw)
    fh = min(int(bh), int(fw * 1.32))
    if fy0 + fh > h or fx0 + fw > w:
        return None

    face_skin = (labels == best)[by : by + fh, bx : bx + fw]
    face_gray = cv2.cvtColor(img_bgr[fy0 : fy0 + fh, fx0 : fx0 + fw], cv2.COLOR_BGR2GRAY).astype(np.float32)
    eh0, eh1 = int(fh * 0.28), int(fh * 0.56)

    def _pick_eye(xs0: int, xs1: int) -> tuple[int, int]:
        sub_g = cv2.GaussianBlur(face_gray[eh0:eh1, xs0:xs1], (5, 5), 0)
        sub_m = cv2.erode(face_skin[eh0:eh1, xs0:xs1].astype(np.uint8), np.ones((3, 3), np.uint8))
        score = (255.0 - sub_g) * np.where(sub_m > 0, 1.0, 0.05)
        iy, ix = np.unravel_index(np.argmax(score), score.shape)
        return (fx0 + xs0 + int(ix), fy0 + eh0 + int(iy))

    le = _pick_eye(int(fw * 0.14), int(fw * 0.44))
    re_pt = _pick_eye(int(fw * 0.56), int(fw * 0.86))
    eye_y = (le[1] + re_pt[1]) // 2
    le = (le[0], eye_y)
    re_pt = (re_pt[0], eye_y)
    iod = max(24, re_pt[0] - le[0])
    cx = (le[0] + re_pt[0]) // 2

    # Tìm CHÍNH XÁC rãnh môi (cực tiểu độ sáng nằm trong vùng sắc đỏ môi) -> tránh lệch xuống môi dưới
    my0 = min(h - 24, eye_y + int(iod * 0.72))
    my1 = min(h - 6, eye_y + int(iod * 1.15))
    mx0 = max(0, cx - int(iod * 0.26))
    mx1 = min(w, cx + int(iod * 0.26))
    if my1 <= my0 or mx1 <= mx0:
        return None

    m_bgr = img_bgr[my0:my1, mx0:mx1]
    mycrcb = cv2.cvtColor(m_bgr, cv2.COLOR_BGR2YCrCb).astype(np.float32)
    mgray = cv2.cvtColor(m_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    lip_red = mycrcb[:, :, 1] - 0.65 * mycrcb[:, :, 2]
    row_red = np.mean(lip_red, axis=1)
    row_gray = np.mean(mgray[:, int(mgray.shape[1] * 0.25) : int(mgray.shape[1] * 0.75)], axis=1)
    cands = np.where(row_red >= np.percentile(row_red, 55))[0]
    seam_rel = int(cands[np.argmin(row_gray[cands])]) if len(cands) else len(row_gray) // 2

    mouth = (cx, my0 + seam_rel)
    neck_y = min(int(h * 0.55), mouth[1] + int(iod * 0.70))
    return PortraitAnchors(cx=cx, le=le, re=re_pt, mouth=mouth, iod=iod, neck_y=neck_y)


class PortraitAnimator:
    """Tạo chuyển động đầu/vai/tay, chớp mắt và mở miệng nói đồng bộ tiếng Việt ở tốc độ 25 FPS."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self._anchors_cache: dict[str, PortraitAnchors | None] = {}
        gx, gy = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
        self._gx = gx
        self._gy = gy
        self._body_masks: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    def _get_masks(self, cx: int) -> tuple[np.ndarray, np.ndarray]:
        if cx not in self._body_masks:
            desk_y = float(self.height) * 0.90  # cạnh bàn sát đáy, giữ phần tay/áo phía trên cử động tự nhiên
            top_fade = np.clip((self._gy - float(self.height) * 0.06) / (float(self.height) * 0.08), 0.0, 1.0)
            bot_fade = np.clip((desk_y - self._gy) / (float(self.height) * 0.14), 0.0, 1.0)
            lat_fade = np.exp(-((self._gx - float(cx)) / (float(self.width) * 0.39)) ** 2)
            body_w = (lat_fade * top_fade * bot_fade).astype(np.float32)

            # Mặt nạ riêng cho cánh tay & bàn tay phía dưới ngực (y từ 54%..88%) để tạo cử chỉ tay khi nói
            hand_y = np.clip((self._gy - float(self.height) * 0.54) / (float(self.height) * 0.12), 0.0, 1.0)
            hand_lat = np.exp(-((self._gx - float(cx)) / (float(self.width) * 0.34)) ** 2)
            hand_w = (hand_lat * hand_y * bot_fade).astype(np.float32)
            self._body_masks[cx] = (body_w, hand_w)
        return self._body_masks[cx]

    def _get_anchors(self, key: str, sample_bgr: np.ndarray) -> PortraitAnchors | None:
        if key not in self._anchors_cache:
            self._anchors_cache[key] = detect_portrait_anchors(sample_bgr)
        return self._anchors_cache[key]

    def animate(
        self,
        frame_bgr: np.ndarray,
        source_key: str,
        tick: int,
        speech_energy: float = 0.0,
    ) -> np.ndarray:
        anchors = self._get_anchors(source_key, frame_bgr)
        if anchors is None:
            return frame_bgr

        out = frame_bgr.copy()
        w, h = self.width, self.height
        scale = anchors.iod / 90.0

        # 1) Nhịp chớp mắt tự nhiên (mỗi ~3.2s)
        blink_phase = tick % 80
        if blink_phase < 4:
            blink_amt = (blink_phase + 1) / 4.0
        elif blink_phase < 8:
            blink_amt = max(0.0, 1.0 - (blink_phase - 3) / 4.0)
        else:
            blink_amt = 0.0

        if blink_amt > 0.04:
            rw = max(10, int(round(16 * scale)))
            rh = max(7, int(round(11 * scale)))
            for ex, ey in (anchors.le, anchors.re):
                x0, x1 = max(0, ex - rw), min(w, ex + rw)
                y0, y1 = max(0, ey - rh), min(h, ey + rh)
                if x1 <= x0 or y1 <= y0:
                    continue
                patch = out[y0:y1, x0:x1]
                ph, pw = patch.shape[:2]
                pgx, pgy = np.meshgrid(np.arange(pw, dtype=np.float32), np.arange(ph, dtype=np.float32))
                cy_p, cx_p = np.float32(ph * 0.5), np.float32(pw * 0.5)
                r2 = ((pgx - cx_p) / np.float32(rw * 0.72)) ** 2 + ((pgy - cy_p) / np.float32(rh * 0.65)) ** 2
                w_el = np.clip(1.0 - r2, 0.0, 1.0).astype(np.float32)
                upper = np.exp(-((pgy - (cy_p + np.float32(1.2 * scale))) / np.float32(rh * 0.55)) ** 2).astype(np.float32)
                pull = (w_el * upper * np.float32(blink_amt * rh * 0.90)).astype(np.float32)
                warped = cv2.remap(patch, pgx, (pgy - pull).astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                crease = (np.exp(-((pgy - (cy_p + np.float32(1.8 * scale))) / np.float32(max(1.2, 1.5 * scale))) ** 2) * w_el * np.float32(0.18 * blink_amt)).astype(np.float32)[:, :, None]
                out[y0:y1, x0:x1] = np.clip(warped.astype(np.float32) * (1.0 - crease), 0, 255).astype(np.uint8)

        # 2) Mở miệng nói theo đúng rãnh môi tự nhiên + khoang miệng/răng ngà dịu + hạ cằm
        e_clamped = max(0.0, min(1.0, speech_energy))
        syllable = 0.58 + 0.42 * math.sin(tick * 1.65)
        mouth_open = min(1.0, max(0.36, e_clamped * 1.2) * syllable) if e_clamped > 0.08 else 0.0
        if mouth_open > 0.05:
            mx_i, seam_y = anchors.mouth
            mw_px = max(24, int(round(46 * scale)))
            mu_px = max(10, int(round(16 * scale)))
            md_px = max(22, int(round(44 * scale)))
            x0, x1 = max(0, mx_i - mw_px), min(w, mx_i + mw_px)
            y0, y1 = max(0, seam_y - mu_px), min(h, seam_y + md_px)
            if x1 > x0 and y1 > y0:
                patch = out[y0:y1, x0:x1]
                ph, pw = patch.shape[:2]
                pgx, pgy = np.meshgrid(np.arange(pw, dtype=np.float32), np.arange(ph, dtype=np.float32))
                sx_c = np.float32(pw * 0.5)
                sy_c = np.float32(seam_y - y0)

                # Điều biến độ rộng khóe miệng theo âm tiết ("o" thu hẹp nhẹ, "a/e" mở rộng)
                formant_w = 1.0 + 0.12 * math.sin(tick * 0.85)
                half_w = np.float32((20.5 + mouth_open * 2.5) * formant_w * scale)
                u = np.clip((pgx - sx_c) / half_w, -1.0, 1.0)
                arch = np.float32(1.0) - u * u
                smile_curve = sy_c - np.float32(2.2 * scale) * (u * u)

                gap_h = np.float32(mouth_open * 10.5 * scale) * arch
                y_top = smile_curve - np.float32(mouth_open * 1.4 * scale) * arch
                y_bot = y_top + gap_h

                below_mask = (pgy >= y_top).astype(np.float32)
                ver_falloff = np.exp(-np.maximum(0.0, pgy - y_bot) / np.float32(16.0 * scale)).astype(np.float32)
                drop = (gap_h * ver_falloff * below_mask).astype(np.float32)
                above_mask = (pgy < y_top).astype(np.float32)
                lift = (np.float32(mouth_open * 1.8 * scale) * arch * np.exp(-np.maximum(0.0, y_top - pgy) / np.float32(5.5 * scale)) * above_mask).astype(np.float32)

                warped_m = cv2.remap(patch, pgx, (pgy - drop + lift).astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

                in_gap = ((pgy >= y_top - np.float32(0.5)) & (pgy <= y_bot + np.float32(0.5)) & (np.abs(pgx - sx_c) < half_w)).astype(np.float32)
                dist_top = np.clip((pgy - (y_top - np.float32(0.5))) / np.float32(1.5), 0.0, 1.0)
                dist_bot = np.clip(((y_bot + np.float32(0.5)) - pgy) / np.float32(1.5), 0.0, 1.0)
                alpha_2d = (in_gap * dist_top * dist_bot * arch.clip(0.0, 1.0)).astype(np.float32)
                cav_alpha = cv2.GaussianBlur(alpha_2d, (3, 3), 0)[:, :, None]

                cav = np.zeros((ph, pw, 3), dtype=np.float32)
                cav[:, :] = (26.0, 20.0, 34.0)

                rel_y = (pgy - y_top) / np.maximum(np.float32(1.0), gap_h)
                tooth_tex = np.float32(0.94) + np.float32(0.06) * np.cos((pgx - sx_c) * np.float32(1.1 / max(0.5, scale)))
                teeth_band = np.exp(-((rel_y - np.float32(0.30)) / np.float32(0.20)) ** 2) * np.exp(-(u * np.float32(1.15)) ** 2)
                teeth_shade = np.clip(teeth_band * np.clip((gap_h - np.float32(2.2 * scale)) / np.float32(3.0 * scale), 0.0, 1.0), 0.0, 1.0)[:, :, None]
                cav = cav * (1.0 - teeth_shade) + (np.array([176.0, 182.0, 190.0], dtype=np.float32) * tooth_tex[:, :, None]) * teeth_shade

                lip_shadow = (1.0 - np.float32(0.48) * np.exp(-(rel_y / np.float32(0.16)) ** 2))[:, :, None]
                cav = cav * lip_shadow

                tongue_w = (np.exp(-((rel_y - np.float32(0.82)) / np.float32(0.18)) ** 2) * np.exp(-(u * np.float32(1.35)) ** 2) * np.clip((gap_h - np.float32(5.0 * scale)) / np.float32(4.0 * scale), 0.0, 0.8))[:, :, None]
                cav = cav * (1.0 - tongue_w) + np.array([68.0, 56.0, 112.0], dtype=np.float32) * tongue_w

                out[y0:y1, x0:x1] = np.clip(warped_m.astype(np.float32) * (1.0 - cav_alpha * np.float32(0.96)) + cav * (cav_alpha * np.float32(0.96)), 0, 255).astype(np.uint8)

        # 3) Cử động toàn thân trên, nghiêng/gật đầu & nhấc tay giao tiếp theo nhịp nói
        body_w, hand_w = self._get_masks(anchors.cx)
        dx = float((9.5 * math.sin(tick * 0.09) + e_clamped * 4.5 * math.sin(tick * 0.25)) * scale)
        dy = float((5.5 * math.sin(tick * 0.14) + e_clamped * 4.8 * math.sin(tick * 0.42)) * scale)
        hand_dy = float((4.0 * math.sin(tick * 0.16) + e_clamped * 8.0 * (0.5 + 0.5 * math.sin(tick * 0.28))) * scale)

        rot_deg = 2.9 * math.sin(tick * 0.10) + e_clamped * 1.5 * math.sin(tick * 0.30)
        ang = math.radians(rot_deg)
        cos_a, sin_a = math.cos(-ang), math.sin(-ang)
        rx = self._gx - np.float32(anchors.cx)
        ry = self._gy - np.float32(anchors.neck_y)
        src_x = np.float32(anchors.cx) + rx * np.float32(cos_a) - ry * np.float32(sin_a) - np.float32(dx) * body_w
        src_y = np.float32(anchors.neck_y) + rx * np.float32(sin_a) + ry * np.float32(cos_a) - (np.float32(dy) * body_w + np.float32(hand_dy) * hand_w)
        map_x = (self._gx * (1.0 - body_w) + src_x * body_w).astype(np.float32)
        map_y = (self._gy * (1.0 - body_w) + src_y * body_w).astype(np.float32)
        return cv2.remap(out, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
