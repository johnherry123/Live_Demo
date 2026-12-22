"""Chọn profile mã hoá: ``cpu`` (libx264) hay ``gpu`` (h264_nvenc trên Windows/Linux hoặc h264_videotoolbox trên macOS)."""
from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from fractions import Fraction

import av

log = logging.getLogger("broadcast_engine.output")


@dataclass(frozen=True, slots=True)
class EncoderProfile:
    name: str            #: "cpu" | "gpu"
    codec: str           #: "libx264" | "h264_nvenc" | "h264_videotoolbox"
    nvenc_available: bool
    reason: str          #: giải thích quyết định (log / chẩn đoán)


def _probe_codec(codec_name: str, options: dict[str, str] | None = None) -> tuple[bool, str]:
    if codec_name not in av.codecs_available:
        return False, f"FFmpeg build không có encoder {codec_name}"
    ctx = None
    try:
        ctx = av.CodecContext.create(codec_name, "w")
        ctx.width = 256
        ctx.height = 256
        ctx.pix_fmt = "yuv420p"
        ctx.time_base = Fraction(1, 25)
        ctx.framerate = Fraction(25, 1)
        if options:
            ctx.options = options
        ctx.open()
        frame = av.VideoFrame(256, 256, "yuv420p")
        frame.pts = 0
        ctx.encode(frame)
        ctx.encode(None)
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"
    finally:
        del ctx


def probe_nvenc() -> tuple[bool, str]:
    """Thử mở encoder h264_nvenc cho khung nhỏ 256x256 và mã hoá 1 khung. (True,'') nếu chạy được."""
    return _probe_codec("h264_nvenc", {"preset": "p1"})


def probe_videotoolbox() -> tuple[bool, str]:
    """Thử mở Apple VideoToolbox (h264_videotoolbox) trên macOS. (True,'') nếu chạy được."""
    if sys.platform != "darwin":
        return False, "Chỉ khả dụng trên macOS"
    return _probe_codec("h264_videotoolbox", {"realtime": "true"})


def resolve_profile(requested: str) -> EncoderProfile:
    requested = requested.lower()
    if requested not in ("auto", "cpu", "gpu"):
        raise ValueError(f"--profile không hợp lệ: {requested}")
    if requested == "cpu":
        return EncoderProfile("cpu", "libx264", False, "ép CPU theo --profile cpu (chưa thăm dò GPU)")

    if sys.platform == "darwin":
        vt_ok, vt_why = probe_videotoolbox()
        if requested == "gpu":
            return EncoderProfile("gpu", "h264_videotoolbox" if vt_ok else "libx264", False,
                                  "ép phần cứng VideoToolbox trên macOS" if vt_ok else f"VideoToolbox lỗi: {vt_why}")
        if vt_ok:
            return EncoderProfile("gpu", "h264_videotoolbox", False, "auto: mở h264_videotoolbox (Apple Hardware) thành công")
        log.info("auto: VideoToolbox không khả dụng (%s) -> profile cpu", vt_why)
        return EncoderProfile("cpu", "libx264", False, f"auto: VideoToolbox không khả dụng ({vt_why})")

    ok, why = probe_nvenc()
    if requested == "gpu":
        # ép GPU: giữ nguyên profile gpu; START_BROADCAST sẽ bị REJECTED(NVENC_UNAVAILABLE) nếu ok=False
        return EncoderProfile("gpu", "h264_nvenc", ok, "ép GPU theo --profile gpu" + ("" if ok else f"; NVENC lỗi: {why}"))
    if ok:
        return EncoderProfile("gpu", "h264_nvenc", True, "auto: mở NVENC thành công")
    log.info("auto: NVENC không khả dụng (%s) -> profile cpu", why)
    return EncoderProfile("cpu", "libx264", False, f"auto: NVENC không khả dụng ({why})")
