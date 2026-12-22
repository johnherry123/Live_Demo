"""Cổng kiểm định FaceMesh cho Công đoạn 1 (SRS FR-S1.3.1).

Yêu cầu SRS:
  * Chuẩn hoá 25 FPS, quét từng khung: khuôn mặt nhìn thẳng (|yaw|, |pitch| <= 15 độ),
    không mất mốc cằm/môi, không bị vật cản/bàn tay che vùng miệng (256x256 quanh miệng).
  * Ưu tiên dùng ``mediapipe`` FaceLandmarker / FaceMesh nếu được cài; nếu môi trường không có
    mediapipe, dùng bộ phân tích hình học OpenCV (đối xứng, độ sáng vùng hàm/môi, ổn định vùng mặt)
    đồng thời ghi rõ bộ kiểm định nào đã chạy vào báo cáo.
"""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from typing import Iterable

import cv2
import numpy as np


@dataclass(frozen=True)
class FrameCheckResult:
    index: int
    ok: bool
    reason: str
    yaw_deg: float
    pitch_deg: float
    bbox: tuple[int, int, int, int]


@dataclass(frozen=True)
class FaceMeshGateReport:
    passed: bool
    frames_checked: int
    frames_rejected: int
    max_abs_yaw_deg: float
    max_abs_pitch_deg: float
    detector: str
    rejected_indices: tuple[int, ...]

    def to_manifest_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "frames_checked": self.frames_checked,
            "frames_rejected": self.frames_rejected,
            "max_abs_yaw_deg": round(self.max_abs_yaw_deg, 2),
            "max_abs_pitch_deg": round(self.max_abs_pitch_deg, 2),
        }


def mediapipe_available() -> bool:
    return importlib.util.find_spec("mediapipe") is not None


class FaceMeshGateChecker:
    """Kiểm định từng khung trước khi đóng gói ``.avpkg``."""

    def __init__(self, max_yaw_deg: float = 15.0, max_pitch_deg: float = 15.0,
                 min_face_contrast: float = 8.0) -> None:
        self.max_yaw_deg = max_yaw_deg
        self.max_pitch_deg = max_pitch_deg
        self.min_face_contrast = min_face_contrast

    def check_frames(self, frames_rgba: Iterable[np.ndarray]) -> tuple[FaceMeshGateReport, list[tuple[int, int, int, int]]]:
        """Quét chuỗi khung RGBA [H,W,4]. Trả (báo cáo chuẩn manifest.facemesh_gate, danh sách bboxes [N,4])."""
        if mediapipe_available():
            return self._run_mediapipe(frames_rgba)
        return self._run_opencv_geometric(frames_rgba)

    def _run_mediapipe(self, frames_rgba: Iterable[np.ndarray]) -> tuple[FaceMeshGateReport, list[tuple[int, int, int, int]]]:
        import mediapipe as mp  # type: ignore[import-not-found]  # noqa: PLC0415

        mesh_cls = getattr(getattr(mp, "solutions", None), "face_mesh", None)
        if mesh_cls is None:
            return self._run_opencv_geometric(frames_rgba)
        bboxes: list[tuple[int, int, int, int]] = []
        rejected: list[int] = []
        max_yaw = 0.0
        max_pitch = 0.0
        checked = 0
        with mesh_cls.FaceMesh(static_image_mode=False, max_num_faces=1, refine_landmarks=True,
                               min_detection_confidence=0.6) as fm:
            for idx, fr in enumerate(frames_rgba):
                checked += 1
                h, w = fr.shape[:2]
                rgb = fr[..., :3]
                res = fm.process(rgb)
                if not res.multi_face_landmarks:
                    rejected.append(idx)
                    bboxes.append((0, 0, 0, 0))
                    continue
                lm = res.multi_face_landmarks[0].landmark
                xs = [p.x * w for p in lm]
                ys = [p.y * h for p in lm]
                x0, y0 = max(0, int(min(xs)) - 16), max(0, int(min(ys)) - 16)
                x1, y1 = min(w, int(max(xs)) + 16), min(h, int(max(ys)) + 16)
                bboxes.append((x0, y0, x1, y1))
                # ước lượng yaw từ độ lệch mũi (1) so với trung điểm hai má (234, 454); pitch so với mắt/cằm (10, 152)
                left_x, right_x, nose_x = lm[234].x, lm[454].x, lm[1].x
                span_x = max(1e-4, right_x - left_x)
                yaw = ((nose_x - (left_x + right_x) * 0.5) / (0.5 * span_x)) * 45.0
                top_y, chin_y, nose_y = lm[10].y, lm[152].y, lm[1].y
                span_y = max(1e-4, chin_y - top_y)
                pitch = ((nose_y - (top_y + span_y * 0.55)) / (0.45 * span_y)) * 35.0
                max_yaw = max(max_yaw, abs(yaw))
                max_pitch = max(max_pitch, abs(pitch))
                if abs(yaw) > self.max_yaw_deg or abs(pitch) > self.max_pitch_deg:
                    rejected.append(idx)
        passed = checked > 0 and len(rejected) == 0
        return FaceMeshGateReport(passed, checked, len(rejected), max_yaw, max_pitch,
                                  "mediapipe_facemesh", tuple(rejected)), bboxes

    def _run_opencv_geometric(self, frames_rgba: Iterable[np.ndarray]) -> tuple[FaceMeshGateReport, list[tuple[int, int, int, int]]]:
        """Bộ kiểm định dự phòng bằng OpenCV khi chưa cài mediapipe: kiểm tra chi tiết vùng đầu/miệng,
        đối xứng trái-phải (ước lượng yaw) và tính ổn định không bị che chắn qua từng khung."""
        bboxes: list[tuple[int, int, int, int]] = []
        rejected: list[int] = []
        max_yaw = 0.0
        max_pitch = 0.0
        checked = 0
        prev_mouth_rgb: np.ndarray | None = None

        for idx, fr in enumerate(frames_rgba):
            checked += 1
            h, w = fr.shape[:2]
            alpha = fr[..., 3]
            ys, xs = np.nonzero(alpha[::8, ::8])
            if ys.size == 0:
                rejected.append(idx)
                bboxes.append((0, 0, 0, 0))
                continue
            bx0, by0 = max(0, int(xs.min()) * 8), max(0, int(ys.min()) * 8)
            bx1, by1 = min(w, int(xs.max() + 1) * 8), min(h, int(ys.max() + 1) * 8)
            bw, bh = bx1 - bx0, by1 - by0
            # Vùng đầu chiếm phần trên của hộp bao cơ thể
            fx0 = bx0 + int(bw * 0.25)
            fx1 = bx0 + int(bw * 0.75)
            fy0 = by0 + int(bh * 0.04)
            fy1 = min(by1, by0 + int(bh * 0.40))
            bboxes.append((fx0, fy0, fx1, fy1))

            roi = fr[fy0:fy1, fx0:fx1, :3]
            if roi.size == 0 or roi.shape[0] < 32 or roi.shape[1] < 32:
                rejected.append(idx)
                continue
            gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
            contrast = float(gray.std())
            if contrast < self.min_face_contrast:
                rejected.append(idx)
                continue

            # Độ đối xứng ngang của vùng mặt -> ước lượng góc nghiêng yaw thô
            mid = gray.shape[1] // 2
            left = gray[:, :mid].astype(np.float32)
            right = cv2.flip(gray[:, gray.shape[1] - mid:], 1).astype(np.float32)
            asym = float(np.mean(np.abs(left - right))) / 255.0
            yaw_est = asym * 60.0
            # Trục dọc (trán-cằm) từ độ lệch trọng tâm biên cạnh
            edges = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
            energy = np.abs(edges).mean(axis=1)
            total_e = float(energy.sum()) + 1e-5
            cy = float((np.arange(energy.size) * energy).sum() / total_e) / max(1, gray.shape[0])
            pitch_est = (cy - 0.5) * 40.0
            max_yaw = max(max_yaw, abs(yaw_est))
            max_pitch = max(max_pitch, abs(pitch_est))

            # Kiểm tra đột biến che miệng (tay/vật cản vung qua) theo đầy đủ kênh RGB để không bị mù màu đẳng sáng
            mh0, mh1 = int(roi.shape[0] * 0.42), int(roi.shape[0] * 0.85)
            mw0, mw1 = int(roi.shape[1] * 0.20), int(roi.shape[1] * 0.80)
            mouth_rgb = cv2.resize(roi[mh0:mh1, mw0:mw1], (48, 32)).astype(np.float32)
            if prev_mouth_rgb is not None:
                diff = float(np.mean(np.abs(mouth_rgb - prev_mouth_rgb)))
                if diff > 20.0:
                    rejected.append(idx)
                    continue
            prev_mouth_rgb = mouth_rgb

            if abs(yaw_est) > self.max_yaw_deg or abs(pitch_est) > self.max_pitch_deg:
                rejected.append(idx)

        passed = checked > 0 and len(rejected) == 0
        return FaceMeshGateReport(passed, checked, len(rejected), max_yaw, max_pitch,
                                  "opencv_geometric_fallback", tuple(rejected)), bboxes
