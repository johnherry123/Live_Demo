"""BroadcastEngine — orchestrator: avatar + lip-sync + audio queue + compositor + pusher + preview + thống kê.

Vòng tick 25 FPS chạy trên thread riêng ưu tiên cao (``avlive-tick``). Mọi lệnh từ IPC (thread asyncio) chỉ đổi
trạng thái qua cấu trúc thread-safe/đổi tham chiếu nguyên tử; thread tick không bao giờ await/khoá lâu.
Vòng tick chạy suốt đời tiến trình: preview hoạt động cả khi chưa START_BROADCAST (SRS: idle = clip ping-pong + BGM).
"""
from __future__ import annotations

import contextlib
import functools
import logging
import queue
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from avlive_contracts import ipc as ipc_models
from avlive_contracts.enums import (AvatarState, BroadcastState, EngineErrorCode, EngineType, PrecacheKind,
                                    SpeechPhase, SpeechSource)
from avlive_contracts.ipc import PrecacheItem, PrecacheResultItem, SceneOverlay

from . import SAMPLES_PER_TICK
from .audio.cache import AudioCache, text_sha256
from .audio.dual_queue import (BaseSentenceSpec, DualAudioQueue, InterruptQueueFull, SpeechEvent)
from .audio.mic import MicCapture, mic_available
from .audio.mixer import BgmMixer
from .audio.pcm_io import (decode_audio_file, duration_ms, read_pcm_file, write_pcm_file, write_wav_file)
from .avpkg.loader import AvpkgError, LoadedAvatarPackage, load_avpkg
from .compositing.five_layer import FiveLayerCompositor
from .hardware.probe import query_live_vram_used_mb
from .lipsync import BASELINE_GPU_NAME, available_engines, create_backend
from .lipsync.base import LipSyncBackend
from .models.manager import ModelManager, WarmUpReport
from .output.ffmpeg_pusher import (AudioConfig, FFmpegNvencPusher, PusherConfig, ReconnectConfig, VideoConfig)
from .output.profile import EncoderProfile
from .pacing.monotonic_pacer import FrameTick, MonotonicFramePacer
from .preview.shm_writer import SharedPreviewWriter
from .tts.engine import TtsEngine, create_tts, synthesize_pcm44k
from .tts.normalizer import normalize_vi

log = logging.getLogger("broadcast_engine.engine")


def _op(name: str):  # type: ignore[no-untyped-def]
    """Đánh dấu thao tác nặng đang chạy (để log "tick gap" chỉ ra thủ phạm)."""
    def deco(fn):  # type: ignore[no-untyped-def]
        @functools.wraps(fn)
        def wrapper(self, *a, **kw):  # type: ignore[no-untyped-def]
            with self._track(name):
                return fn(self, *a, **kw)
        return wrapper
    return deco


class EngineCommandError(Exception):
    """Lỗi lệnh => ACK REJECTED với ``code``."""

    def __init__(self, code: EngineErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class EngineConfig:
    profile: EncoderProfile
    lipsync_mode: str = "auto"
    dry_run_sink: str | None = None
    assets_root: Path | None = None
    cpu_scale: float = 1.0
    tts_prefer: str = "auto"
    x264_preset: str = "superfast"
    x264_threads: int = 0
    preview_every: int = 1
    verify_avpkg: bool = True
    tts: TtsEngine | None = None          # tiêm TTS (test); None = chọn theo ``tts_prefer``
    tts_desc: str = ""
    background: str | None = None
    #: Số thread OpenCV trên đường tick. Mặc định 0: chạy tuần tự ngay trên thread tick (ưu tiên cao), tránh
    #: đợi các worker thread ưu tiên NORMAL của OpenCV khi CPU bị tranh chấp.
    cv2_threads: int = 0


@dataclass(frozen=True)
class EngineStateSnapshot:
    broadcast_state: BroadcastState
    avatar_state: AvatarState
    loaded_avatar_id: str | None
    engine: EngineType | None
    reconnect_attempt: int


class _LockedTts:
    """Bọc TtsEngine bằng khoá: mỗi lệnh gọi/ mỗi chunk streaming tuần tự (VieNeu không đảm bảo thread-safe)."""

    def __init__(self, inner: TtsEngine) -> None:
        self._inner = inner
        self._lock = threading.Lock()
        self.name = inner.name
        self.sample_rate = inner.sample_rate
        self.is_test_voice = getattr(inner, "is_test_voice", False)
        if hasattr(inner, "synthesize_stream"):
            self.synthesize_stream = self._stream  # type: ignore[method-assign]

    def synthesize(self, text: str) -> np.ndarray:
        with self._lock:
            return self._inner.synthesize(text)

    def _stream(self, text: str):  # type: ignore[no-untyped-def]
        with self._lock:
            it = iter(self._inner.synthesize_stream(text))  # type: ignore[attr-defined]
        while True:
            with self._lock:
                try:
                    chunk = next(it)
                except StopIteration:
                    return
            yield chunk


@functools.lru_cache(maxsize=1)
def _win32_kernel32():  # type: ignore[no-untyped-def]
    import ctypes
    import ctypes.wintypes as w

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k32.GetCurrentProcess.argtypes = []
    k32.GetCurrentProcess.restype = w.HANDLE
    k32.GetCurrentThread.argtypes = []
    k32.GetCurrentThread.restype = w.HANDLE
    k32.GetPriorityClass.argtypes = [w.HANDLE]
    k32.GetPriorityClass.restype = w.DWORD
    k32.SetPriorityClass.argtypes = [w.HANDLE, w.DWORD]
    k32.SetPriorityClass.restype = w.BOOL
    k32.SetThreadPriority.argtypes = [w.HANDLE, ctypes.c_int]
    k32.SetThreadPriority.restype = w.BOOL
    k32.SetProcessInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k32.SetProcessInformation.restype = w.BOOL
    return k32


def _set_thread_priority_high() -> tuple[int, int] | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        k32 = _win32_kernel32()
        k32.SetThreadPriority(k32.GetCurrentThread(), 2)   # THREAD_PRIORITY_HIGHEST
        proc_h = k32.GetCurrentProcess()
        # Tắt điều tiết tốc độ & độ phân giải timer nền trên Windows 10/11 (PowerThrottling = 4)
        try:
            class _PowerThrottlingState(ctypes.Structure):
                _fields_ = [
                    ("Version", ctypes.c_uint32),
                    ("ControlMask", ctypes.c_uint32),
                    ("StateMask", ctypes.c_uint32),
                ]

            pts = _PowerThrottlingState(1, 0x1 | 0x4, 0)
            k32.SetProcessInformation(proc_h, 4, ctypes.byref(pts), ctypes.sizeof(pts))
        except Exception:  # noqa: BLE001 - Windows < 10.0.16299 không hỗ trợ ProcessPowerThrottling
            log.debug("bỏ qua SetProcessInformation", exc_info=True)
        prev_cls = int(k32.GetPriorityClass(proc_h))
        # HIGH_PRIORITY_CLASS (0x80): bảo vệ nhịp 40ms của BroadcastEngine khỏi tác vụ nền / encoder trên Windows
        if prev_cls in (0x20, 0x8000) and k32.SetPriorityClass(proc_h, 0x80):
            return int(proc_h), prev_cls
    except Exception:  # noqa: BLE001
        log.debug("không đặt được ưu tiên thread", exc_info=True)
    return None


def _restore_priority_class(saved: tuple[int, int] | None) -> None:
    if saved is None or sys.platform != "win32":
        return
    try:
        import ctypes.wintypes as w

        proc_h, prev_cls = saved
        _win32_kernel32().SetPriorityClass(w.HANDLE(proc_h), prev_cls)
    except Exception:  # noqa: BLE001
        log.debug("không khôi phục được priority class", exc_info=True)


class BroadcastEngine:
    def __init__(
        self,
        config: EngineConfig,
        *,
        on_state: Callable[[EngineStateSnapshot], None] | None = None,
        on_speech: Callable[[SpeechEvent], None] | None = None,
        on_error: Callable[[EngineErrorCode, str, bool], None] | None = None,
    ) -> None:
        self.cfg = config
        self._on_state = on_state
        self._on_speech = on_speech
        self._on_error = on_error

        tts, desc = (config.tts, config.tts_desc or config.tts.name) if config.tts is not None \
            else create_tts(config.tts_prefer)
        self.tts_desc = desc
        self.tts: TtsEngine = _LockedTts(tts)  # type: ignore[assignment]
        self.is_test_voice = bool(getattr(tts, "is_test_voice", False))
        log.info("TTS đang dùng: %s", desc)

        self.lipsync_desc = BASELINE_GPU_NAME
        cv2.setNumThreads(max(0, config.cv2_threads))
        self.compositor = FiveLayerCompositor(scale=config.cpu_scale, background=config.background,
                                              resolve_path=self.resolve_path)
        self.bgm = BgmMixer()
        self.audio_cache = AudioCache(self.tts)
        self.audio = DualAudioQueue(self.tts, on_event=self._on_speech_event, cache=self.audio_cache)
        self.pacer = MonotonicFramePacer()

        self.data_root: Path | None = None
        self.shopee_uid: str | None = None
        self._preview: SharedPreviewWriter | None = None
        self._renderer: LipSyncBackend | None = None
        self._package: LoadedAvatarPackage | None = None
        self._loaded_engine: EngineType | None = None
        self._pusher: FFmpegNvencPusher | None = None
        self._pusher_dropped_total = 0
        self._broadcast_state = BroadcastState.IDLE
        self._requested_avatar_state = AvatarState.SPEAKING_NORMAL
        self._fillers: dict[str, np.ndarray] = {}
        self._cache_dirs: list[Path] = []
        self._mic: MicCapture | None = None

        self._stop = threading.Event()
        self._scene_q: queue.Queue[SceneOverlay | None] = queue.Queue(maxsize=8)
        self._scene_lock = threading.Lock()
        self._scene_thread: threading.Thread | None = None
        self._tick_thread: threading.Thread | None = None
        self._tick_counter = 0
        self._tick_errors = 0
        self._last_err_log = 0.0
        self._pts_base_index = 0
        self._t_start = time.monotonic()
        self._last_state_tuple: tuple | None = None
        self._lock = threading.Lock()
        self.max_tick_work_ms = 0.0
        self._ops: dict[str, int] = {}
        self._ops_lock = threading.Lock()
        self.gap_events: deque[dict[str, object]] = deque(maxlen=64)
        self._stage_ms: list[float] = [0.0] * 7
        self._render_ms_ring: deque[float] = deque(maxlen=250)
        self._render_max_ms = 0.0
        self.last_warmup_report: WarmUpReport | None = None
        self._last_vram_probe_at = 0.0
        self._last_vram_used_mb: int | None = None

    def set_callbacks(
        self,
        on_state: Callable[[EngineStateSnapshot], None] | None,
        on_speech: Callable[[SpeechEvent], None] | None,
        on_error: Callable[[EngineErrorCode, str, bool], None] | None,
    ) -> None:
        self._on_state, self._on_speech, self._on_error = on_state, on_speech, on_error

    # ------------------------------------------------------------------ đường dẫn
    def resolve_path(self, p: str | Path) -> Path:
        path = Path(p)
        if path.is_absolute():
            return path
        cands: list[Path] = []
        if self.data_root is not None:
            cands.append(self.data_root / path)
        if self.cfg.assets_root is not None:
            cands.append(self.cfg.assets_root / path)
        cands.append(Path.cwd() / path)
        for c in cands:
            if c.exists():
                return c
        return cands[0]

    def _resolve_out_dir(self, p: str) -> Path:
        path = Path(p)
        if path.is_absolute():
            return path
        base = self.data_root if self.data_root is not None else Path.cwd()
        return base / path

    # ------------------------------------------------------------------ vòng đời
    def start(self) -> None:
        if self._tick_thread is not None:
            return
        # Khởi động nóng TTS, Compositor 5 lớp và kiểm tra mô hình TRƯỚC khi đồng hồ 25 FPS chạy (0 skipped ticks)
        self.last_warmup_report = ModelManager().warm_up_all(
            compositor=self.compositor,
            tts_engine=self.tts,
            warm_matting=True,
            warm_compositor=True,
            warm_tts=True,
            lipsync_iters=1,
        )
        self.audio.start()
        self._stop.clear()
        self._scene_thread = threading.Thread(target=self._scene_loop, name="avlive-scene", daemon=True)
        self._scene_thread.start()
        self._tick_thread = threading.Thread(target=self._tick_loop, name="avlive-tick", daemon=True)
        self._tick_thread.start()

    def attach_session(self, shopee_uid: str, data_root: str) -> str:
        """Gọi khi HANDSHAKE: tạo preview SHM theo shop. Trả tên mapping."""
        self.shopee_uid = shopee_uid
        self.data_root = Path(data_root)
        if self._preview is None:
            self._preview = SharedPreviewWriter(shopee_uid, data_root=self.data_root)
        return self._preview.name

    @property
    def preview_name(self) -> str | None:
        return self._preview.name if self._preview else None

    def shutdown(self, grace_ms: int = 5000) -> list[str]:
        """Dừng mọi thứ, join mọi thread. Trả danh sách thread KHÔNG join được (rỗng = sạch)."""
        leftovers: list[str] = []
        deadline = time.monotonic() + max(0.0, grace_ms / 1000.0)
        try:
            self.stop_broadcast(timeout=max(1.0, min(15.0, deadline - time.monotonic())))
        except Exception:  # noqa: BLE001
            log.exception("stop_broadcast khi shutdown lỗi")
        self._stop.set()
        t = self._tick_thread
        if t is not None:
            t.join(5.0)
            if t.is_alive():
                leftovers.append(t.name)
            self._tick_thread = None
        self.set_mic(False, None, quiet=True)
        self.audio.close()
        st, self._scene_thread = self._scene_thread, None
        if st is not None:
            self._scene_q.put(None)
            st.join(5.0)
            if st.is_alive():
                leftovers.append(st.name)
        self.compositor.close()
        r, self._renderer = self._renderer, None
        if r is not None:
            r.unload()
        pkg, self._package = self._package, None
        if pkg is not None:
            pkg.close()
        pv, self._preview = self._preview, None
        if pv is not None:
            pv.close()
        return leftovers

    # ------------------------------------------------------------------ theo dõi thao tác nặng / khoảng trễ tick
    @contextlib.contextmanager
    def _track(self, name: str):  # type: ignore[no-untyped-def]
        with self._ops_lock:
            self._ops[name] = self._ops.get(name, 0) + 1
        try:
            yield
        finally:
            with self._ops_lock:
                self._ops[name] -= 1
                if self._ops[name] <= 0:
                    del self._ops[name]

    def _active_ops(self) -> list[str]:
        with self._ops_lock:
            return sorted(self._ops)

    def _record_gap(self, tick: FrameTick, work_ms: float, stages: list[float]) -> None:
        """Ghi + log MỌI tick trễ > 1.5 khung hoặc làm việc > 30 ms, kèm thao tác nặng đang chạy & thread khác đang làm gì."""
        me = threading.get_ident()
        names = {t.ident: t.name for t in threading.enumerate()}
        frames = {}
        for tid, fr in sys._current_frames().items():
            if tid != me and tid in names:
                frames[names[tid]] = f"{fr.f_code.co_name}:{fr.f_lineno}"
        ev = {"tick": tick.index, "late_ms": round(tick.lateness_ns / 1e6, 1), "skipped": tick.skipped,
              "work_ms": round(work_ms, 1), "stages_ms": [round(x, 1) for x in stages],
              "ops": self._active_ops(), "threads": frames}
        self.gap_events.append(ev)
        log.warning("TICK GAP #%d late=%.1fms skipped=%d work=%.1fms stages[pull,mix,render,compose,preview,push]=%s ops=%s threads=%s",
                    tick.index, tick.lateness_ns / 1e6, tick.skipped, work_ms, ev["stages_ms"], ev["ops"], frames)

    # ------------------------------------------------------------------ tick loop
    def _tick_loop(self) -> None:
        saved_prio = _set_thread_priority_high()
        saved_cv_threads = cv2.getNumThreads()
        cv2.setNumThreads(2)
        voice = np.zeros(SAMPLES_PER_TICK, dtype=np.int16)
        mixed = np.zeros(SAMPLES_PER_TICK, dtype=np.int16)
        self.pacer.start()
        self._t_start = time.monotonic()
        try:
            while not self._stop.is_set():
                tick = self.pacer.wait_next()
                t0 = time.perf_counter()
                late = tick.lateness_ns > 60_000_000 or tick.skipped > 0
                try:
                    self._do_tick(tick, voice, mixed)
                except Exception as e:  # noqa: BLE001 - vòng tick không bao giờ được chết
                    self._tick_errors += 1
                    now = time.monotonic()
                    if now - self._last_err_log > 5.0:
                        self._last_err_log = now
                        log.exception("lỗi trong tick %d (%s)", tick.index, e)
                dt = (time.perf_counter() - t0) * 1000.0
                if dt > self.max_tick_work_ms:
                    self.max_tick_work_ms = dt
                if late or dt > 30.0:
                    self._record_gap(tick, dt, self._stage_ms)
                self._tick_counter += 1
        finally:
            self.pacer.stop()
            if saved_cv_threads > 0:
                cv2.setNumThreads(saved_cv_threads)
            _restore_priority_class(saved_prio)

    def _do_tick(self, tick: FrameTick, voice: np.ndarray, mixed: np.ndarray) -> None:
        pusher = self._pusher
        pc = time.perf_counter
        t_a = pc()
        if tick.skipped and pusher is not None:
            # khung bị bỏ do resync: vẫn phát tiếp audio đúng thời gian thực để A/V khớp
            for k in range(min(tick.skipped, 25)):
                self.audio.pull(voice)
                self.bgm.mix(voice, mixed)
                pusher.push(None, mixed, index=tick.index - tick.skipped + k)
        self.audio.pull(voice)
        speaking = self.audio.is_speaking
        t_b = pc()
        self.bgm.mix(voice, mixed)
        t_c = pc()

        mc = None
        renderer = self._renderer
        if renderer is not None:
            mc = renderer.render(speaking, self._requested_avatar_state, voice)
        t_d = pc()
        bgr = self.compositor.compose(mc)
        t_e = pc()

        pv = self._preview
        if pv is not None and tick.index % max(1, self.cfg.preview_every) == 0:
            slot = pv.begin_frame()
            self.compositor.write_preview(slot)
            pv.commit(max(0, (tick.index - self._pts_base_index) * 40))

        t_f = pc()
        if pusher is not None:
            pusher.push(bgr, mixed, index=tick.index)
        t_g = pc()
        render_ms = (t_d - t_c) * 1e3
        self._render_ms_ring.append(render_ms)
        if render_ms > self._render_max_ms:
            self._render_max_ms = render_ms
        st = self._stage_ms
        st[0], st[1], st[2], st[3], st[4], st[5] = ((t_b - t_a) * 1e3, (t_c - t_b) * 1e3, render_ms,
                                                    (t_e - t_d) * 1e3, (t_f - t_e) * 1e3, (t_g - t_f) * 1e3)
        self._maybe_emit_state()

    # ------------------------------------------------------------------ trạng thái
    def _current_avatar_state(self) -> AvatarState:
        r = self._renderer
        st = getattr(r, "current_state", None)
        return st if isinstance(st, AvatarState) else AvatarState.IDLE_LISTENING

    def snapshot_state(self) -> EngineStateSnapshot:
        p = self._pusher
        bs = p.state if p is not None else self._broadcast_state
        return EngineStateSnapshot(bs, self._current_avatar_state(),
                                   self._package.avatar_id if self._package else None, self._loaded_engine,
                                   p.reconnect_attempt if p is not None else 0)

    def _maybe_emit_state(self) -> None:
        snap = self.snapshot_state()
        tup = (snap.broadcast_state, snap.avatar_state, snap.loaded_avatar_id, snap.engine, snap.reconnect_attempt)
        if tup != self._last_state_tuple:
            self._last_state_tuple = tup
            if self._on_state is not None:
                try:
                    self._on_state(snap)
                except Exception:  # noqa: BLE001
                    log.exception("on_state callback lỗi")

    def _set_broadcast_state(self, st: BroadcastState) -> None:
        self._broadcast_state = st
        self._maybe_emit_state()

    def _on_pusher_state(self, st: BroadcastState, attempt: int) -> None:
        self._maybe_emit_state()

    def _on_pusher_error(self, code: EngineErrorCode, msg: str, fatal: bool) -> None:
        if self._on_error is not None:
            self._on_error(code, msg, fatal)

    def _on_speech_event(self, ev: SpeechEvent) -> None:
        if ev.phase == SpeechPhase.STARTED and ev.payload is not None:
            overlay, avatar_state = ev.payload
            if avatar_state is not None:
                self._requested_avatar_state = avatar_state
            if overlay is not None:
                # KHÔNG dựng scene (PIL/mở video) trên thread tick: giao cho worker nền (hàng đợi có giới hạn)
                try:
                    self._scene_q.put_nowait(overlay)
                except queue.Full:
                    try:
                        self._scene_q.get_nowait()          # bỏ scene cũ nhất, giữ scene mới nhất
                        self._scene_q.put_nowait(overlay)
                    except (queue.Empty, queue.Full):
                        log.warning("scene queue đầy; bỏ scene_overlay")
        if ev.phase in (SpeechPhase.FINISHED, SpeechPhase.DROPPED) and ev.source in (
                SpeechSource.INTERRUPT, SpeechSource.DIRECTOR_WHISPER):
            self._requested_avatar_state = AvatarState.SPEAKING_NORMAL
        if self._on_speech is not None:
            self._on_speech(ev)

    # ------------------------------------------------------------------ LOAD_AVATAR
    @_op("LOAD_AVATAR")
    def load_avatar(self, avpkg_path: str, engine: EngineType, expected_shop: str) -> None:
        if self.shopee_uid is not None and expected_shop != self.shopee_uid:
            raise EngineCommandError(EngineErrorCode.AVPKG_SHOP_MISMATCH,
                                     f"expected_bound_shop_id={expected_shop} không khớp shop của phiên ({self.shopee_uid})")
        try:
            pkg = load_avpkg(self.resolve_path(avpkg_path), self.shopee_uid or expected_shop,
                             verify=self.cfg.verify_avpkg)
        except AvpkgError as e:
            raise EngineCommandError(e.code, e.message) from e
        if engine not in pkg.manifest.supported_engines:
            pkg.close()
            raise EngineCommandError(EngineErrorCode.ENGINE_LOAD_FAILED,
                                     f"gói không hỗ trợ engine {engine.value} "
                                     f"(supported: {[e.value for e in pkg.manifest.supported_engines]})")
        try:
            backend, desc = create_backend(self.cfg.lipsync_mode, engine)
            backend.load(pkg)
            # Chỉ warm-up 1 tick trên backend lip-sync vừa nạp (không giữ GIL lâu hơn 1 khung 40 ms)
            lip_warm = ModelManager().warm_up_all(
                lipsync_backend=backend,
                tts_engine=self.tts,
                warm_matting=False,
                warm_compositor=False,
                warm_tts=False,
                lipsync_iters=1,
                probe_vram=False,
            )
            self.last_warmup_report = lip_warm
            log.info("Lip-sync warm-up hoàn tất trong %.1f ms (backend=%s)",
                     lip_warm.lipsync_ms, lip_warm.lipsync_backend)
        except ValueError as e:
            pkg.close()
            raise EngineCommandError(EngineErrorCode.ENGINE_LOAD_FAILED, str(e)) from e
        old_r, old_pkg = self._renderer, self._package
        self._package, self._renderer = pkg, backend     # hoán đổi nguyên tử (thread tick đọc tham chiếu mỗi tick)
        self.lipsync_desc = desc
        self._loaded_engine = engine
        self._wait_ticks(3)                              # đảm bảo tick không còn đụng tới gói cũ
        if old_r is not None:
            old_r.unload()
        if old_pkg is not None:
            old_pkg.close()
        self._maybe_emit_state()
        log.info("đã nạp avatar %s (engine yêu cầu=%s, backend=%s)", pkg.avatar_id, engine.value, desc)

    def _wait_ticks(self, n: int, timeout: float = 2.0) -> None:
        target = self._tick_counter + n
        end = time.monotonic() + timeout
        while self._tick_counter < target and time.monotonic() < end and self._tick_thread is not None:
            time.sleep(0.01)

    # ------------------------------------------------------------------ PRECACHE_AUDIO
    @_op("PRECACHE_AUDIO")
    def precache(self, cache_dir: str, items: list[PrecacheItem], overwrite: bool,
                 on_batch: Callable[[int, int, bool, list[PrecacheResultItem]], None], batch_size: int = 10) -> None:
        out_dir = self._resolve_out_dir(cache_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        if out_dir not in self._cache_dirs:
            self._cache_dirs.append(out_dir)
        rel_prefix = cache_dir.replace("\\", "/").rstrip("/")
        total = len(items)
        batch: list[PrecacheResultItem] = []
        done = 0
        for it in items:
            batch.append(self._precache_one(it, out_dir, rel_prefix, overwrite))
            done += 1
            if len(batch) >= batch_size and done < total:
                on_batch(done, total, False, batch)
                batch = []
        on_batch(done, total, True, batch)

    def _precache_one(self, it: PrecacheItem, out_dir: Path, rel_prefix: str, overwrite: bool) -> PrecacheResultItem:
        sha = text_sha256(it.text_normalized)
        safe = "".join(c if (c.isalnum() or c in "_-.") else "_" for c in it.ref_id)
        fname = f"script_{safe}.pcm" if it.kind == PrecacheKind.SCRIPT else f"{safe}.wav"
        path = out_dir / fname
        try:
            if path.is_file() and not overwrite:
                pcm = read_pcm_file(path)
            else:
                pcm = synthesize_pcm44k(self.tts, normalize_vi(it.text_normalized))
                if pcm.size == 0:
                    raise ValueError("TTS trả về âm thanh rỗng")
                if it.kind == PrecacheKind.SCRIPT:
                    write_pcm_file(path, pcm)
                else:
                    write_wav_file(path, pcm)
            if it.kind == PrecacheKind.FILLER:
                self._fillers[it.ref_id] = pcm
            pcm_path = f"{rel_prefix}/{fname}" if not Path(rel_prefix).is_absolute() else str(path)
            return PrecacheResultItem(kind=it.kind, ref_id=it.ref_id, ok=True, pcm_path=pcm_path,
                                      duration_ms=max(1, duration_ms(pcm.shape[0])), text_sha256=sha)
        except Exception as e:  # noqa: BLE001
            log.warning("precache %s/%s lỗi: %s", it.kind.value, it.ref_id, e)
            return PrecacheResultItem(kind=it.kind, ref_id=it.ref_id, ok=False, text_sha256=sha,
                                      error=f"{type(e).__name__}: {e}")

    def _find_filler(self, filler_id: str) -> np.ndarray | None:
        pcm = self._fillers.get(filler_id)
        if pcm is not None:
            return pcm
        cands = [d / f"{filler_id}.wav" for d in self._cache_dirs]
        if self.data_root is not None:
            cands.append(self.data_root / "pcm_cache" / f"{filler_id}.wav")
        if self.cfg.assets_root is not None:
            cands.append(self.cfg.assets_root / "fillers" / f"{filler_id}.wav")
        for c in cands:
            if c.is_file():
                try:
                    pcm = decode_audio_file(c)
                except Exception:  # noqa: BLE001
                    continue
                self._fillers[filler_id] = pcm
                return pcm
        return None

    # ------------------------------------------------------------------ BaseScript / Interrupt / Scene
    @_op("SET_BASE_SCRIPT")
    def set_base_script(self, cmd: ipc_models.SetBaseScript) -> int:
        specs = []
        for s in cmd.sentences:
            pcm_path = str(self.resolve_path(s.pcm_path)) if s.pcm_path else None
            specs.append(BaseSentenceSpec(s.sentence_id, s.text_normalized, s.est_duration_ms, pcm_path))
        return self.audio.set_base_script(specs, cmd.loop, cmd.replace_existing, cmd.pin_index)

    @_op("ENQUEUE_INTERRUPT")
    def enqueue_interrupt(self, cmd: ipc_models.EnqueueInterruptSpeech, received_ns: int) -> str | None:
        """Trả về chuỗi cảnh báo (vd. filler không tìm thấy) hoặc None."""
        warning = None
        filler = None
        if cmd.filler_wav_id:
            filler = self._find_filler(cmd.filler_wav_id)
            if filler is None:
                warning = f"filler '{cmd.filler_wav_id}' chưa được PRECACHE; bỏ qua filler"
                log.warning(warning)
        try:
            self.audio.enqueue_interrupt(
                text=cmd.tts_text_normalized, priority=cmd.priority, trace_id=cmd.trace_id, filler_pcm=filler,
                filler_id=cmd.filler_wav_id if filler is not None else None,
                pin_index=cmd.scene_overlay.active_pin_index, payload=(cmd.scene_overlay, cmd.avatar_state),
                received_ns=received_ns)
        except InterruptQueueFull as e:
            raise EngineCommandError(EngineErrorCode.INTERNAL, str(e)) from e
        return warning

    @_op("DIRECTOR_WHISPER")
    def director_whisper(self, cmd: ipc_models.DirectorWhisper, received_ns: int) -> None:
        try:
            self.audio.enqueue_whisper(
                text=cmd.tts_text_normalized, trace_id=cmd.trace_id,
                pin_index=cmd.scene_overlay.active_pin_index if cmd.scene_overlay else None,
                payload=(cmd.scene_overlay, None) if cmd.scene_overlay is not None else None,
                received_ns=received_ns)
        except InterruptQueueFull as e:
            raise EngineCommandError(EngineErrorCode.INTERNAL, str(e)) from e

    @_op("UPDATE_SCENE")
    def update_scene(self, overlay: SceneOverlay) -> None:
        with self._scene_lock:
            self.compositor.set_scene(overlay)

    def _scene_loop(self) -> None:
        while True:
            item = self._scene_q.get()
            if item is None:
                return
            try:
                with self._track("SCENE_BUILD"), self._scene_lock:
                    self.compositor.set_scene(item)
            except Exception:  # noqa: BLE001
                log.exception("áp scene_overlay lỗi")

    # ------------------------------------------------------------------ BGM / MIC
    @_op("SET_BGM")
    def set_bgm(self, path: str | None, gain_db: float) -> None:
        if path is None:
            self.bgm.set_bgm(None, gain_db)
            return
        p = self.resolve_path(path)
        if not p.is_file():
            raise EngineCommandError(EngineErrorCode.INTERNAL, f"không thấy tệp BGM: {path}")
        try:
            pcm = decode_audio_file(p)
        except Exception as e:  # noqa: BLE001
            raise EngineCommandError(EngineErrorCode.INTERNAL, f"không giải mã được BGM: {e}") from e
        self.bgm.set_bgm(pcm, gain_db)

    def set_mic(self, enabled: bool, device: str | None, quiet: bool = False) -> None:
        if enabled:
            ok, why = mic_available()
            if not ok:
                raise EngineCommandError(EngineErrorCode.INTERNAL, why)
            if self._mic is not None:
                return
            try:
                mic = MicCapture(device)
                mic.start()
            except Exception as e:  # noqa: BLE001
                raise EngineCommandError(EngineErrorCode.INTERNAL, f"không mở được micro: {e}") from e
            self._mic = mic
            self.audio.set_mic_source(mic.source)
        else:
            mic, self._mic = self._mic, None
            if mic is not None:
                self.audio.set_mic_source(None)
                try:
                    mic.stop()
                except Exception:  # noqa: BLE001
                    if not quiet:
                        log.exception("dừng micro lỗi")

    # ------------------------------------------------------------------ START / STOP broadcast
    @_op("START_BROADCAST")
    def start_broadcast(self, cmd: ipc_models.StartBroadcast) -> str:
        """Trả mô tả đích (đã che key) để log/ACK detail."""
        cur = self._pusher
        if cur is not None and cur.state not in (BroadcastState.STOPPED, BroadcastState.FAILED):
            raise EngineCommandError(EngineErrorCode.INVALID_STATE, f"đang phát (state={cur.state.value})")
        if self._renderer is None:
            raise EngineCommandError(EngineErrorCode.INVALID_STATE, "chưa LOAD_AVATAR")
        prof = self.cfg.profile
        if prof.name == "gpu" and not (prof.nvenc_available or prof.codec == "h264_videotoolbox"):
            raise EngineCommandError(EngineErrorCode.NVENC_UNAVAILABLE, prof.reason)
        if self.cfg.dry_run_sink:
            sink, shown = self.cfg.dry_run_sink, f"dry-run:{self.cfg.dry_run_sink}"
        else:
            sink = cmd.rtmp_url.rstrip("/") + "/" + cmd.stream_key
            shown = cmd.rtmp_url.rstrip("/") + "/***"
        v = cmd.video
        vcfg = VideoConfig(self.compositor.width, self.compositor.height, v.fps, v.bitrate_kbps,
                           v.gop_seconds * v.fps, v.nvenc_preset, self.cfg.x264_preset, self.cfg.x264_threads)
        acfg = AudioConfig(cmd.audio.sample_rate_hz, cmd.audio.channels, cmd.audio.bitrate_kbps)
        r = cmd.reconnect
        pcfg = PusherConfig(sink=sink, profile=prof.name, codec=prof.codec, video=vcfg, audio=acfg,
                            reconnect=ReconnectConfig(float(r.min_delay_s), float(r.max_delay_s), r.max_attempts))
        self.set_bgm(cmd.bgm.path, cmd.bgm.gain_db)
        pusher = FFmpegNvencPusher(pcfg, on_state=self._on_pusher_state, on_error=self._on_pusher_error)
        pusher.start()
        self._pts_base_index = self.pacer.ticks
        self._pusher = pusher
        self._broadcast_state = BroadcastState.STARTING
        self._maybe_emit_state()
        log.info("START_BROADCAST -> %s (profile=%s, %dx%d, %d kbps)", shown, prof.name, vcfg.width, vcfg.height,
                 vcfg.bitrate_kbps)
        return shown

    @_op("STOP_BROADCAST")
    def stop_broadcast(self, timeout: float = 15.0) -> bool:
        p = self._pusher
        if p is None:
            return True
        self._broadcast_state = BroadcastState.STOPPING
        self._maybe_emit_state()
        self._pusher = None                      # tick ngừng push trước
        ok = p.stop(drain=True, timeout=timeout)
        self._pusher_dropped_total += p.encoder_dropped
        self._broadcast_state = BroadcastState.STOPPED
        self._maybe_emit_state()
        return ok

    # ------------------------------------------------------------------ thống kê
    def _cached_vram_used_mb(self) -> int | None:
        if not self.cfg.profile.nvenc_available:
            return None
        now = time.monotonic()
        if now - self._last_vram_probe_at >= 3.0:
            self._last_vram_probe_at = now
            self._last_vram_used_mb = query_live_vram_used_mb()
        return self._last_vram_used_mb

    def snapshot_stats(self) -> dict[str, float | int | None]:
        ps = self.pacer.stats()
        p = self._pusher
        return {
            "uptime_s": int(time.monotonic() - self._t_start),
            "fps_actual": ps.fps_actual,
            "frame_drift_ms_p99": ps.lateness_p99_ms,
            "frames_dropped": self.pacer.frames_skipped + self._pusher_dropped_total
            + (p.encoder_dropped if p is not None else 0),
            "base_queue_depth": self.audio.base_depth,
            "interrupt_queue_depth": self.audio.interrupt_depth,
            "nvenc_bitrate_kbps": p.measured_bitrate_kbps if p is not None else 0.0,
            "vram_used_mb": self._cached_vram_used_mb(),
            "tts_ttfa_ms": self.audio.last_tts_ttfa_ms,
            "av_sync_error_ms": p.av_sync_error_ms if p is not None else None,
        }

    def detailed_metrics(self) -> dict[str, object]:
        ps = self.pacer.stats()
        p = self._pusher
        cs = self.compositor.stats()
        rs = sorted(self._render_ms_ring)
        r_med = rs[len(rs) // 2] if rs else 0.0
        r_p99 = rs[min(len(rs) - 1, int(len(rs) * 0.99))] if rs else 0.0
        return {
            "ticks": ps.ticks, "fps_actual": ps.fps_actual, "lateness_p50_ms": ps.lateness_p50_ms,
            "lateness_p99_ms": ps.lateness_p99_ms, "lateness_max_ms": ps.lateness_max_ms,
            "frames_skipped": ps.frames_skipped, "tick_errors": self._tick_errors,
            "max_tick_work_ms": self.max_tick_work_ms, "tick_gaps": list(self.gap_events)[-10:],
            "render_median_ms": round(r_med, 3), "render_p99_ms": round(r_p99, 3),
            "render_max_ms": round(self._render_max_ms, 3),
            "compositor_median_ms": cs["median_ms"], "compositor_p99_ms": cs["p99_ms"],
            "compositor_max_ms": cs["max_ms"],
            "encoder_dropped": (p.encoder_dropped if p else 0) + self._pusher_dropped_total,
            "encoder_queue_depth": p.queue_depth if p else 0,
            "pusher_state": p.state.value if p else self._broadcast_state.value,
            "pusher_max_push_ms": p.max_push_ms if p else 0.0,
            "frames_encoded": p.frames_encoded if p else 0,
            "measured_bitrate_kbps": p.measured_bitrate_kbps if p else 0.0,
            "reconnect_attempt": p.reconnect_attempt if p else 0,
            "audio_underrun_ticks": self.audio.underrun_ticks,
            "tts_ttfa_ms": self.audio.last_tts_ttfa_ms,
            "av_sync_error_ms": p.av_sync_error_ms if p else None,
            "vram_used_mb": self._cached_vram_used_mb(),
            "warmup_total_ms": self.last_warmup_report.total_ms if self.last_warmup_report else None,
            "preview_frames": self._preview.frame_seq if self._preview else 0,
        }

    # ------------------------------------------------------------------ thông tin handshake
    @property
    def gpu_name(self) -> str:
        return f"{self.lipsync_desc} | TTS: {self.tts_desc}"

    @property
    def available_engines(self) -> list[EngineType]:
        return available_engines()
