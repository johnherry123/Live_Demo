"""FFmpegNvencPusher — muxer PyAV (FLV/RTMP hoặc tệp cục bộ) với writer thread, hàng đợi có giới hạn, tự kết nối lại.

Thiết kế
--------
* ``push(frame_bgr, pcm_int16)`` do thread tick gọi: KHÔNG BAO GIỜ chặn. Khung được sao chép vào bể bộ đệm dựng sẵn
  (``queue_frames`` + dự phòng); hàng đợi đầy -> bỏ khung CŨ NHẤT (giữ lại PCM của tick đó) và đếm ``encoder_dropped``.
* Writer thread: BGR->YUV420P (swscale, BT.709 limited) -> encoder (``libx264`` | ``h264_nvenc``) -> mux FLV.
  Audio AAC 44.1 kHz 128 kbps từ PCM đã mix. PTS video = chỉ số tick (gap = khung bỏ), PTS audio = bộ đếm mẫu
  (chèn im lặng bù cho tick audio bị loại) => A/V luôn khớp.
* Lỗi mux/encoder (BrokenPipe/OSError/av.error...): writer huỷ TOÀN BỘ container+encoder và dựng lại theo
  chính sách ``min_delay_s..max_delay_s`` (backoff nhân đôi, giới hạn ``max_attempts``) trong khi thread tick vẫn chạy.
  Sau khi nối lại, dữ liệu cũ trong hàng đợi bị bỏ (live: nhảy tới hiện tại).
* Đích tệp (dry-run): phiên 0 ghi ``path``; mỗi lần kết nối lại ghi sang ``<stem>_segN<suffix>`` (không ghi đè).
* ``stream_key`` không bao giờ được log: dùng ``redact_url``.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Callable

import av
import numpy as np
from avlive_contracts.enums import BroadcastState, EngineErrorCode

from .net_relay import NetRelayClient, RelaySink

log = logging.getLogger("broadcast_engine.output")

__all__ = ["AudioConfig", "FFmpegNvencPusher", "NvencRtmpPusher", "PusherConfig", "ReconnectConfig", "VideoConfig",
           "build_video_options", "redact_url"]


# ============================================================================ cấu hình
@dataclass(frozen=True)
class VideoConfig:
    width: int = 1080
    height: int = 1920
    fps: int = 25
    bitrate_kbps: int = 4000
    gop_frames: int = 50            #: 2 s * 25 fps
    nvenc_preset: str = "p4"
    x264_preset: str = "veryfast"   #: ultrafast | superfast | veryfast ...
    threads: int = 0                #: 0 = tự động


@dataclass(frozen=True)
class AudioConfig:
    sample_rate: int = 44100
    channels: int = 2
    bitrate_kbps: int = 128


@dataclass(frozen=True)
class ReconnectConfig:
    min_delay_s: float = 3.0
    max_delay_s: float = 10.0
    max_attempts: int = 100


@dataclass
class PusherConfig:
    sink: str                       #: rtmp(s)://... (đã gồm stream key) hoặc đường dẫn tệp
    profile: str = "cpu"            #: "cpu" -> libx264 ; "gpu" -> h264_nvenc | h264_videotoolbox
    codec: str | None = None        #: tên FFmpeg encoder tường minh (None = suy từ profile)
    video: VideoConfig = field(default_factory=VideoConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    reconnect: ReconnectConfig = field(default_factory=ReconnectConfig)
    queue_frames: int = 25
    max_items: int = 250            #: trần tổng số tick trong hàng đợi (kể cả tick chỉ-có-audio) = 10 s
    open_timeout_s: float = 10.0

    @property
    def is_file(self) -> bool:
        return not re.match(r"^rtmps?://", self.sink, re.IGNORECASE)

    @property
    def resolved_codec(self) -> str:
        if self.codec:
            return self.codec
        return "h264_nvenc" if self.profile == "gpu" else "libx264"


_URL_SECRET = re.compile(r"(rtmps?://[^/\s]+/[^/\s]+/)\S+", re.IGNORECASE)


def redact_url(url: str) -> str:
    """Che stream key ở BẤT KỲ đâu trong chuỗi: ``rtmp://host/app/KEY`` -> ``rtmp://host/app/***``."""
    return _URL_SECRET.sub(r"\1***", url)


def build_video_options(profile: str, v: VideoConfig, codec: str | None = None) -> dict[str, str]:
    """Tuỳ chọn encoder theo profile/codec (hàm thuần để test). CBR: bitrate = maxrate = bufsize/1s; GOP cố định."""
    bps = v.bitrate_kbps * 1000
    gop = v.gop_frames
    resolved = codec or ("h264_nvenc" if profile == "gpu" else "libx264")
    if resolved == "h264_videotoolbox":
        return {"b": str(bps), "maxrate": str(bps), "bufsize": str(bps), "g": str(gop), "bf": "0",
                "realtime": "true", "allow_sw": "1", "prio_speed": "true"}
    if profile == "gpu" or resolved == "h264_nvenc":
        return {"preset": v.nvenc_preset, "tune": "ll", "rc": "cbr", "zerolatency": "1", "forced-idr": "1",
                "bf": "0", "g": str(gop), "b": str(bps), "maxrate": str(bps), "bufsize": str(bps),
                "rc-lookahead": "0", "gpu": "0"}
    opts = {"preset": v.x264_preset, "tune": "zerolatency", "bf": "0", "g": str(gop), "keyint_min": str(gop),
            "sc_threshold": "0", "b": str(bps), "maxrate": str(bps), "bufsize": str(bps),
            "x264-params": f"nal-hrd=cbr:force-cfr=1:keyint={gop}:min-keyint={gop}:scenecut=0"}
    if v.threads > 0:
        opts["threads"] = str(v.threads)
    return opts


def _container_format(sink: str) -> tuple[str, dict[str, str]]:
    if re.match(r"^rtmps?://", sink, re.IGNORECASE):
        return "flv", {"flvflags": "no_duration_filesize"}
    suffix = Path(sink).suffix.lower()
    if suffix == ".mp4":
        return "mp4", {"movflags": "frag_keyframe+empty_moov+default_base_moof"}
    if suffix == ".ts":
        return "mpegts", {}
    return "flv", {"flvflags": "no_duration_filesize"}


# ============================================================================ pusher
@dataclass
class _Item:
    idx: int
    slot: int | None
    pcm: np.ndarray


@dataclass
class _Session:
    container: av.container.OutputContainer
    vstream: av.video.stream.VideoStream
    astream: av.audio.stream.AudioStream
    base_idx: int | None = None
    audio_samples: int = 0
    last_video_pts_ms: float = 0.0
    sink: str = ""
    client: NetRelayClient | None = None


class FFmpegNvencPusher:
    """Xem docstring module. Vòng đời: ``start()`` -> nhiều ``push()`` -> ``stop()``."""

    def __init__(self, config: PusherConfig, *,
                 on_state: Callable[[BroadcastState, int], None] | None = None,
                 on_error: Callable[[EngineErrorCode, str, bool], None] | None = None) -> None:
        self.cfg = config
        self._on_state = on_state
        self._on_error = on_error
        self._cv = threading.Condition()
        self._items: deque[_Item] = deque()
        self._pool: list[np.ndarray] = []
        self._free: list[int] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._drain = True
        self._state = BroadcastState.IDLE
        self._reconnect_attempt = 0
        self._attempt = 0
        self._push_count = 0
        self._nvideo = 0                     # số tick đang giữ khung video trong hàng đợi
        self._fault = 0
        self._gap_samples = 0
        self._bytes: deque[tuple[int, int]] = deque()
        self._sink_used = ""
        self.encoder_dropped = 0
        self.audio_items_dropped = 0
        self.frames_encoded = 0
        self.sessions_opened = 0
        self.last_error = ""
        self._last_av_sync_ms = 0.0
        self.max_push_ms = 0.0

    # ------------------------------------------------------------------ thuộc tính công khai
    @property
    def state(self) -> BroadcastState:
        return self._state

    @property
    def reconnect_attempt(self) -> int:
        return self._reconnect_attempt

    @property
    def queue_depth(self) -> int:
        return self._nvideo

    @property
    def current_sink(self) -> str:
        return self._sink_used

    @property
    def measured_bitrate_kbps(self) -> float:
        """Bitrate mux thực đo trên cửa sổ trượt 3 s."""
        now = time.monotonic_ns()
        with self._cv:
            while self._bytes and now - self._bytes[0][0] > 3_000_000_000:
                self._bytes.popleft()
            if len(self._bytes) < 2:
                return 0.0
            span = max(1, now - self._bytes[0][0])
            total = sum(b for _, b in self._bytes)
        return total * 8 * 1e9 / span / 1000.0

    @property
    def av_sync_error_ms(self) -> float:
        """Chênh lệch PTS audio - video của dữ liệu đã mux gần nhất (ms)."""
        return self._last_av_sync_ms

    def _on_relay_ready(self) -> None:
        """Phiên đã thật sự kết nối (tệp: mở xong; mạng: relay báo READY) -> LIVE, xoá bộ đếm kết nối lại."""
        self._attempt = 0
        self._reconnect_attempt = 0
        self._set_state(BroadcastState.LIVE)

    def _set_state(self, st: BroadcastState) -> None:
        if st != self._state:
            self._state = st
            if self._on_state is not None:
                try:
                    self._on_state(st, self._reconnect_attempt)
                except Exception:  # noqa: BLE001
                    log.exception("on_state callback lỗi")

    def _report(self, code: EngineErrorCode, msg: str, fatal: bool) -> None:
        self.last_error = msg
        if self._on_error is not None:
            try:
                self._on_error(code, msg, fatal)
            except Exception:  # noqa: BLE001
                log.exception("on_error callback lỗi")

    # ------------------------------------------------------------------ vòng đời
    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("pusher đã start")
        v = self.cfg.video
        n_slots = self.cfg.queue_frames + 3
        self._pool = [np.empty((v.height, v.width, 3), dtype=np.uint8) for _ in range(n_slots)]
        # Chạm 1 byte mỗi trang 4 KB trước khi vào vòng tick để không dính page-fault lúc push()
        for buf in self._pool:
            buf.reshape(-1)[::4096] = 0
        self._free = list(range(n_slots))
        self._items.clear()
        self._nvideo = 0
        self._stop.clear()
        self._drain = True
        self._set_state(BroadcastState.STARTING)
        self._thread = threading.Thread(target=self._run, name="avlive-pusher", daemon=True)
        self._thread.start()

    def stop(self, drain: bool = True, timeout: float = 15.0) -> bool:
        """Dừng êm: xả hàng đợi (tuỳ chọn), flush encoder, ghi trailer. Trả True nếu thread đã join."""
        t = self._thread
        if t is None:
            return True
        if self._state not in (BroadcastState.FAILED, BroadcastState.STOPPED):
            self._set_state(BroadcastState.STOPPING)
        self._drain = drain
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        t.join(timeout)
        joined = not t.is_alive()
        if not joined:
            log.error("writer thread không dừng sau %.1fs", timeout)
        else:
            self._thread = None
            self._pool = []
            self._free = []
            self._items.clear()
        if self._state != BroadcastState.FAILED:
            self._set_state(BroadcastState.STOPPED)
        return joined

    # ------------------------------------------------------------------ fault injection
    def inject_fault(self, count: int = 1) -> None:
        """Lần mux kế tiếp ném BrokenPipeError (mô phỏng RTMP rớt) ``count`` lần liên tiếp."""
        with self._cv:
            self._fault += count

    simulate_broken_pipe = inject_fault

    # ------------------------------------------------------------------ push (thread tick)
    def push(self, frame_bgr: np.ndarray | None, pcm: np.ndarray, index: int | None = None) -> bool:
        """Không chặn. ``frame_bgr`` None => tick chỉ có audio. Trả False nếu pusher không nhận dữ liệu."""
        t0 = time.perf_counter()
        if self._state in (BroadcastState.FAILED, BroadcastState.STOPPED, BroadcastState.STOPPING,
                           BroadcastState.IDLE):
            return False
        slot: int | None = None
        if frame_bgr is not None:
            with self._cv:
                if self._nvideo >= self.cfg.queue_frames or not self._free:
                    # hàng đợi video đầy: bỏ khung CŨ NHẤT còn video (giữ PCM), dùng lại bộ đệm của nó
                    for it in self._items:
                        if it.slot is not None:
                            slot, it.slot = it.slot, None
                            self._nvideo -= 1
                            self.encoder_dropped += 1
                            break
                if slot is None and self._free:
                    slot = self._free.pop()
                if slot is not None:
                    self._nvideo += 1
            if slot is not None:
                np.copyto(self._pool[slot], frame_bgr)           # ngoài khoá
        item = _Item(self._push_count if index is None else index, slot, pcm.copy())
        self._push_count += 1
        with self._cv:
            self._items.append(item)
            while len(self._items) > self.cfg.max_items:        # trần 10 s: bỏ tick cũ nhất, bù im lặng audio
                old = self._items.popleft()
                if old.slot is not None:
                    self._free.append(old.slot)
                    self._nvideo -= 1
                    self.encoder_dropped += 1
                self._gap_samples += old.pcm.shape[0]
                self.audio_items_dropped += 1
            self._cv.notify()
        dt = (time.perf_counter() - t0) * 1000
        if dt > self.max_push_ms:
            self.max_push_ms = dt
        return True

    # ------------------------------------------------------------------ writer thread
    def _sink_for_session(self, k: int) -> str:
        if not self.cfg.is_file or k == 0:
            return self.cfg.sink
        p = Path(self.cfg.sink)
        return str(p.with_name(f"{p.stem}_seg{k}{p.suffix}"))

    def _open_session(self, k: int) -> _Session:
        cfg = self.cfg
        sink = self._sink_for_session(k)
        fmt, copts = _container_format(sink)
        if cfg.is_file:
            Path(sink).parent.mkdir(parents=True, exist_ok=True)
        client: NetRelayClient | None = None
        if cfg.is_file:
            container = av.open(sink, mode="w", format=fmt, container_options=copts)
        else:
            # MẠNG: KHÔNG bao giờ mở RTMP trong tiến trình này (av.open/start_encoding giữ GIL khi kết nối -> đứng
            # thread tick). FLV được mux cục bộ vào RelaySink; tiến trình con net_relay lo kết nối/ghi RTMP.
            client = NetRelayClient(sink, fmt, copts, cfg.open_timeout_s, on_ready=self._on_relay_ready)
            client.start()
            container = av.open(RelaySink(client), mode="w", format=fmt, container_options=copts)
        try:
            v = cfg.video
            codec = cfg.resolved_codec
            vs = container.add_stream(codec, rate=Fraction(v.fps, 1),
                                      options=build_video_options(cfg.profile, v, codec=codec))
            ctx = vs.codec_context
            ctx.width, ctx.height, ctx.pix_fmt = v.width, v.height, "yuv420p"
            ctx.bit_rate = v.bitrate_kbps * 1000
            ctx.gop_size = v.gop_frames
            ctx.max_b_frames = 0
            ctx.time_base = Fraction(1, v.fps)
            try:
                ctx.colorspace = av.video.reformatter.Colorspace.ITU709
            except Exception as e:  # noqa: BLE001 - metadata tuỳ chọn
                log.debug("không đặt được colorspace ITU709: %s", e)
            if v.threads > 0:
                ctx.thread_count = v.threads
            elif cfg.profile != "gpu":
                # Giới hạn số luồng libx264 trên CPU để chừa nhân cho vòng lặp phát sóng 25 FPS và bộ trộn
                ctx.thread_count = min(4, max(2, (os.cpu_count() or 4) // 2))
            a = cfg.audio
            ast = container.add_stream("aac", rate=a.sample_rate, layout="stereo" if a.channels == 2 else "mono",
                                       options={"b": str(a.bitrate_kbps * 1000)})
            ast.codec_context.bit_rate = a.bitrate_kbps * 1000
            ast.codec_context.time_base = Fraction(1, a.sample_rate)
            container.start_encoding()          # mở codec + ghi header NGAY (thuần cục bộ: tệp hoặc RelaySink)
        except BaseException:
            try:
                container.close()
            except Exception as e:  # noqa: BLE001
                log.debug("đóng container khi dọn lỗi: %s", e)
            if client is not None:
                client.close(graceful=False)
            raise
        self._sink_used = sink
        self.sessions_opened += 1
        log.info("mở phiên mux #%d -> %s (%s, %s %dx%d@%d %d kbps)", k, redact_url(sink), fmt, codec,
                 cfg.video.width, cfg.video.height, cfg.video.fps, cfg.video.bitrate_kbps)
        return _Session(container, vs, ast, sink=sink, client=client)

    def _close_session(self, s: _Session | None, flush: bool) -> None:
        if s is None:
            return
        try:
            if flush:
                for st in (s.vstream, s.astream):
                    for pkt in st.encode(None):
                        s.container.mux(pkt)
        except Exception as e:  # noqa: BLE001
            log.debug("flush encoder lỗi (bỏ qua): %s", e)
        try:
            s.container.close()
        except Exception as e:  # noqa: BLE001
            log.debug("đóng container lỗi (bỏ qua): %s", e)
        if s.client is not None:
            s.client.close(graceful=flush and s.client.ready and not s.client.dead)

    def _discard_queue(self) -> None:
        with self._cv:
            for it in self._items:
                if it.slot is not None:
                    self._free.append(it.slot)
                    self.encoder_dropped += 1
            self._items.clear()
            self._nvideo = 0
            self._gap_samples = 0

    def _run(self) -> None:
        reconnect = self.cfg.reconnect
        session_no = 0
        sess: _Session | None = None
        while not self._stop.is_set():
            try:
                sess = self._open_session(session_no)
                if self._attempt > 0:
                    self._discard_queue()               # live: bỏ dữ liệu cũ sau khi nối lại
                if sess.client is None:                 # tệp: LIVE ngay; mạng: LIVE khi relay báo READY
                    self._on_relay_ready()
                self._pump(sess)
                self._close_session(sess, flush=True)
                sess = None
                break
            except Exception as e:  # noqa: BLE001 - mọi lỗi mux/encoder đều dẫn tới dựng lại phiên
                self._close_session(sess, flush=False)
                sess = None
                self._attempt += 1
                attempt = self._attempt
                msg = f"{type(e).__name__}: {e}"
                was_live = self._state == BroadcastState.LIVE
                code = EngineErrorCode.RTMP_DISCONNECTED if was_live else EngineErrorCode.RTMP_CONNECT_FAILED
                log.warning("lỗi đẩy luồng (lần %d/%d): %s", attempt, reconnect.max_attempts, redact_url(msg))
                if attempt > reconnect.max_attempts:
                    self._report(code, f"vượt quá {reconnect.max_attempts} lần kết nối lại: {redact_url(msg)}", True)
                    self._set_state(BroadcastState.FAILED)
                    return
                self._report(code, redact_url(msg), False)
                self._reconnect_attempt = attempt
                self._set_state(BroadcastState.RECONNECTING)
                delay = min(reconnect.max_delay_s, reconnect.min_delay_s * (2 ** (attempt - 1)))
                if self._stop.wait(delay):
                    break
                session_no += 1
        self._close_session(sess, flush=False)

    def _pump(self, s: _Session) -> None:
        """Vòng writer cho một phiên: lấy item -> encode -> mux. Thoát bình thường khi stop + xả xong."""
        cfg = self.cfg
        v = cfg.video
        a = cfg.audio
        while True:
            with self._cv:
                while not self._items and not self._stop.is_set():
                    self._cv.wait(0.1)
                    if s.client is not None:
                        s.client.check()
                if s.client is not None:
                    s.client.check()
                if not self._items:
                    return                                  # stop và đã xả hết
                if self._stop.is_set() and not self._drain:
                    return
                item = self._items.popleft()
                if item.slot is not None:
                    self._nvideo -= 1
                gap, self._gap_samples = self._gap_samples, 0
                if self._fault > 0:
                    self._fault -= 1
                    if item.slot is not None:
                        self._free.append(item.slot)
                    raise BrokenPipeError(32, "Broken pipe (fault injection)")
            try:
                if s.base_idx is None:
                    s.base_idx = item.idx
                if item.slot is not None:
                    vf = av.VideoFrame.from_ndarray(self._pool[item.slot], format="bgr24")
                    with self._cv:
                        self._free.append(item.slot)        # đã sao chép sang vf -> trả bộ đệm
                    item.slot = None
                    reformat_threads = 4 if cfg.profile == "gpu" else 2
                    yuv = vf.reformat(format="yuv420p", dst_colorspace=av.video.reformatter.Colorspace.ITU709,
                                      threads=reformat_threads)
                    yuv.pts = item.idx - s.base_idx
                    yuv.time_base = Fraction(1, v.fps)
                    for pkt in s.vstream.encode(yuv):
                        self._mux(s, pkt)
                    s.last_video_pts_ms = yuv.pts * 1000.0 / v.fps
                    self.frames_encoded += 1
                if gap > 0:
                    self._encode_audio(s, np.zeros(gap, dtype=np.int16), a)
                self._encode_audio(s, item.pcm, a)
                self._last_av_sync_ms = s.audio_samples * 1000.0 / a.sample_rate - s.last_video_pts_ms - 1000.0 / v.fps
            except BaseException:
                if item.slot is not None:
                    with self._cv:
                        self._free.append(item.slot)
                    item.slot = None
                raise

    def _encode_audio(self, s: _Session, pcm: np.ndarray, a: AudioConfig) -> None:
        if a.channels == 2:
            data = np.repeat(pcm, 2).reshape(1, -1)
            layout = "stereo"
        else:
            data = pcm.reshape(1, -1)
            layout = "mono"
        af = av.AudioFrame.from_ndarray(data, format="s16", layout=layout)
        af.sample_rate = a.sample_rate
        af.pts = s.audio_samples
        af.time_base = Fraction(1, a.sample_rate)
        s.audio_samples += pcm.shape[0]
        for pkt in s.astream.encode(af):
            self._mux(s, pkt)

    def _mux(self, s: _Session, pkt: av.Packet) -> None:
        s.container.mux(pkt)
        n = pkt.size
        with self._cv:
            self._bytes.append((time.monotonic_ns(), n))


NvencRtmpPusher = FFmpegNvencPusher
