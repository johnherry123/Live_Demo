"""Điểm vào: ``python -m broadcast_engine --host 127.0.0.1 --port 0 [--profile auto|cpu|gpu] ...``

stdout: ĐÚNG MỘT dòng JSON ``{"event":"ENGINE_LISTENING",...}`` (flush). Mọi log -> stderr. Thoát mã 0 khi SHUTDOWN.
Token xác thực lấy từ biến môi trường ``AVLIVE_AUTH_TOKEN`` (>= 32 ký tự), không bao giờ từ dòng lệnh.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
from pathlib import Path

from .engine import BroadcastEngine, EngineConfig
from .ipc.controller import BroadcastEngineIpcController
from .output.profile import resolve_profile

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="broadcast_engine", description="AI Live Commerce — Broadcast Engine (Process B)")
    p.add_argument("--host", default="127.0.0.1", help="chỉ chấp nhận loopback")
    p.add_argument("--port", type=int, default=0, help="0 = cổng động")
    p.add_argument("--profile", choices=("auto", "cpu", "gpu"), default="auto",
                   help="auto: thăm dò NVENC thật, không có -> cpu (libx264)")
    p.add_argument("--lipsync", choices=("auto", "baseline"), default="auto",
                   help="chỉ có 'baseline' (clip, KHÔNG lip-sync thần kinh) trong môi trường này")
    p.add_argument("--tts", choices=("auto", "synthetic", "vieneu"), default="auto")
    p.add_argument("--dry-run-sink", default=None, metavar="PATH",
                   help="ghi ra tệp .flv/.mp4/.ts cục bộ, BỎ QUA rtmp_url/stream_key (không đụng mạng)")
    p.add_argument("--assets-root", default=None, type=Path)
    p.add_argument("--background", default=None, help="ảnh nền shop (tuỳ chọn)")
    p.add_argument("--cpu-scale", type=float, default=1.0,
                   help="(chỉ để dự phòng CPU) dựng+mã hoá ở tỉ lệ này, vd 0.5 = 540x960. Mặc định 1.0 = 1080x1920 đúng hợp đồng")
    p.add_argument("--x264-preset", default="superfast", choices=("ultrafast", "superfast", "veryfast", "faster", "fast"))
    p.add_argument("--x264-threads", type=int, default=0)
    p.add_argument("--preview-every", type=int, default=1, help="ghi preview mỗi N khung")
    p.add_argument("--skip-avpkg-hash", action="store_true", help="CHỈ DEV: bỏ kiểm tra sha256 của .avpkg")
    p.add_argument("--metrics-file", default=None, help="ghi số đo chi tiết (JSON) mỗi giây — dùng cho benchmark")
    p.add_argument("--log-level", default="INFO")
    return p


async def _amain(engine: BroadcastEngine, controller: BroadcastEngineIpcController, profile_name: str,
                 host: str) -> int:
    port = await controller.start()
    engine.start()
    assert controller.shutdown_event is not None
    loop = asyncio.get_running_loop()

    def _request_stop(*_: object) -> None:
        loop.call_soon_threadsafe(controller.shutdown_event.set)  # type: ignore[union-attr]

    for sig in (signal.SIGINT, getattr(signal, "SIGBREAK", signal.SIGINT)):
        try:
            signal.signal(sig, _request_stop)
        except (ValueError, OSError) as e:
            log.debug("không gắn được handler cho signal %s: %s", sig, e)
    line = json.dumps({"event": "ENGINE_LISTENING", "host": host, "port": port, "profile": profile_name,
                       "pid": os.getpid()}, separators=(",", ":"))
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    await controller.shutdown_event.wait()
    leftovers = await controller.stop()
    if leftovers:
        logging.getLogger("broadcast_engine").error("thread không join được khi tắt: %s", leftovers)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("broadcast_engine")
    if args.host not in _LOOPBACK:
        log.error("--host phải là loopback (127.0.0.1/localhost/::1), nhận %r", args.host)
        return 2
    token = os.environ.get("AVLIVE_AUTH_TOKEN", "")
    if len(token) < 32:
        log.error("thiếu biến môi trường AVLIVE_AUTH_TOKEN (>= 32 ký tự)")
        return 2
    if not 0.25 <= args.cpu_scale <= 1.0:
        log.error("--cpu-scale phải trong [0.25, 1.0]")
        return 2
    if args.cpu_scale != 1.0:
        log.warning("--cpu-scale=%.2f: luồng ra %dx%d KHÔNG còn đúng hợp đồng 1080x1920 (chỉ dùng khi CPU không đủ)",
                    args.cpu_scale, int(1080 * args.cpu_scale), int(1920 * args.cpu_scale))

    profile = resolve_profile(args.profile)
    log.info("profile=%s codec=%s nvenc_available=%s (%s)", profile.name, profile.codec, profile.nvenc_available,
             profile.reason)
    cfg = EngineConfig(profile=profile, lipsync_mode=args.lipsync, dry_run_sink=args.dry_run_sink,
                       assets_root=args.assets_root, cpu_scale=args.cpu_scale, tts_prefer=args.tts,
                       x264_preset=args.x264_preset, x264_threads=args.x264_threads,
                       preview_every=args.preview_every, verify_avpkg=not args.skip_avpkg_hash,
                       background=args.background)
    engine = BroadcastEngine(cfg)
    controller = BroadcastEngineIpcController(engine, token, host=args.host, port=args.port,
                                              metrics_file=args.metrics_file)
    if engine.is_test_voice:
        log.warning("TTS đang là SyntheticTts — giọng TEST, KHÔNG phải lời nói thật")
    try:
        return asyncio.run(_amain(engine, controller, profile.name, args.host))
    except KeyboardInterrupt:
        engine.shutdown(1000)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
