"""Relay mạng RTMP chạy ở TIẾN TRÌNH CON — để mọi thao tác mạng chặn (kết nối, handshake, ghi) không bao giờ giữ GIL
của Engine.

Vì sao cần: ``av.open(...)``/``start_encoding()`` của PyAV KHÔNG nhả GIL khi kết nối RTMP. Đã đo: kết nối tới cổng bị
từ chối giữ GIL ~5.4 s (cả thread tick đứng), và với máy chủ nhận TCP rồi im lặng thì treo vô hạn dù đặt ``timeout``.
Thiết kế:

    Engine (tiến trình chính)                                       Relay (tiến trình con, module này)
    encoder libx264/aac -> FLV muxer -> RelaySink.write(bytes) ===>  stdin: FLV  -> demux -> mux -> rtmp://...
         (không có thao tác mạng nào)  <=== stdout: HELLO/READY/ERROR/CLOSED (JSON mỗi dòng)

* Tiến trình chính chỉ ghi FLV vào hàng đợi byte có giới hạn (không chặn, tràn => BrokenPipeError => kết nối lại).
* Relay kiểm tra kết nối TCP trước rồi mở FLV đầu vào + RTMP; khi sẵn sàng nó nhảy tới keyframe mới nhất trong
  bộ đệm (không phát lại dữ liệu cũ) và rebase PTS về ~0.
* Parent gắn Win32 Job Object (KILL_ON_JOB_CLOSE) + watchdog: quá hạn ``connect_timeout_s`` hoặc huỷ => giết cả
  cây tiến trình con (kể cả tiến trình con sau venv launcher trên Windows).
* URL (chứa stream key) gửi qua stdin, KHÔNG nằm trên dòng lệnh; mọi thông điệp lỗi/log đều qua ``_redact``.
"""
from __future__ import annotations

import ctypes
import io
import json
import logging
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

log = logging.getLogger("broadcast_engine.output.relay")

_URL_SECRET = re.compile(r"(rtmps?://[^/\s]+/[^/\s]+/)\S+", re.IGNORECASE)


def _redact(s: str) -> str:
    return _URL_SECRET.sub(r"\1***", s)


# ============================================================================ Win32 Job Object
class _WinJob:
    """Bảo đảm mọi tiến trình con (kể cả tiến trình cháu sau venv python.exe launcher) bị giết sạch."""

    def __init__(self) -> None:
        self._handle: int | None = None
        if sys.platform != "win32":
            return
        try:
            import ctypes.wintypes as w

            class _BasicLimit(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD),
                ]

            class _IoCounters(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_uint64), ("WriteOperationCount", ctypes.c_uint64),
                    ("OtherOperationCount", ctypes.c_uint64), ("ReadTransferCount", ctypes.c_uint64),
                    ("WriteTransferCount", ctypes.c_uint64), ("OtherTransferCount", ctypes.c_uint64),
                ]

            class _ExtLimit(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _BasicLimit), ("IoInfo", _IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
            k32.CreateJobObjectW.restype = w.HANDLE
            k32.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
            k32.SetInformationJobObject.restype = w.BOOL
            k32.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
            k32.AssignProcessToJobObject.restype = w.BOOL
            k32.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
            k32.TerminateJobObject.restype = w.BOOL
            k32.CloseHandle.argtypes = [w.HANDLE]
            k32.CloseHandle.restype = w.BOOL
            self._k32 = k32
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = _ExtLimit()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                k32.CloseHandle(job)
                return
            self._handle = int(job)
        except Exception:  # noqa: BLE001
            self._handle = None

    def assign(self, proc: subprocess.Popen[bytes]) -> None:
        if sys.platform != "win32" or self._handle is None:
            return
        try:
            proc_handle = getattr(proc, "_handle", None)
            if proc_handle is not None:
                self._k32.AssignProcessToJobObject(self._handle, int(proc_handle))
        except Exception:  # noqa: BLE001
            log.debug("không gắn được JobObject cho relay", exc_info=True)

    def terminate_and_close(self) -> None:
        h, self._handle = self._handle, None
        if h is None or sys.platform != "win32":
            return
        try:
            self._k32.TerminateJobObject(h, 1)
        except Exception:  # noqa: BLE001
            log.debug("TerminateJobObject lỗi", exc_info=True)
        finally:
            self._k32.CloseHandle(h)


# ============================================================================ PHÍA CHA
class NetRelayClient:
    """Quản lý tiến trình relay + 3 thread phụ (sender/stdout/stderr). Mọi hàm công khai không chặn quá ngắn."""

    MAX_QUEUED_BYTES = 8 * 1024 * 1024        # ~16 s ở 4 Mbps; tràn => coi là relay kẹt

    def __init__(self, url: str, fmt: str, container_options: dict[str, str], connect_timeout_s: float,
                 on_ready: Callable[[], None] | None = None) -> None:
        self._url = url
        self._fmt = fmt
        self._copts = container_options
        self._connect_timeout = connect_timeout_s
        self._on_ready = on_ready
        self._proc: subprocess.Popen[bytes] | None = None
        self._job: _WinJob | None = None
        self._real_pid: int | None = None
        self._cv = threading.Condition()
        self._chunks: deque[bytes] = deque()
        self._queued = 0
        self._closing = False
        self._dead = False
        self._ready = False
        self._error = ""
        self._t_start = 0.0
        self._threads: list[threading.Thread] = []
        self.bytes_sent = 0

    # ------------------------------------------------------------------ trạng thái
    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def dead(self) -> bool:
        return self._dead

    @property
    def error(self) -> str:
        return self._error

    # ------------------------------------------------------------------ vòng đời
    def start(self) -> None:
        pkg_parent = str(Path(__file__).resolve().parents[2])
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([pkg_parent, *([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])])
        env["PYTHONUNBUFFERED"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        self._job = _WinJob()
        popen_kw: dict[str, object] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": env,
            "bufsize": 0,
        }
        if sys.platform == "win32":
            popen_kw["creationflags"] = flags
        else:
            popen_kw["start_new_session"] = True
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "broadcast_engine.output.relay_child"], **popen_kw)  # type: ignore[call-overload]
        self._job.assign(self._proc)
        init = json.dumps({"url": self._url, "format": self._fmt, "container_options": self._copts,
                           "connect_timeout_s": self._connect_timeout}).encode("utf-8") + b"\n"
        self._chunks.append(init)
        self._queued += len(init)
        self._t_start = time.monotonic()
        for name, target in (("sender", self._sender_loop), ("stdout", self._stdout_loop), ("stderr", self._stderr_loop)):
            t = threading.Thread(target=target, name=f"avlive-relay-{name}", daemon=True)
            t.start()
            self._threads.append(t)

    def send(self, data: bytes) -> None:
        """Không chặn: xếp byte FLV vào hàng đợi. Ném BrokenPipeError nếu relay chết/kẹt."""
        with self._cv:
            if self._dead:
                raise BrokenPipeError(f"relay đã dừng: {self._error or 'tiến trình con thoát'}")
            if self._queued + len(data) > self.MAX_QUEUED_BYTES:
                raise BrokenPipeError("relay kẹt: hàng đợi byte đầy (mạng quá chậm hoặc máy chủ không nhận)")
            self._chunks.append(data)
            self._queued += len(data)
            self._cv.notify()

    def check(self) -> None:
        """Gọi định kỳ từ writer thread: phát hiện relay chết hoặc quá hạn kết nối (rồi giết nó)."""
        if self._dead:
            raise BrokenPipeError(f"relay đã dừng: {self._error or 'tiến trình con thoát'}")
        if not self._ready and time.monotonic() - self._t_start > self._connect_timeout + 1.0:
            self._error = f"quá hạn kết nối {self._connect_timeout:.0f}s"
            self.kill()
            raise TimeoutError(self._error)

    def close(self, graceful: bool = True, timeout: float = 5.0) -> None:
        """Đóng êm (EOF stdin -> relay đóng RTMP) hoặc giết ngay; luôn join các thread phụ."""
        p = self._proc
        if p is None:
            if self._job is not None:
                self._job.terminate_and_close()
                self._job = None
            return
        if graceful and not self._dead and self._ready:      # chưa kết nối xong: không có gì để đóng êm -> kill ngay
            with self._cv:
                self._closing = True
                self._cv.notify_all()
            end = time.monotonic() + timeout
            try:
                p.wait(max(0.1, end - time.monotonic()))
            except subprocess.TimeoutExpired:
                log.warning("relay không thoát êm sau %.1fs -> kill", timeout)
        self.kill()
        try:
            p.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            log.debug("relay process chưa wait được sau kill")
        for t in self._threads:
            t.join(3.0)
            if t.is_alive():
                log.error("thread %s của relay không dừng", t.name)
        self._threads.clear()
        self._proc = None

    def kill(self) -> None:
        p = self._proc
        with self._cv:
            self._dead = True
            self._closing = True
            self._cv.notify_all()
        if self._job is not None:
            self._job.terminate_and_close()
            self._job = None
        if p is None:
            return
        if sys.platform != "win32":
            try:
                pgid = os.getpgid(p.pid)
                os.killpg(pgid, signal.SIGKILL)
            except (OSError, ValueError):
                log.debug("killpg bỏ qua (đã thoát)")
        if self._real_pid:                       # dự phòng nếu JobObject không gắn được
            try:
                os.kill(self._real_pid, signal.SIGTERM)
            except (OSError, ValueError):
                log.debug("kill _real_pid bỏ qua (đã thoát)")
        try:
            p.kill()
        except OSError:
            log.debug("p.kill bỏ qua (đã thoát)")
        if p.stdin is not None:
            try:
                p.stdin.close()
            except (OSError, ValueError):
                log.debug("đóng stdin relay trong khi đang ghi")

    # ------------------------------------------------------------------ thread phụ
    def _sender_loop(self) -> None:
        p = self._proc
        assert p is not None and p.stdin is not None
        try:
            while True:
                with self._cv:
                    while not self._chunks and not self._closing:
                        self._cv.wait(0.2)
                    if self._dead or not self._chunks:
                        break
                    data = self._chunks.popleft()
                    self._queued -= len(data)
                p.stdin.write(data)             # có thể chặn (pipe đầy) — chỉ chặn thread này
                self.bytes_sent += len(data)
            if not self._dead:
                try:
                    p.stdin.close()             # EOF => relay đóng kết nối
                except (OSError, ValueError):
                    log.debug("đóng stdin cuối sender lỗi")
        except (OSError, ValueError) as e:
            with self._cv:
                self._dead = True
                if not self._error:
                    self._error = f"ghi vào relay lỗi: {type(e).__name__}"
                self._cv.notify_all()

    def _stdout_loop(self) -> None:
        p = self._proc
        assert p is not None and p.stdout is not None
        try:
            for raw in iter(p.stdout.readline, b""):
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                ev = msg.get("event")
                if ev == "HELLO":
                    self._real_pid = int(msg.get("pid", 0)) or None
                elif ev == "READY":
                    self._ready = True
                    if self._on_ready is not None:
                        try:
                            self._on_ready()
                        except Exception:  # noqa: BLE001
                            log.exception("on_ready lỗi")
                elif ev == "ERROR":
                    self._error = _redact(str(msg.get("message", "lỗi không rõ")))
        except (OSError, ValueError) as e:
            log.debug("stdout relay dừng: %s", e)
        finally:
            with self._cv:
                if not self._closing and not self._error:
                    self._error = "relay thoát đột ngột"
                self._dead = True
                self._cv.notify_all()

    def _stderr_loop(self) -> None:
        p = self._proc
        assert p is not None and p.stderr is not None
        try:
            for raw in iter(p.stderr.readline, b""):
                line = _redact(raw.decode("utf-8", "replace").rstrip())
                if line:
                    log.warning("relay: %s", line)
        except (OSError, ValueError) as e:
            log.debug("stderr relay dừng: %s", e)


class RelaySink(io.RawIOBase):
    """File-like ghi-chỉ cho PyAV: mọi byte FLV đi vào ``NetRelayClient.send`` (không chặn)."""

    def __init__(self, client: NetRelayClient) -> None:
        super().__init__()
        self._client = client

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def readable(self) -> bool:
        return False

    def write(self, b: bytes | bytearray | memoryview) -> int:  # type: ignore[override]
        data = bytes(b)
        self._client.send(data)
        return len(data)


# ============================================================================ PHÍA CON
class _StdinReader:
    """File-like đọc cho PyAV: ``read1`` trả ngay phần đang có (không đợi đủ n byte)."""

    def __init__(self, buf) -> None:  # type: ignore[no-untyped-def]
        self._b = buf

    def read(self, n: int = -1) -> bytes:
        return self._b.read1(n if n and n > 0 else 65536)


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def child_main() -> int:
    _emit({"event": "HELLO", "pid": os.getpid()})   # in NGAY trước import av để cha biết pid thật sớm nhất
    import av

    av.logging.set_level(av.logging.ERROR)
    stdin = sys.stdin.buffer
    init = json.loads(stdin.readline())
    url, fmt = init["url"], init["format"]
    copts = init.get("container_options") or {}
    ctimeout = float(init.get("connect_timeout_s", 10.0))
    out = None
    try:
        inp = av.open(_StdinReader(stdin), mode="r", format="flv",
                      options={"probesize": "65536", "analyzeduration": "300000", "fflags": "nobuffer"})
        pkts: queue.Queue = queue.Queue(maxsize=4000)
        ready = threading.Event()
        eof = threading.Event()
        err: list[str] = []

        def reader() -> None:
            try:
                for p in inp.demux():
                    if p.dts is None or p.size == 0:
                        continue
                    while True:
                        try:
                            pkts.put(p, timeout=0.2)
                            break
                        except queue.Full:
                            if not ready.is_set():          # chưa kết nối: bỏ gói cũ nhất (không phát lại dữ liệu cũ)
                                try:
                                    pkts.get_nowait()
                                except queue.Empty:
                                    log.debug("hàng đợi gói trống khi xả")
            except Exception as e:  # noqa: BLE001
                err.append(f"{type(e).__name__}: {e}")
            finally:
                eof.set()

        rt = threading.Thread(target=reader, name="relay-reader", daemon=True)
        rt.start()

        out = av.open(url, mode="w", format=fmt, container_options=copts, timeout=(ctimeout, ctimeout))
        smap = {s.index: out.add_stream_from_template(s) for s in inp.streams if s.type in ("video", "audio")}
        out.start_encoding()                        # handshake RTMP (chặn ở đây, không ảnh hưởng Engine)
        ready.set()
        _emit({"event": "READY"})

        # nhảy tới keyframe video MỚI NHẤT trong bộ đệm; rebase PTS về ~0
        backlog: list = []
        while True:
            try:
                backlog.append(pkts.get_nowait())
            except queue.Empty:
                break
        start_i = 0
        for i, p in enumerate(backlog):
            if p.stream.type == "video" and p.is_keyframe:
                start_i = i
        base_t: float | None = None
        offs: dict[int, int] = {}

        def handle(p) -> None:  # type: ignore[no-untyped-def]
            nonlocal base_t
            if base_t is None:
                if not (p.stream.type == "video" and p.is_keyframe):
                    return
                base_t = float(p.dts * p.time_base)
            idx = p.stream.index
            if idx not in offs:
                offs[idx] = int(base_t / p.time_base)
            if p.stream.type == "audio" and float(p.dts * p.time_base) < base_t - 0.05:
                return
            p.dts -= offs[idx]
            if p.pts is not None:
                p.pts -= offs[idx]
            p.stream = smap[idx]
            out.mux(p)

        for p in backlog[start_i:]:
            handle(p)
        while True:
            try:
                p = pkts.get(timeout=0.2)
            except queue.Empty:
                if eof.is_set() and pkts.empty():
                    break
                continue
            handle(p)
        if err and "End of file" not in err[0]:
            log.debug("demux kết thúc: %s", err[0])
        out.close()
        out = None
        _emit({"event": "CLOSED"})
        return 0
    except Exception as e:  # noqa: BLE001
        _emit({"event": "ERROR", "message": f"{type(e).__name__}: {e}"})
        return 1
    finally:
        if out is not None:
            try:
                out.close()
            except Exception as e:  # noqa: BLE001
                log.debug("đóng out trong finally lỗi: %s", e)


if __name__ == "__main__":
    raise SystemExit(child_main())
