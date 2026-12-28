"""24/7 Server Supervisor: quản lý vòng đời mọi StreamWorker, Scheduler theo khung giờ VN & Snapshot xem trước."""
from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import cv2

from ..db import Database
from ..models import LiveStreamChannel, StreamStatus
from .media_compositor import LiveFrameCompositor
from .regions import get_region_timezone
from .rtmp_runner import StreamWorker

log = logging.getLogger("stream_server.supervisor")


def _is_within_schedule(start_hm: str, end_hm: str, now_hm: str) -> bool:
    if start_hm <= end_hm:
        return start_hm <= now_hm <= end_hm
    # Qua nửa đêm (vd 21:00 -> 02:00)
    return now_hm >= start_hm or now_hm <= end_hm


class StreamSupervisor:
    def __init__(self, db: Database, data_dir: Path) -> None:
        self.db = db
        self.data_dir = data_dir
        self.tts_cache_dir = data_dir / "tts_cache"
        self.uploads_dir = data_dir / "uploads"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)

        self._workers: dict[str, StreamWorker] = {}
        self._lock = threading.RLock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws_queues: set[asyncio.Queue[dict[str, Any]]] = set()
        self._sched_task: asyncio.Task[None] | None = None
        self._preview_compositor = LiveFrameCompositor(width=540, height=960)
        self._stopped_manually: set[str] = set()

        # Khi khởi động lại server, đặt lại các stream từng đánh dấu LIVE thành STOPPED hoặc tự bật lại nếu đúng lịch
        for s in self.db.list_streams():
            if s.status == StreamStatus.LIVE:
                self.db.set_stream_runtime(s.id, StreamStatus.SCHEDULED if s.auto_schedule_enabled else StreamStatus.STOPPED)

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        if self._sched_task is None or self._sched_task.done():
            self._sched_task = loop.create_task(self._schedule_loop())

    async def shutdown(self) -> None:
        if self._sched_task:
            self._sched_task.cancel()
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for w in workers:
            w.stop()

    def subscribe_ws(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._ws_queues.add(q)
        return q

    def unsubscribe_ws(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._ws_queues.discard(q)

    def emit_event(self, _stream_id: str, payload: dict[str, Any]) -> None:
        loop = self._loop
        if not loop or loop.is_closed():
            return

        def _push() -> None:
            for q in list(self._ws_queues):
                try:
                    if q.full():
                        q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

        loop.call_soon_threadsafe(_push)

    def start_stream(self, stream_id: str, dry_run: bool | None = None) -> LiveStreamChannel:
        s = self.db.get_stream(stream_id)
        if not s:
            raise KeyError(f"Không tìm thấy luồng {stream_id}")
        self._stopped_manually.discard(stream_id)

        if dry_run is not None and dry_run != s.dry_run:
            from ..models import LiveStreamPatchInput

            s = self.db.patch_stream(stream_id, LiveStreamPatchInput(dry_run=dry_run)) or s

        # Nếu bật phát thật mà chưa cấu hình URL + Key hợp lệ -> báo lỗi rõ ràng thay vì fail âm thầm
        if not s.dry_run:
            raw = self.db.get_raw_targets(stream_id)
            ready = []
            for t in raw:
                if not t.get("enabled"):
                    continue
                u = (t.get("rtmp_url") or "").strip()
                k = (t.get("stream_key") or "").strip()
                if not u:
                    continue
                parsed = urlparse(u)
                has_inline_key = len([seg for seg in parsed.path.split("/") if seg]) >= 2 or bool(parsed.query)
                if k or has_inline_key:
                    ready.append(t)
            if not ready:
                raise ValueError("Chưa có đích RTMP nào bật kèm Stream Key hợp lệ. Hãy bật 'Chạy thử (Dry-Run)' hoặc nhập RTMP URL + Stream Key.")

        with self._lock:
            old = self._workers.get(stream_id)
            if old and old.is_running:
                return s
            w = StreamWorker(stream_id, self.db, self.tts_cache_dir, event_cb=self.emit_event)
            self._workers[stream_id] = w
            self.db.set_stream_runtime(stream_id, StreamStatus.LIVE, last_error="")
            w.start()
        self.emit_event(stream_id, {"type": "status", "stream_id": stream_id, "status": "live"})
        return self.db.get_stream(stream_id) or s

    def stop_stream(self, stream_id: str, manual: bool = True) -> LiveStreamChannel | None:
        if manual:
            self._stopped_manually.add(stream_id)
        with self._lock:
            w = self._workers.pop(stream_id, None)
        if w:
            w.stop()
        st = self.db.get_stream(stream_id)
        if st:
            new_status = StreamStatus.SCHEDULED if st.auto_schedule_enabled else StreamStatus.STOPPED
            self.db.set_stream_runtime(stream_id, new_status)
            self.emit_event(stream_id, {"type": "status", "stream_id": stream_id, "status": new_status.value})
        return self.db.get_stream(stream_id)

    def get_worker(self, stream_id: str) -> StreamWorker | None:
        with self._lock:
            w = self._workers.get(stream_id)
            return w if w and w.is_running else None

    def get_frame_jpeg(self, stream_id: str) -> tuple[int, bytes]:
        w = self.get_worker(stream_id)
        if w is not None:
            seq, jpg = w.get_latest_jpeg()
            if jpg:
                return seq, jpg
        # Khi offline: render khung xem trước trực tiếp từ cấu hình hiện tại (Scene, Banner 4 góc, Ghim SP)
        s = self.db.get_stream(stream_id)
        if not s:
            return 0, b""
        products = self.db.list_products(s.shop_id)
        pinned = next((p for p in products if p.id == s.active_pinned_product_id or p.pinned), None)
        scene = next((sc for sc in s.scenes if sc.id == s.active_scene_id), s.scenes[0] if s.scenes else None)
        bgr = self._preview_compositor.render_frame(s, scene, pinned, tick=int(time.time() * 2) % 240)
        ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return int(time.time() * 1000), buf.tobytes() if ok else b""

    async def _schedule_loop(self) -> None:
        while True:
            try:
                for s in self.db.list_streams():
                    if not s.auto_schedule_enabled:
                        continue
                    now_hm = datetime.now(get_region_timezone(s.region)).strftime("%H:%M")
                    in_window = _is_within_schedule(s.schedule_start_hm, s.schedule_end_hm, now_hm)
                    running = self.get_worker(s.id) is not None
                    if in_window and not running and s.id not in self._stopped_manually:
                        try:
                            self.start_stream(s.id)
                            log.info("Scheduler tự lên sóng luồng %s (%s %s)", s.name, s.region, now_hm)
                        except Exception as exc:
                            self.db.set_stream_runtime(s.id, StreamStatus.ERROR, last_error=str(exc))
                    elif not in_window:
                        self._stopped_manually.discard(s.id)
                        if running:
                            self.stop_stream(s.id, manual=False)
                            log.info("Scheduler tự tắt luồng %s ngoài khung giờ (%s %s)", s.name, s.region, now_hm)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning("Lỗi scheduler loop: %s", exc)
            await asyncio.sleep(5)
