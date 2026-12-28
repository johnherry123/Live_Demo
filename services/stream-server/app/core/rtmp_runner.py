"""Server Worker chạy 25 FPS độc lập trình duyệt + Multi-destination RTMP Pusher (PyAV FLV) + Audio/BGM Mixer."""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
import logging
import queue
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlparse

import av
import cv2
import numpy as np

from ..db import Database
from ..models import LiveStreamChannel, StreamRuntimeMetrics, StreamStatus
from .media_compositor import (
    AudioLoopReader,
    LiveFrameCompositor,
    ensure_audio_wav_cache,
    synthesize_tts_with_file_async,
)

log = logging.getLogger("stream_server.runner")

SAMPLES_PER_TICK_44K = 1764  # 44100 / 25 fps = 1764 stereo frames per 40ms tick


def build_rtmp_push_url(rtmp_url: str, stream_key: str) -> str:
    """Nối an toàn RTMP Server URL + Stream Key (tránh nhân đôi key hoặc làm hỏng ?token=)."""
    raw_url = (rtmp_url or "").strip()
    key = (stream_key or "").strip().lstrip("/")
    if not raw_url:
        return ""
    if not key:
        return raw_url
    if "?" in raw_url:
        base, qs = raw_url.split("?", 1)
        base_clean = base.rstrip("/")
        if base_clean.endswith(f"/{key}") or key in qs:
            return raw_url
        return f"{base_clean}/{key}?{qs}"
    base_clean = raw_url.rstrip("/")
    if base_clean.endswith(f"/{key}"):
        return base_clean
    return f"{base_clean}/{key}"


def test_rtmp_reachability(rtmp_url: str, stream_key: str = "") -> dict[str, object]:
    """Kiểm tra nhanh cú pháp RTMP URL, phân giải DNS và kết nối TCP (không làm gián đoạn key đang live)."""
    full = build_rtmp_push_url(rtmp_url, stream_key)
    if not full:
        return {"ok": False, "summary": "Chưa nhập RTMP URL."}
    parsed = urlparse(full)
    if parsed.scheme.lower() not in ("rtmp", "rtmps", "srt"):
        return {"ok": False, "summary": f"Giao thức '{parsed.scheme}' không hợp lệ (cần rtmp:// hoặc rtmps://)."}
    host = parsed.hostname
    if not host:
        return {"ok": False, "summary": "RTMP URL thiếu tên miền / IP máy chủ."}
    port = parsed.port or (443 if parsed.scheme.lower() == "rtmps" else 1935)

    t0 = time.perf_counter()
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        resolved_ip = infos[0][4][0] if infos else host
        with socket.create_connection((host, port), timeout=5.0):
            ms = int((time.perf_counter() - t0) * 1000)
        key_note = "đã gắn Stream Key" if stream_key.strip() or len(parsed.path.strip("/").split("/")) > 1 else "chưa có Stream Key"
        return {
            "ok": True,
            "resolved_ip": resolved_ip,
            "port": port,
            "latency_ms": ms,
            "summary": f"Kết nối cổng RTMP {host}:{port} ({resolved_ip}) OK • {ms}ms ({key_note})",
        }
    except OSError as exc:
        return {
            "ok": False,
            "port": port,
            "summary": f"Không tới được {host}:{port} ({exc})",
        }


@dataclass
class ActiveOverride:
    kind: str  # "tvc" | "video_reply"
    media_path: str
    label: str
    duration_ticks: int
    elapsed_ticks: int = 0
    needs_reset: bool = True


class MultiTargetRtmpPusher:
    """Đẩy đồng thời luồng H.264 + AAC tới 1 hoặc nhiều RTMP URLs với PTS chuẩn hoá theo từng phiên kết nối."""

    def __init__(
        self,
        urls: list[str],
        width: int,
        height: int,
        fps: int = 25,
        bitrate_kbps: int = 2500,
        async_mode: bool = False,
    ) -> None:
        self.urls = [u for u in urls if u.strip()]
        self.width = width
        self.height = height
        self.fps = fps
        self.bitrate_kbps = bitrate_kbps
        self.async_mode = async_mode

        self._containers: list[Any] = []
        self._v_streams: list[Any] = []
        self._a_streams: list[Any] = []
        self._open = False
        self._v_pts = 0
        self._a_pts = 0
        self._last_reconnect_attempt = 0.0
        self._reconnect_errors = 0
        self._last_ok = True
        self._last_err = ""
        self._state_lock = threading.Lock()

        self._q: queue.Queue[tuple[np.ndarray, np.ndarray] | None] | None = None
        self._bg_thread: threading.Thread | None = None
        self._bg_stop = threading.Event()
        if self.async_mode and self.urls:
            self._q = queue.Queue(maxsize=35)
            self._bg_thread = threading.Thread(target=self._bg_loop, name="rtmp-pusher", daemon=True)
            self._bg_thread.start()

    def _open_all(self) -> None:
        self._close_containers()
        bps = self.bitrate_kbps * 1000
        self._v_pts = 0
        self._a_pts = 0
        for url in self.urls:
            is_rtmp = url.lower().startswith(("rtmp://", "rtmps://"))
            fmt = "flv" if is_rtmp or url.lower().endswith(".flv") else None
            c = av.open(url, mode="w", format=fmt, timeout=8.0) if fmt else av.open(url, mode="w")
            v = c.add_stream("libx264", rate=self.fps)
            v.width = self.width
            v.height = self.height
            v.pix_fmt = "yuv420p"
            v.time_base = Fraction(1, self.fps)
            v.options = {
                "preset": "veryfast",
                "tune": "zerolatency",
                "b": str(bps),
                "maxrate": str(bps),
                "bufsize": str(bps * 2),
                "g": str(self.fps * 2),
                "keyint_min": str(self.fps * 2),
                "sc_threshold": "0",
                "bf": "0",
            }
            a = c.add_stream("aac", rate=44100)
            a.layout = "stereo"
            a.bit_rate = 128_000
            a.time_base = Fraction(1, 44100)
            self._containers.append(c)
            self._v_streams.append(v)
            self._a_streams.append(a)
        self._open = len(self._containers) > 0

    def _push_sync(self, frame_bgr: np.ndarray, pcm_stereo: np.ndarray) -> tuple[bool, str]:
        if not self.urls:
            return True, ""
        now = time.monotonic()
        if not self._open:
            if now - self._last_reconnect_attempt < 3.0:
                return False, "Đang chờ kết nối lại RTMP..."
            self._last_reconnect_attempt = now
            try:
                self._open_all()
                self._reconnect_errors = 0
            except Exception as exc:
                self._reconnect_errors += 1
                self._close_containers()
                return False, f"Lỗi mở RTMP ({exc})"

        try:
            vf = av.VideoFrame.from_ndarray(frame_bgr, format="bgr24")
            vf.pts = self._v_pts
            vf.time_base = Fraction(1, self.fps)
            self._v_pts += 1

            packed = np.ascontiguousarray(pcm_stereo.reshape(1, -1))
            af = av.AudioFrame.from_ndarray(packed, format="s16", layout="stereo")
            af.sample_rate = 44100
            af.pts = self._a_pts
            af.time_base = Fraction(1, 44100)
            self._a_pts += pcm_stereo.shape[0]

            for c, vs, ast in zip(self._containers, self._v_streams, self._a_streams):
                for pkt in vs.encode(vf):
                    c.mux(pkt)
                for pkt in ast.encode(af):
                    c.mux(pkt)
            return True, ""
        except Exception as exc:
            log.warning("RTMP broken pipe / mux failure -> auto-reconnect: %s", exc)
            self._close_containers()
            return False, f"Đứt luồng RTMP, đang tự kết nối lại ({exc})"

    def _bg_loop(self) -> None:
        assert self._q is not None
        while not self._bg_stop.is_set():
            try:
                item = self._q.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                break
            frame_bgr, pcm_stereo = item
            ok, err = self._push_sync(frame_bgr, pcm_stereo)
            with self._state_lock:
                self._last_ok = ok
                self._last_err = err

    def push_tick(self, frame_bgr: np.ndarray, pcm_stereo: np.ndarray, tick_idx: int = 0) -> tuple[bool, str]:
        del tick_idx  # dùng _v_pts / _a_pts độc lập theo phiên kết nối để tránh lệch PTS khi reconnect
        if not self.urls:
            return True, ""
        if self.async_mode and self._q is not None:
            if self._q.full():
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    pass
            try:
                self._q.put_nowait((frame_bgr.copy(), pcm_stereo.copy()))
            except queue.Full:
                pass
            with self._state_lock:
                return self._last_ok, self._last_err
        return self._push_sync(frame_bgr, pcm_stereo)

    def _close_containers(self) -> None:
        self._open = False
        for c, vs, ast in zip(self._containers, self._v_streams, self._a_streams):
            try:
                for pkt in vs.encode(None):
                    c.mux(pkt)
            except Exception:
                pass
            try:
                for pkt in ast.encode(None):
                    c.mux(pkt)
            except Exception:
                pass
            try:
                c.close()
            except Exception:
                pass
        self._containers.clear()
        self._v_streams.clear()
        self._a_streams.clear()

    def close(self) -> None:
        if self._bg_thread is not None and self._q is not None:
            self._bg_stop.set()
            try:
                while self._q.full():
                    self._q.get_nowait()
                self._q.put_nowait(None)
            except Exception:
                pass
            self._bg_thread.join(timeout=3.0)
            self._bg_thread = None
        self._close_containers()


class StreamWorker:
    """Thread thực thi 25 FPS độc lập cho một Luồng Live."""

    def __init__(
        self,
        stream_id: str,
        db: Database,
        tts_cache_dir: Path,
        event_cb: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.stream_id = stream_id
        self.db = db
        self.tts_cache_dir = tts_cache_dir
        self._event_cb = event_cb
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._latest_jpeg: bytes = b""
        self._jpeg_seq: int = 0
        self._override: ActiveOverride | None = None

        self._audio_queue: deque[tuple[np.ndarray, str | None, str, str]] = deque()
        self._pending_cutaway: tuple[str, int, str] | None = None
        self._speech_pcm: np.ndarray | None = None
        self._speech_pos: int = 0
        self._speech_label: str = ""
        self._caption_ticks: int = 0
        self._speech_energy: float = 0.0
        self._tts_fetching: bool = False
        self._last_narrate_end_t: float = 0.0
        self._script_cursor: int = 0
        self._started_at = time.monotonic()

        # Native media audio + BGM streaming readers
        self._media_audio_path: str = ""
        self._media_audio_loading: str = ""
        self._media_reader: AudioLoopReader | None = None
        self._bgm_audio_path: str = ""
        self._bgm_audio_loading: str = ""
        self._bgm_reader: AudioLoopReader | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop.clear()
        self._started_at = time.monotonic()
        self._thread = threading.Thread(target=self._run_loop, name=f"worker-{self.stream_id}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None

    def get_latest_jpeg(self) -> tuple[int, bytes]:
        with self._lock:
            return self._jpeg_seq, self._latest_jpeg

    def trigger_override(self, kind: str, media_path: str, label: str, duration_sec: int = 8) -> None:
        with self._lock:
            self._override = ActiveOverride(
                kind=kind,
                media_path=media_path,
                label=label,
                duration_ticks=max(25, duration_sec * 25),
                elapsed_ticks=0,
                needs_reset=True,
            )

    def enqueue_speech(
        self,
        text: str,
        label: str,
        voice_id: str,
        speed_pct: int,
        priority: bool = True,
        region: str = "VN",
        cutaway_path: str = "",
    ) -> None:
        with self._lock:
            self._speech_label = label
            self._caption_ticks = 140  # giữ nhãn 5.6 giây
            self._tts_fetching = True
            if priority:
                self._audio_queue.clear()

        def _bg() -> None:
            try:
                pcm, mp3_path = asyncio.run(
                    synthesize_tts_with_file_async(text, voice_id, speed_pct, self.tts_cache_dir, region=region)
                )
                if pcm is not None and len(pcm) > 0:
                    with self._lock:
                        self._audio_queue.append((pcm, mp3_path, text, cutaway_path))
            finally:
                with self._lock:
                    self._tts_fetching = False

        threading.Thread(target=_bg, daemon=True).start()

    def _ensure_track_reader(self, media_path: str, is_bgm: bool) -> AudioLoopReader | None:
        cur_path = self._bgm_audio_path if is_bgm else self._media_audio_path
        cur_loading = self._bgm_audio_loading if is_bgm else self._media_audio_loading
        cur_reader = self._bgm_reader if is_bgm else self._media_reader

        if not media_path:
            if cur_reader is not None:
                cur_reader.close()
            if is_bgm:
                self._bgm_reader = None
                self._bgm_audio_path = ""
            else:
                self._media_reader = None
                self._media_audio_path = ""
            return None

        if media_path == cur_path:
            return cur_reader
        if media_path == cur_loading:
            return None

        if is_bgm:
            self._bgm_audio_loading = media_path
        else:
            self._media_audio_loading = media_path

        def _prepare() -> None:
            wav = ensure_audio_wav_cache(media_path, self.tts_cache_dir)
            reader = AudioLoopReader(wav) if wav else None
            with self._lock:
                if is_bgm:
                    if self._bgm_audio_loading != media_path:
                        if reader:
                            reader.close()
                        return
                    if self._bgm_reader:
                        self._bgm_reader.close()
                    self._bgm_reader = reader
                    self._bgm_audio_path = media_path
                    self._bgm_audio_loading = ""
                else:
                    if self._media_audio_loading != media_path:
                        if reader:
                            reader.close()
                        return
                    if self._media_reader:
                        self._media_reader.close()
                    self._media_reader = reader
                    self._media_audio_path = media_path
                    self._media_audio_loading = ""

        threading.Thread(target=_prepare, daemon=True).start()
        return None

    def _next_tts_tick(self) -> tuple[np.ndarray | None, float]:
        to_emit: tuple[str, str] | None = None
        with self._lock:
            if self._speech_pcm is None and self._audio_queue:
                pcm, mp3_path, spoken_text, cutaway_path = self._audio_queue.popleft()
                self._speech_pcm = pcm
                self._speech_pos = 0
                if cutaway_path:
                    # Cắt sang B-roll/ảnh cận sản phẩm đúng lúc AI bắt đầu đọc, kéo dài hết câu + 0.5s đệm
                    self._pending_cutaway = (cutaway_path, int(len(pcm) // SAMPLES_PER_TICK_44K) + 13, self._speech_label)
                if mp3_path:
                    to_emit = (mp3_path, spoken_text)
            if self._speech_pcm is None:
                self._speech_energy = max(0.0, self._speech_energy * 0.7)
                chunk = None
                energy = self._speech_energy
            else:
                end = self._speech_pos + SAMPLES_PER_TICK_44K
                chunk = self._speech_pcm[self._speech_pos : end]
                self._speech_pos = end
                if self._speech_pos >= len(self._speech_pcm):
                    self._speech_pcm = None
                    self._speech_pos = 0
                    self._last_narrate_end_t = time.monotonic()
                if len(chunk) < SAMPLES_PER_TICK_44K:
                    pad = np.zeros((SAMPLES_PER_TICK_44K - len(chunk), 2), dtype=np.int16)
                    chunk = np.concatenate([chunk, pad], axis=0)
                rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) / 1600.0
                self._speech_energy = 0.40 * self._speech_energy + 0.60 * min(1.0, rms)
                energy = self._speech_energy

        if to_emit and self._event_cb:
            mp3_p, txt = to_emit
            self._event_cb(
                self.stream_id,
                {
                    "type": "audio_play",
                    "stream_id": self.stream_id,
                    "audio_url": f"/api/media/file?path={quote(mp3_p)}",
                    "caption": txt,
                },
            )
        return chunk, energy

    def _mix_audio_tick(
        self, active_media_path: str, stream: LiveStreamChannel, is_override: bool, mute_media: bool = False
    ) -> tuple[np.ndarray, float]:
        tts_chunk, energy = self._next_tts_tick()
        mode = stream.ai_host.mode or "video_hybrid"

        acc = np.zeros((SAMPLES_PER_TICK_44K, 2), dtype=np.int32)
        if tts_chunk is not None:
            acc += tts_chunk.astype(np.int32)

        with self._lock:
            if mute_media:
                pass  # Cutaway cận sản phẩm: tắt tiếng clip MC (video + tiếng MC tạm dừng, tiếp tục sau khi đọc xong)
            elif mode in ("video_only", "video_hybrid") or is_override:
                reader = self._ensure_track_reader(active_media_path, is_bgm=False)
                if reader is not None:
                    v_chunk = reader.next_chunk(SAMPLES_PER_TICK_44K)
                    if v_chunk is not None:
                        gain = 0.25 if (tts_chunk is not None and mode != "video_only") else 1.0
                        acc += (v_chunk.astype(np.float32) * gain).astype(np.int32)
            else:
                self._ensure_track_reader("", is_bgm=False)

            bgm_reader = self._ensure_track_reader(stream.ai_host.bgm_path, is_bgm=True)
            if bgm_reader is not None:
                b_chunk = bgm_reader.next_chunk(SAMPLES_PER_TICK_44K)
                if b_chunk is not None:
                    bgm_gain = min(1.0, max(0.0, 10.0 ** (stream.ai_host.bgm_volume_db / 20.0)))
                    if tts_chunk is not None:
                        bgm_gain *= 0.45
                    acc += (b_chunk.astype(np.float32) * bgm_gain).astype(np.int32)

        mixed = np.clip(acc, -32768, 32767).astype(np.int16)
        return mixed, energy

    def _run_loop(self) -> None:
        st0 = self.db.get_stream(self.stream_id)
        if not st0:
            return
        try:
            w_str, h_str = st0.resolution.lower().split("x")
            pw, ph = (1080, 1920) if int(w_str) >= 950 else (720, 1280)
        except Exception:
            pw, ph = (720, 1280)

        comp = LiveFrameCompositor(width=pw, height=ph)

        push_urls: list[str] = []
        if not st0.dry_run:
            for rt in self.db.get_raw_targets(self.stream_id):
                if rt.get("enabled") and rt.get("rtmp_url", "").strip():
                    push_urls.append(build_rtmp_push_url(rt["rtmp_url"], rt.get("stream_key", "")))

        pusher = MultiTargetRtmpPusher(push_urls, width=pw, height=ph, fps=25, async_mode=True)
        tick = 0
        next_t = time.monotonic()
        fps_win_start = next_t
        fps_win_count = 0
        measured_fps = 25.0
        dropped = 0
        last_rotate_t = next_t
        last_tvc_t = next_t
        last_persist_t = next_t

        try:
            while not self._stop.is_set():
                stream = self.db.get_stream(self.stream_id)
                if not stream:
                    break

                products = self.db.list_products(stream.shop_id)
                pinned = next((p for p in products if p.id == stream.active_pinned_product_id or p.pinned), None)

                now_mono = time.monotonic()
                if stream.scenes and stream.auto_rotate_sec > 0 and (now_mono - last_rotate_t) >= stream.auto_rotate_sec:
                    last_rotate_t = now_mono
                    cur_idx = next((i for i, s in enumerate(stream.scenes) if s.id == stream.active_scene_id), 0)
                    nxt = stream.scenes[(cur_idx + 1) % len(stream.scenes)]
                    stream.active_scene_id = nxt.id
                    if nxt.auto_pin_product_id:
                        self.db.pin_product_for_stream(stream.id, nxt.auto_pin_product_id)
                        pinned = next((p for p in products if p.id == nxt.auto_pin_product_id), pinned)
                    self.db.set_stream_runtime(stream.id, StreamStatus.LIVE, active_scene_id=nxt.id)

                # Tự động phát TVC định kỳ theo interval_minutes
                if (
                    stream.tvc.enabled
                    and stream.tvc.media_path
                    and (now_mono - last_tvc_t) >= max(60, stream.tvc.interval_minutes * 60)
                ):
                    with self._lock:
                        has_ov = self._override is not None
                    if not has_ov:
                        last_tvc_t = now_mono
                        self.trigger_override(
                            "tvc",
                            stream.tvc.media_path,
                            f"TVC • {stream.tvc.title}",
                            duration_sec=max(5, stream.tvc.duration_sec),
                        )

                scene = next((s for s in stream.scenes if s.id == stream.active_scene_id), None)
                if scene is None and stream.scenes:
                    scene = stream.scenes[0]

                ov_path = ""
                ov_badge = ""
                ov_prog = 0.0
                active_tvc = False
                reset_override_media = False
                ov_kind = ""
                with self._lock:
                    if self._pending_cutaway is not None:
                        cut_path, cut_ticks, cut_label = self._pending_cutaway
                        self._pending_cutaway = None
                        if self._override is None or self._override.kind == "cutaway":
                            self._override = ActiveOverride(
                                kind="cutaway", media_path=cut_path, label=cut_label, duration_ticks=cut_ticks
                            )
                    if self._override is not None:
                        ov = self._override
                        if ov.needs_reset:
                            ov.needs_reset = False
                            reset_override_media = True
                        ov.elapsed_ticks += 1
                        ov_path = ov.media_path
                        ov_badge = ov.label
                        ov_prog = ov.elapsed_ticks / max(1, ov.duration_ticks)
                        active_tvc = ov.kind == "tvc"
                        ov_kind = ov.kind
                        if ov.elapsed_ticks >= ov.duration_ticks:
                            self._override = None
                    elif self._caption_ticks > 0:
                        ov_badge = self._speech_label
                        self._caption_ticks -= 1

                active_media = ov_path or (scene.media_path if scene else "")
                if reset_override_media and ov_path:
                    comp.sources.reset_video(ov_path)
                    with self._lock:
                        if self._media_reader and self._media_audio_path == ov_path:
                            self._media_reader.reset()

                pcm, energy = self._mix_audio_tick(
                    active_media, stream, is_override=bool(ov_path), mute_media=(ov_kind == "cutaway")
                )

                # Tự đọc xoay vòng 5 kịch bản của sản phẩm đang ghim khi rảnh (bỏ qua nếu mode == 'video_only')
                with self._lock:
                    idle_audio = (
                        stream.ai_host.mode != "video_only"
                        and self._speech_pcm is None
                        and not self._audio_queue
                        and not self._tts_fetching
                        and self._override is None
                        and (now_mono - self._last_narrate_end_t) >= 1.5
                    )
                if idle_audio and pinned and pinned.scripts:
                    script_line = pinned.scripts[self._script_cursor % len(pinned.scripts)]
                    self._script_cursor += 1
                    self.enqueue_speech(
                        script_line,
                        f"AI • #{pinned.pin_index:02d}",
                        stream.ai_host.voice_id,
                        stream.ai_host.voice_speed_pct,
                        priority=False,
                        region=stream.region,
                    )

                frame_bgr = comp.render_frame(
                    stream=stream,
                    scene=scene,
                    pinned_product=pinned,
                    tick=tick,
                    override_media_path=ov_path,
                    override_badge=ov_badge,
                    override_progress=ov_prog,
                    speech_energy=energy,
                    cutaway=(ov_kind == "cutaway"),
                )

                ok_push, push_err = pusher.push_tick(frame_bgr, pcm, tick)

                preview_bgr = cv2.resize(frame_bgr, (540, 960), interpolation=cv2.INTER_AREA) if pw > 540 else frame_bgr
                ok_jpg, jpg_buf = cv2.imencode(".jpg", preview_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                if ok_jpg:
                    with self._lock:
                        self._latest_jpeg = jpg_buf.tobytes()
                        self._jpeg_seq += 1

                tick += 1
                fps_win_count += 1
                now_after = time.monotonic()
                if now_after - fps_win_start >= 1.0:
                    measured_fps = min(25.0, fps_win_count / max(0.001, now_after - fps_win_start))
                    fps_win_start = now_after
                    fps_win_count = 0

                if now_after - last_persist_t >= 1.5:
                    last_persist_t = now_after
                    metrics = StreamRuntimeMetrics(
                        viewers=stream.metrics.viewers,
                        comments=stream.metrics.comments,
                        orders=stream.metrics.orders,
                        revenue_vnd=stream.metrics.revenue_vnd,
                        uptime_sec=int(now_after - self._started_at),
                        dropped_frames=dropped,
                        bitrate_kbps=0 if stream.dry_run else pusher.bitrate_kbps,
                        current_fps=round(measured_fps, 1),
                        active_scene_name=scene.name if scene else "",
                        active_reply_label=ov_badge,
                        active_tvc=active_tvc,
                    )
                    self.db.set_stream_runtime(stream.id, StreamStatus.LIVE, metrics=metrics, last_error=push_err if not ok_push else "")
                    if self._event_cb:
                        self._event_cb(self.stream_id, {"type": "metrics", "stream_id": self.stream_id, "metrics": metrics.model_dump()})

                next_t += 0.04
                sleep_s = next_t - time.monotonic()
                if sleep_s > 0:
                    time.sleep(sleep_s)
                elif sleep_s < -0.12:
                    dropped += 1
                    next_t = time.monotonic()
        finally:
            pusher.close()
            comp.sources.clear()
            with self._lock:
                if self._media_reader:
                    self._media_reader.close()
                    self._media_reader = None
                if self._bgm_reader:
                    self._bgm_reader.close()
                    self._bgm_reader = None
            st_end = self.db.get_stream(self.stream_id)
            if st_end:
                st_end.metrics.current_fps = 0.0
                st_end.metrics.bitrate_kbps = 0
                st_end.metrics.active_tvc = False
                st_end.metrics.active_reply_label = ""
                final_status = StreamStatus.SCHEDULED if st_end.auto_schedule_enabled else StreamStatus.STOPPED
                self.db.set_stream_runtime(self.stream_id, final_status, metrics=st_end.metrics)
                if self._event_cb:
                    self._event_cb(self.stream_id, {"type": "status", "stream_id": self.stream_id, "status": final_status.value})
