"""B-Roll: giải mã video/ảnh ở thread nền, prefetch queue nhỏ, lặp vô hạn, ra khung BGR đúng kích thước panel."""
from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path

import cv2
import numpy as np

from .. import FPS
from .text_render import cover_resize, load_image_bgr

log = logging.getLogger("broadcast_engine.broll")

_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


class BRollPlayer:
    """``next_frame()`` gọi mỗi tick; trả khung cuối nếu decoder chưa kịp (không bao giờ chặn)."""

    def __init__(self, path: str | Path, width: int, height: int, prefetch: int = 6) -> None:
        self.path = Path(path)
        self.width = width
        self.height = height
        self._q: queue.Queue[np.ndarray] = queue.Queue(maxsize=prefetch)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: np.ndarray | None = None
        self._static: np.ndarray | None = None
        self._cap: cv2.VideoCapture | None = None
        self._src_fps = float(FPS)
        self.frames_decoded = 0
        self.underruns = 0
        if not self.path.is_file():
            raise FileNotFoundError(f"không thấy B-Roll: {self.path}")
        if self.path.suffix.lower() in _IMAGE_EXT:
            self._static = cover_resize(load_image_bgr(self.path), width, height)
            self._last = self._static
        else:
            cap = cv2.VideoCapture(str(self.path))
            if not cap.isOpened():
                raise ValueError(f"không mở được video B-Roll: {self.path}")
            fps = cap.get(cv2.CAP_PROP_FPS)
            self._src_fps = fps if fps and fps > 1 else float(FPS)
            self._cap = cap

    @property
    def is_video(self) -> bool:
        return self._cap is not None

    def start(self) -> None:
        if self._cap is None or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="avlive-broll", daemon=True)
        self._thread.start()

    def _put(self, frame: np.ndarray) -> bool:
        while not self._stop.is_set():
            try:
                self._q.put(frame, timeout=0.05)
                return True
            except queue.Full:
                continue
        return False

    def _run(self) -> None:
        cap = self._cap
        assert cap is not None
        step = self._src_fps / FPS          # nguồn 30 fps -> step 1.2 (bỏ khung); 24 fps -> 0.96 (nhân đôi hiếm)
        next_t = 0.0
        i = 0
        try:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)   # lặp
                    i, next_t = 0, 0.0
                    ok, frame = cap.read()
                    if not ok:
                        log.error("B-Roll không đọc được khung nào: %s", self.path)
                        return
                if i >= next_t:
                    out = cover_resize(frame, self.width, self.height)
                    while i >= next_t:
                        if not self._put(out):
                            return
                        self.frames_decoded += 1
                        next_t += step
                i += 1
        finally:
            cap.release()

    def next_frame(self) -> np.ndarray | None:
        if self._static is not None:
            return self._static
        try:
            self._last = self._q.get_nowait()
        except queue.Empty:
            self.underruns += 1
        return self._last

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None:
            t.join(timeout)
            if t.is_alive():
                log.error("thread B-Roll không dừng sau %.1fs", timeout)
            self._thread = None
        elif self._cap is not None:
            self._cap.release()
