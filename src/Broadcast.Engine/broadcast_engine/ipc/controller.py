"""BroadcastEngineIpcController — WebSocket server (asyncio, 127.0.0.1) cho Control Plane.

* Khung đầu tiên PHẢI là HANDSHAKE; ``auth_token`` so sánh hằng-thời-gian (``hmac.compare_digest``).
* Mọi lệnh đều được ACK (OK|REJECTED) theo ``msg_id`` và lặp lại ``trace_id``. Khung hỏng -> ENGINE_ERROR
  PROTOCOL_ERROR (không fatal), không bao giờ làm sập server.
* Lệnh nặng (LOAD_AVATAR, PRECACHE_AUDIO, START/STOP_BROADCAST, SET_BGM, MIC_TAKEOVER) chạy ở executor và được
  tuần tự hoá bằng ``asyncio.Lock`` (đúng thứ tự đến); lệnh nhẹ + PING xử lý ngay nên không nghẽn.
* Sự kiện từ các thread (tick/pusher/TTS) đi qua ``loop.call_soon_threadsafe`` vào hàng đợi gửi có giới hạn;
  một sender task duy nhất ghi socket nên thứ tự ACK/sự kiện được giữ.
* Stream key/auth token KHÔNG bao giờ vào log (chỉ log qua ``ipc.redact``).
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from avlive_contracts import ipc
from avlive_contracts.enums import AckStatus, EngineErrorCode
from pydantic import ValidationError
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from .. import __version__
from ..audio.dual_queue import SpeechEvent
from ..engine import BroadcastEngine, EngineCommandError, EngineStateSnapshot

log = logging.getLogger("broadcast_engine.ipc")

_HANDSHAKE_TIMEOUT_S = 10.0
_HEAVY = (ipc.LoadAvatar, ipc.PrecacheAudio, ipc.StartBroadcast, ipc.StopBroadcast, ipc.SetBgm, ipc.MicTakeover)


class BroadcastEngineIpcController:
    def __init__(self, engine: BroadcastEngine, auth_token: str, *, host: str = "127.0.0.1", port: int = 0,
                 stats_interval_s: float = 1.0, metrics_file: str | None = None) -> None:
        if len(auth_token) < 32:
            raise ValueError("auth_token phải có tối thiểu 32 ký tự")
        self.engine = engine
        self._token = auth_token.encode("utf-8")
        self._host = host
        self._port = port
        self._stats_interval = stats_interval_s
        self._metrics_file = Path(metrics_file) if metrics_file else None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: Server | None = None
        self._outbox: asyncio.Queue[str] | None = None
        self._client: ServerConnection | None = None
        self._authed = False
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="avlive-cmd")
        self._heavy_lock: asyncio.Lock | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._stats_task: asyncio.Task[None] | None = None
        self.shutdown_event: asyncio.Event | None = None
        self._shutdown_grace_ms = 5000
        self.port = 0
        self.protocol_errors = 0
        engine.set_callbacks(self.on_engine_state, self.on_speech, self.on_engine_error)

    # ------------------------------------------------------------------ vòng đời
    async def start(self) -> int:
        self._loop = asyncio.get_running_loop()
        self._heavy_lock = asyncio.Lock()
        self.shutdown_event = asyncio.Event()
        self._server = await serve(self._handler, self._host, self._port, max_size=8 * 1024 * 1024,
                                   compression=None)
        self.port = self._server.sockets[0].getsockname()[1]
        self._stats_task = asyncio.create_task(self._stats_loop(), name="avlive-stats")
        return self.port

    async def stop(self) -> list[str]:
        """Đóng server, dọn task, tắt engine (join mọi thread). Trả danh sách thread không join được."""
        for _ in range(40):                                    # cho sender xả ACK/sự kiện còn lại
            if self._outbox is None or self._outbox.empty():
                break
            await asyncio.sleep(0.05)
        if self._stats_task is not None:
            self._stats_task.cancel()
        for t in list(self._tasks):
            t.cancel()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        assert self._loop is not None
        leftovers = await self._loop.run_in_executor(self._pool, self.engine.shutdown, self._shutdown_grace_ms)
        self._pool.shutdown(wait=True, cancel_futures=True)
        return leftovers

    # ------------------------------------------------------------------ phát sự kiện (thread-safe)
    def emit(self, msg: Any, *, droppable: bool = False) -> None:
        text = ipc.dump_message(msg)
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._enqueue, text, droppable)
        except RuntimeError as e:  # loop đã đóng
            log.debug("bỏ qua emit vì event loop đã đóng: %s", e)

    def _enqueue(self, text: str, droppable: bool) -> None:
        q = self._outbox
        if q is None or not self._authed:
            return
        try:
            q.put_nowait(text)
        except asyncio.QueueFull:
            if not droppable:
                log.error("hàng đợi gửi đầy; bỏ sự kiện quan trọng")

    def on_engine_state(self, snap: EngineStateSnapshot) -> None:
        self.emit(ipc.EngineState(broadcast_state=snap.broadcast_state, avatar_state=snap.avatar_state,
                                  loaded_avatar_id=snap.loaded_avatar_id, engine=snap.engine,
                                  reconnect_attempt=snap.reconnect_attempt))

    def on_speech(self, ev: SpeechEvent) -> None:
        self.emit(ipc.SpeechProgress(source=ev.source, phase=ev.phase, sentence_id=ev.sentence_id,
                                     pin_index=ev.pin_index, latency_ms=ev.latency_ms, trace_id=ev.trace_id))

    def on_engine_error(self, code: EngineErrorCode, message: str, fatal: bool) -> None:
        self.emit(ipc.EngineError(code=code, message=message, fatal=fatal))

    # ------------------------------------------------------------------ vòng thống kê
    async def _stats_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self._stats_interval)
                st = self.engine.snapshot_stats()
                if self._metrics_file is not None:
                    self._write_metrics(st)
                if not self._authed:
                    continue
                ttfa = st["tts_ttfa_ms"]
                self.emit(ipc.EngineStats(
                    uptime_s=int(st["uptime_s"] or 0), fps_actual=float(st["fps_actual"] or 0.0),
                    frame_drift_ms_p99=float(st["frame_drift_ms_p99"] or 0.0),
                    frames_dropped=int(st["frames_dropped"] or 0),
                    base_queue_depth=int(st["base_queue_depth"] or 0),
                    interrupt_queue_depth=int(st["interrupt_queue_depth"] or 0),
                    nvenc_bitrate_kbps=float(st["nvenc_bitrate_kbps"] or 0.0),
                    tts_ttfa_ms=int(ttfa) if ttfa is not None else None,
                    av_sync_error_ms=float(st["av_sync_error_ms"]) if st["av_sync_error_ms"] is not None else None),
                    droppable=True)
        except asyncio.CancelledError:
            raise

    def _write_metrics(self, st: dict[str, Any]) -> None:
        assert self._metrics_file is not None
        try:
            data = {"ts": time.time(), **self.engine.detailed_metrics(), "stats": st}
            tmp = self._metrics_file.with_suffix(self._metrics_file.suffix + ".tmp")
            tmp.write_text(json.dumps(data, default=str), encoding="utf-8")
            os.replace(tmp, self._metrics_file)
        except OSError:
            log.debug("không ghi được metrics file", exc_info=True)

    # ------------------------------------------------------------------ kết nối
    async def _handler(self, ws: ServerConnection) -> None:
        if self._client is not None:
            await self._send_direct(ws, ipc.EngineError(code=EngineErrorCode.PROTOCOL_ERROR, fatal=True,
                                                        message="đã có một client điều khiển Engine"))
            await ws.close(1008, "busy")
            return
        self._client = ws
        self._outbox = asyncio.Queue(maxsize=2000)
        self._authed = False
        sender: asyncio.Task[None] | None = None
        try:
            if not await self._do_handshake(ws):
                return
            sender = asyncio.create_task(self._sender(ws, self._outbox), name="avlive-sender")
            self._authed = True
            self.on_engine_state(self.engine.snapshot_state())
            await self._command_loop(ws)
        except ConnectionClosed:
            log.info("client ngắt kết nối")
        finally:
            if sender is not None:
                await self._flush_outbox(self._outbox)      # ACK của SHUTDOWN/lệnh cuối phải tới client trước khi đóng
            self._authed = False
            if sender is not None:
                sender.cancel()
            self._client = None
            self._outbox = None

    @staticmethod
    async def _flush_outbox(q: asyncio.Queue[str] | None, timeout: float = 3.0) -> None:
        if q is None:
            return
        await asyncio.sleep(0)                               # cho các call_soon_threadsafe đang chờ chạy
        await asyncio.sleep(0)
        try:
            await asyncio.wait_for(q.join(), timeout)
        except (asyncio.TimeoutError, ConnectionClosed) as e:
            log.debug("xả outbox kết thúc: %s", e)

    async def _sender(self, ws: ServerConnection, q: asyncio.Queue[str]) -> None:
        try:
            while True:
                text = await q.get()
                try:
                    await ws.send(text)
                finally:
                    q.task_done()
        except (asyncio.CancelledError, ConnectionClosed):
            return

    @staticmethod
    async def _send_direct(ws: ServerConnection, msg: Any) -> None:
        try:
            await ws.send(ipc.dump_message(msg))
        except ConnectionClosed as e:
            log.debug("không gửi được vì socket đã đóng: %s", e)

    async def _do_handshake(self, ws: ServerConnection) -> bool:
        deadline = time.monotonic() + _HANDSHAKE_TIMEOUT_S
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                await self._send_direct(ws, ipc.EngineError(code=EngineErrorCode.PROTOCOL_ERROR, fatal=True,
                                                            message="quá hạn chờ HANDSHAKE"))
                await ws.close(1008, "handshake timeout")
                return False
            try:
                raw = await asyncio.wait_for(ws.recv(), remaining)
            except asyncio.TimeoutError:
                continue
            cmd = await self._parse(ws, raw)
            if cmd is None:
                continue                                     # đã báo PROTOCOL_ERROR; tiếp tục chờ
            if not isinstance(cmd, ipc.Handshake):
                await self._send_direct(ws, ipc.EngineError(
                    code=EngineErrorCode.PROTOCOL_ERROR, fatal=True, related_msg_id=cmd.msg_id,
                    message="khung đầu tiên phải là HANDSHAKE"))
                await self._send_direct(ws, ipc.Ack(ack_msg_id=cmd.msg_id, trace_id=cmd.trace_id,
                                                    status=AckStatus.REJECTED, error_code=EngineErrorCode.PROTOCOL_ERROR,
                                                    detail="HANDSHAKE chưa hoàn tất"))
                await ws.close(1008, "handshake required")
                return False
            if not hmac.compare_digest(cmd.auth_token.encode("utf-8"), self._token):
                log.warning("HANDSHAKE sai token từ %s", ws.remote_address)
                await self._send_direct(ws, ipc.EngineError(code=EngineErrorCode.AUTH_FAILED, fatal=True,
                                                            related_msg_id=cmd.msg_id, message="auth_token không hợp lệ"))
                await self._send_direct(ws, ipc.Ack(ack_msg_id=cmd.msg_id, trace_id=cmd.trace_id,
                                                    status=AckStatus.REJECTED, error_code=EngineErrorCode.AUTH_FAILED))
                await ws.close(1008, "auth failed")
                return False
            assert self._loop is not None
            try:
                shm = await self._loop.run_in_executor(self._pool, self.engine.attach_session, cmd.shopee_uid,
                                                       cmd.data_root)
            except Exception as e:  # noqa: BLE001
                log.exception("attach_session lỗi")
                await self._send_direct(ws, ipc.Ack(ack_msg_id=cmd.msg_id, trace_id=cmd.trace_id,
                                                    status=AckStatus.REJECTED, error_code=EngineErrorCode.INTERNAL,
                                                    detail=f"{type(e).__name__}: {e}"))
                await ws.close(1011, "internal")
                return False
            prof = self.engine.cfg.profile
            await self._send_direct(ws, ipc.HandshakeOk(
                trace_id=cmd.trace_id, engine_version=__version__, gpu_name=self.engine.gpu_name,
                nvenc_available=prof.nvenc_available, available_engines=self.engine.available_engines,
                preview_shm_name=shm))
            await self._send_direct(ws, ipc.Ack(ack_msg_id=cmd.msg_id, trace_id=cmd.trace_id, status=AckStatus.OK))
            log.info("HANDSHAKE OK (shop=%s, profile=%s, %s)", cmd.shopee_uid, prof.name, self.engine.gpu_name)
            return True

    async def _parse(self, ws: ServerConnection, raw: str | bytes) -> Any | None:
        """Parse bằng avlive_contracts; lỗi -> ENGINE_ERROR PROTOCOL_ERROR (+ ACK REJECTED nếu đọc được msg_id)."""
        try:
            if isinstance(raw, bytes):
                raise ValueError("khung nhị phân không được hỗ trợ (chỉ TEXT JSON)")
            return ipc.parse_command(raw)
        except (ValidationError, ValueError, TypeError) as e:
            self.protocol_errors += 1
            msg_id, trace_id = self._extract_ids(raw)
            detail = _short_error(e)
            log.warning("khung IPC không hợp lệ: %s", detail)
            await self._reply(ws, ipc.EngineError(code=EngineErrorCode.PROTOCOL_ERROR, fatal=False, message=detail,
                                                  related_msg_id=msg_id, trace_id=trace_id))
            if msg_id is not None:
                await self._reply(ws, ipc.Ack(ack_msg_id=msg_id, trace_id=trace_id, status=AckStatus.REJECTED,
                                              error_code=EngineErrorCode.PROTOCOL_ERROR, detail=detail))
            return None

    async def _reply(self, ws: ServerConnection, msg: Any) -> None:
        if self._authed:
            self._enqueue(ipc.dump_message(msg), False)
        else:
            await self._send_direct(ws, msg)
    @staticmethod
    def _extract_ids(raw: str | bytes) -> tuple[str | None, str | None]:
        """Lấy msg_id/trace_id hợp lệ (nếu có) từ khung hỏng để vẫn ACK REJECTED đúng msg_id."""
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError):
            return None, None
        if not isinstance(obj, dict):
            return None, None
        m, t = obj.get("msg_id"), obj.get("trace_id")
        msg_id = m if isinstance(m, str) and re.match(ipc.UUID_PATTERN, m) else None
        trace_id = t if isinstance(t, str) and re.match(r"^[A-Za-z0-9_\-]{1,64}$", t) else None
        return msg_id, trace_id
    # ------------------------------------------------------------------ vòng lệnh
    async def _command_loop(self, ws: ServerConnection) -> None:
        async for raw in ws:
            received_ns = time.perf_counter_ns()
            cmd = await self._parse(ws, raw)
            if cmd is None:
                continue
            if isinstance(cmd, _HEAVY):
                t = asyncio.create_task(self._run_heavy(cmd, received_ns))
                self._tasks.add(t)
                t.add_done_callback(self._tasks.discard)
            else:
                await self._run_light(cmd, received_ns)
            if isinstance(cmd, ipc.Shutdown):
                return

    def _ack(self, cmd: Any, status: AckStatus = AckStatus.OK, code: EngineErrorCode | None = None,
             detail: str | None = None) -> None:
        self.emit(ipc.Ack(ack_msg_id=cmd.msg_id, trace_id=cmd.trace_id, status=status, error_code=code,
                          detail=detail))

    async def _run_light(self, cmd: Any, received_ns: int) -> None:
        assert self._loop is not None
        try:
            detail: str | None = None
            if isinstance(cmd, ipc.Ping):
                self.emit(ipc.Pong(ping_msg_id=cmd.msg_id, trace_id=cmd.trace_id))
            elif isinstance(cmd, ipc.Handshake):
                self._ack(cmd, AckStatus.REJECTED, EngineErrorCode.INVALID_STATE, "HANDSHAKE đã hoàn tất")
                return
            elif isinstance(cmd, ipc.SetBaseScript):
                n = self.engine.set_base_script(cmd)
                detail = f"{n} câu"
            elif isinstance(cmd, ipc.EnqueueInterruptSpeech):
                detail = self.engine.enqueue_interrupt(cmd, received_ns)
            elif isinstance(cmd, ipc.DirectorWhisper):
                self.engine.director_whisper(cmd, received_ns)
            elif isinstance(cmd, ipc.UpdateScene):
                await self._loop.run_in_executor(self._pool, self.engine.update_scene, cmd.scene_overlay)
            elif isinstance(cmd, ipc.Shutdown):
                self._shutdown_grace_ms = cmd.grace_ms
                self._ack(cmd)
                assert self.shutdown_event is not None
                self.shutdown_event.set()
                return
            else:  # pragma: no cover - mọi lệnh đã được liệt kê
                self._ack(cmd, AckStatus.REJECTED, EngineErrorCode.PROTOCOL_ERROR, "lệnh không hỗ trợ")
                return
            self._ack(cmd, detail=detail)
        except EngineCommandError as e:
            self._ack(cmd, AckStatus.REJECTED, e.code, e.message)
        except Exception as e:  # noqa: BLE001 - không để lệnh lỗi làm sập vòng
            log.exception("lệnh %s lỗi", type(cmd).__name__)
            self._ack(cmd, AckStatus.REJECTED, EngineErrorCode.INTERNAL, f"{type(e).__name__}: {e}")

    async def _run_heavy(self, cmd: Any, received_ns: int) -> None:
        assert self._loop is not None and self._heavy_lock is not None
        loop = self._loop
        async with self._heavy_lock:
            try:
                detail: str | None = None
                if isinstance(cmd, ipc.LoadAvatar):
                    await loop.run_in_executor(self._pool, self.engine.load_avatar, cmd.avpkg_path, cmd.engine,
                                               cmd.expected_bound_shop_id)
                elif isinstance(cmd, ipc.PrecacheAudio):
                    # ACK OK trước (đã nhận việc), kết quả theo từng lô qua PRECACHE_RESULT
                    self._ack(cmd)

                    def on_batch(done: int, total: int, last: bool, results: list[ipc.PrecacheResultItem]) -> None:
                        self.emit(ipc.PrecacheResult(trace_id=cmd.trace_id, done_count=done, total_count=total,
                                                     batch_done=last, results=results))

                    await loop.run_in_executor(self._pool, self.engine.precache, cmd.cache_dir, cmd.items,
                                               cmd.overwrite, on_batch)
                    return
                elif isinstance(cmd, ipc.StartBroadcast):
                    shown = await loop.run_in_executor(self._pool, self.engine.start_broadcast, cmd)
                    detail = f"sink={shown}"
                elif isinstance(cmd, ipc.StopBroadcast):
                    ok = await loop.run_in_executor(self._pool, self.engine.stop_broadcast, 15.0)
                    if not ok:
                        self._ack(cmd, AckStatus.REJECTED, EngineErrorCode.INTERNAL, "writer thread không dừng kịp")
                        return
                elif isinstance(cmd, ipc.SetBgm):
                    await loop.run_in_executor(self._pool, self.engine.set_bgm, cmd.path, cmd.gain_db)
                elif isinstance(cmd, ipc.MicTakeover):
                    await loop.run_in_executor(self._pool, self.engine.set_mic, cmd.enabled, cmd.input_device_id)
                self._ack(cmd, detail=detail)
            except EngineCommandError as e:
                self._ack(cmd, AckStatus.REJECTED, e.code, e.message)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.exception("lệnh %s lỗi", type(cmd).__name__)
                self._ack(cmd, AckStatus.REJECTED, EngineErrorCode.INTERNAL, f"{type(e).__name__}: {e}")


def _short_error(e: Exception) -> str:
    s = " ".join(str(e).split())
    return s[:300]
