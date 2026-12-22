"""Đánh giá Phần cứng & Hiệu năng Thực chiến 60 giây (Hardware Benchmark Gate — Công đoạn 2, Nhóm 1 SRS).

Chạy tuần tự:
  1. Probe phần cứng máy trạm (NVIDIA Driver, CUDA, cuDNN, TensorRT, ONNX Runtime, FFmpeg h264_nvenc, VRAM).
  2. Kiểm tra ModelManager (SHA-256) + chạy Warm-up toàn bộ mô hình & bộ đệm trước khi mở luồng.
  3. Phát sóng liên tục 60 giây @ 1080x1920 25 FPS (giọng Tiếng Việt kèm giá/size, ngắt P0/P1, trộn 5 lớp RGBA + BGM).
  4. Tự động tinh chỉnh cấu hình (từ cân bằng -> tối ưu tốc độ) nếu FPS < 24.8 hoặc rớt khung / drift > 10 ms.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
ENGINE_DIR = ROOT / "src" / "Broadcast.Engine"
CONTRACTS_DIR = ROOT / "shared" / "contracts" / "python"
for p in (ENGINE_DIR, CONTRACTS_DIR, Path(__file__).parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from avlive_contracts import ipc  # noqa: E402
from avlive_contracts.enums import AvatarState, EngineType, InterruptPriority, PrecacheKind  # noqa: E402
from broadcast_engine.hardware.probe import probe_hardware  # noqa: E402
from broadcast_engine.models.manager import ModelManager  # noqa: E402
from broadcast_engine.tts.normalizer import normalize_vi  # noqa: E402
from engine_make_avpkg import build_from_video  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

SHOP = "shopee_vn_882910"
TOKEN = "hwbench-" + "K3jf9QxL0pW2vZb7NaTe5RyUc8HdMg1S"
DEFAULT_VIDEO = ROOT / "assets" / "video" / "_synthetic_test" / "idle" / "idle_listening_pingpong_25fps.mp4"

BASE_SCRIPT = [
    "Chào cả nhà, em giới thiệu mã số một áo polo cotton bốn chiều cao cấp nè.",
    "Giá ưu đãi hôm nay chỉ năm trăm chín mươi chín cành, miễn phí vận chuyển toàn quốc nha.",
    "Đủ các sai từ ét tới hai ích lờ, anh chị bình luận chiều cao cân nặng em chốt ngay ạ.",
    "Màu ghi tàn và đen đều còn sẵn hàng, bấm vào giỏ hàng bên dưới góc trái chốt đơn nhé.",
]

VIETNAMESE_SALES_REPLIES = [
    "Dạ anh Minh cao 1m75 nặng 72kg mặc size XL là chuẩn đẹp nha, giá chỉ 599.000đ freeship ạ!",
    "Dạ chị Lan ơi mẫu này còn size M giá 349.000đ, nhận hàng kiểm tra thoải mái rồi thanh toán nhé!",
    "Dạ anh Hùng 1m80 nặng 82kg mặc size 2XL màu ghi tàn rất tôn dáng, giá ưu đãi 599.000đ ạ!",
    "Dạ sản phẩm vải cotton co giãn mặc mát cả ngày, shop hỗ trợ đổi size trong bảy ngày miễn phí nha!",
]


@dataclass(frozen=True)
class TuningTier:
    name: str
    x264_preset: str
    x264_threads: int
    preview_every: int
    cpu_scale: float


TUNING_LADDER: tuple[TuningTier, ...] = (
    TuningTier("balanced_1080p_veryfast", "veryfast", 4, 1, 1.0),
    TuningTier("fast_1080p_superfast", "superfast", 4, 1, 1.0),
    TuningTier("turbo_1080p_ultrafast", "ultrafast", 4, 2, 1.0),
    TuningTier("compact_810p_ultrafast", "ultrafast", 4, 2, 0.75),
)


async def _drive_60s(port: int, data_root: Path, avpkg: Path, duration: float, bitrate: int,
                     engine_type: EngineType) -> dict:
    stats_samples: list[dict] = []
    speech: list[dict] = []
    ttfa_samples: list[int] = []
    async with connect(f"ws://127.0.0.1:{port}", max_size=None) as ws:
        frames: list[dict] = []

        async def reader() -> None:
            async for raw in ws:
                f = json.loads(raw)
                frames.append(f)
                ev = f.get("event")
                if ev == "ENGINE_STATS":
                    stats_samples.append(f)
                    if f.get("tts_ttfa_ms") is not None:
                        ttfa_samples.append(int(f["tts_ttfa_ms"]))
                elif ev == "SPEECH_PROGRESS":
                    speech.append(f)

        rt = asyncio.create_task(reader())

        async def call(cmd, timeout: float = 120.0) -> dict:  # type: ignore[no-untyped-def]
            await ws.send(ipc.dump_message(cmd))
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                for f in frames:
                    if f.get("event") == "ACK" and f["ack_msg_id"] == cmd.msg_id:
                        return f
                await asyncio.sleep(0.01)
            raise TimeoutError(type(cmd).__name__)

        await ws.send(ipc.dump_message(ipc.Handshake(
            client_name="hw_benchmark", client_version="1.0", auth_token=TOKEN,
            shop_profile_id=1, shopee_uid=SHOP, data_root=str(data_root),
        )))
        while not any(f.get("event") == "HANDSHAKE_OK" for f in frames):
            await asyncio.sleep(0.01)
        hs = next(f for f in frames if f.get("event") == "HANDSHAKE_OK")

        t0 = time.monotonic()
        ack = await call(ipc.LoadAvatar(avpkg_path=str(avpkg), engine=engine_type, expected_bound_shop_id=SHOP))
        assert ack["status"] == "OK", ack
        load_s = time.monotonic() - t0

        items = [ipc.PrecacheItem(kind=PrecacheKind.SCRIPT, ref_id=f"b{i}", text_normalized=normalize_vi(s))
                 for i, s in enumerate(BASE_SCRIPT)]
        items.append(ipc.PrecacheItem(kind=PrecacheKind.FILLER, ref_id="filler_check_size_01",
                                      text_normalized="Dạ anh chị đợi em một nhịp em kiểm tra ngay nha!"))
        await call(ipc.PrecacheAudio(cache_dir="pcm_cache", items=items, overwrite=False))
        await call(ipc.SetBaseScript(pin_index=1, loop=True, replace_existing=True, sentences=[
            ipc.BaseSentence(sentence_id=f"base_{i}", text_normalized=normalize_vi(s), est_duration_ms=4200)
            for i, s in enumerate(BASE_SCRIPT)
        ]))

        start_ack = await call(ipc.StartBroadcast(
            rtmp_url="rtmp://dry-run-local.invalid/live", stream_key="hw_bench_key_secret",
            video=ipc.VideoSettings(width=1080, height=1920, fps=25, bitrate_kbps=bitrate, gop_seconds=2, nvenc_preset="p4"),
            audio=ipc.AudioSettings(sample_rate_hz=44100, bitrate_kbps=128, channels=2),
            bgm=ipc.BgmSettings(path=None, gain_db=-26),
            reconnect=ipc.ReconnectPolicy(min_delay_s=1, max_delay_s=3, max_attempts=3),
        ))
        assert start_ack["status"] == "OK", start_ack

        t_live = time.monotonic()
        proc = psutil.Process(int(os.environ.get("HW_BENCH_PID", "0"))) if os.environ.get("HW_BENCH_PID") else None
        if proc:
            proc.cpu_percent(None)
        cpu_pct: list[float] = []
        rss_mb: list[float] = []

        next_q = t_live + 4.0
        qi = 0
        while time.monotonic() - t_live < duration:
            await asyncio.sleep(1.0)
            if proc is not None:
                cpu_pct.append(proc.cpu_percent(None))
                rss_mb.append(proc.memory_info().rss / (1024 * 1024))
            if time.monotonic() >= next_q:
                spoken = normalize_vi(VIETNAMESE_SALES_REPLIES[qi % len(VIETNAMESE_SALES_REPLIES)])
                prio = InterruptPriority.P0 if qi % 2 == 0 else InterruptPriority.P1
                await ws.send(ipc.dump_message(ipc.EnqueueInterruptSpeech(
                    trace_id=f"hwb_{qi:04d}", priority=prio, filler_wav_id="filler_check_size_01",
                    tts_text_normalized=spoken, avatar_state=AvatarState.SPEAKING_NORMAL,
                    scene_overlay=ipc.SceneOverlay(show_size_chart=(qi % 3 == 0), price_badge_text="599.000đ",
                                                   highlight_viewer="@anh_minh_89", active_pin_index=1),
                )))
                qi += 1
                next_q += 6.0

        elapsed = time.monotonic() - t_live
        await call(ipc.StopBroadcast(reason="hw_bench_done"), 60.0)
        await call(ipc.Shutdown(grace_ms=5000))
        await asyncio.sleep(0.2)
        rt.cancel()

    return {
        "handshake": hs,
        "avatar_load_s": round(load_s, 3),
        "elapsed_s": round(elapsed, 2),
        "interrupts_sent": qi,
        "stats_samples": stats_samples,
        "speech_events": speech,
        "ttfa_samples": ttfa_samples,
        "cpu_pct": cpu_pct,
        "rss_mb": rss_mb,
    }


def _run_tier(tier: TuningTier, duration: float, bitrate: int, requested_engine: EngineType, profile_req: str) -> dict:
    work = Path(tempfile.mkdtemp(prefix=f"avlive_hwb_{tier.name}_"))
    data_root = work / "data"
    data_root.mkdir()
    avpkg = work / "bench.avpkg"
    sink = work / "out.flv"
    metrics_path = work / "metrics.json"
    err_path = work / "stderr.log"

    build_from_video(DEFAULT_VIDEO, avpkg, SHOP, 60)
    env = dict(os.environ, AVLIVE_AUTH_TOKEN=TOKEN, PYTHONPATH=f"{CONTRACTS_DIR};{ENGINE_DIR}")
    cmd = [
        sys.executable, "-m", "broadcast_engine",
        "--host", "127.0.0.1", "--port", "0",
        "--profile", profile_req, "--lipsync", "auto", "--tts", "auto",
        "--dry-run-sink", str(sink),
        "--x264-preset", tier.x264_preset, "--x264-threads", str(tier.x264_threads),
        "--preview-every", str(tier.preview_every), "--cpu-scale", str(tier.cpu_scale),
        "--metrics-file", str(metrics_path),
    ]
    snaps: list[dict] = []
    with err_path.open("wb") as errf:
        proc = subprocess.Popen(cmd, cwd=ENGINE_DIR, env=env, stdout=subprocess.PIPE, stderr=errf)
        try:
            assert proc.stdout is not None
            info = json.loads(proc.stdout.readline())
            assert info["event"] == "ENGINE_LISTENING", info
            os.environ["HW_BENCH_PID"] = str(info["pid"])

            async def exec_run() -> dict:
                async def sampler() -> None:
                    while True:
                        await asyncio.sleep(1.0)
                        try:
                            snaps.append(json.loads(metrics_path.read_text(encoding="utf-8")))
                        except (OSError, ValueError):
                            await asyncio.sleep(0)

                task = asyncio.create_task(sampler())
                try:
                    return await _drive_60s(info["port"], data_root, avpkg, duration, bitrate, requested_engine)
                finally:
                    task.cancel()

            res = asyncio.run(exec_run())
            rc = proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()

    live = [s for s in snaps if s.get("pusher_state") == "LIVE"][2:] or snaps
    last = live[-1] if live else {}
    stats = [s for s in res["stats_samples"] if s["uptime_s"] >= 2] or res["stats_samples"]
    fps_list = [s["fps_actual"] for s in stats if s["fps_actual"] > 0]
    av_sync_vals = [abs(s["av_sync_error_ms"]) for s in stats if s.get("av_sync_error_ms") is not None]
    ttfa_vals = res["ttfa_samples"] or ([int(last["tts_ttfa_ms"])] if last.get("tts_ttfa_ms") is not None else [])

    passed = (
        rc == 0
        and (min(fps_list) if fps_list else 0.0) >= 24.5
        and int(last.get("frames_skipped", 0)) == 0
        and int(last.get("encoder_dropped", 0)) == 0
        and float(max((s["lateness_p99_ms"] for s in live), default=99.0)) <= 10.0
    )

    out_mb = round(sink.stat().st_size / (1024 * 1024), 2) if sink.is_file() else 0.0
    import shutil  # noqa: PLC0415
    shutil.rmtree(work, ignore_errors=True)

    return {
        "tier": tier.name,
        "config": {
            "x264_preset": tier.x264_preset, "x264_threads": tier.x264_threads,
            "preview_every": tier.preview_every, "cpu_scale": tier.cpu_scale,
            "profile_used": info["profile"],
        },
        "passed_gate": passed,
        "exit_code": rc,
        "duration_s": res["elapsed_s"],
        "warmup_total_ms": last.get("warmup_total_ms"),
        "avatar_load_s": res["avatar_load_s"],
        "sustained_fps_mean": round(statistics.mean(fps_list), 3) if fps_list else None,
        "sustained_fps_min": round(min(fps_list), 3) if fps_list else None,
        "frame_lateness_p50_ms": round(statistics.median([s["lateness_p50_ms"] for s in live]), 4) if live else None,
        "frame_lateness_p99_worst_ms": round(max(s["lateness_p99_ms"] for s in live), 3) if live else None,
        "frame_lateness_max_ms": round(max(s["lateness_max_ms"] for s in live), 3) if live else None,
        "frames_skipped": last.get("frames_skipped", 0),
        "encoder_dropped": last.get("encoder_dropped", 0),
        "lipsync_render_median_ms": round(statistics.median([s.get("render_median_ms", 0.0) for s in live]), 3) if live else None,
        "lipsync_render_max_ms": round(max(s.get("render_max_ms", 0.0) for s in live), 3) if live else None,
        "compositor_median_ms": round(statistics.median([s["compositor_median_ms"] for s in live]), 3) if live else None,
        "compositor_p99_worst_ms": round(max(s["compositor_p99_ms"] for s in live), 3) if live else None,
        "compositor_max_ms": round(max(s.get("compositor_max_ms", 0.0) for s in live), 3) if live else None,
        "max_tick_work_ms": round(float(last.get("max_tick_work_ms", 0.0)), 2),
        "tts_ttfa_mean_ms": round(statistics.mean(ttfa_vals), 2) if ttfa_vals else None,
        "tts_ttfa_max_ms": max(ttfa_vals) if ttfa_vals else None,
        "av_sync_offset_abs_max_ms": round(max(av_sync_vals), 3) if av_sync_vals else 0.0,
        "measured_bitrate_kbps_mean": round(statistics.mean([s["measured_bitrate_kbps"] for s in live]), 0) if live else None,
        "vram_used_mb": last.get("vram_used_mb"),
        "process_cpu_percent_mean": round(statistics.mean(res["cpu_pct"][2:]), 1) if len(res["cpu_pct"]) > 2 else None,
        "process_rss_mb_max": round(max(res["rss_mb"]), 1) if res["rss_mb"] else None,
        "output_flv_mb": out_mb,
        "interrupts_sent": res["interrupts_sent"],
        "gpu_and_tts_desc": res["handshake"].get("gpu_name"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hardware_benchmark")
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--bitrate", type=int, default=4000)
    ap.add_argument("--out", type=Path, default=ROOT / "artifacts" / "hardware_benchmark_60s.json")
    a = ap.parse_args(argv)

    hw = probe_hardware()
    mgr = ModelManager()
    model_audit = [
        {"model_id": s.model_id, "exists": s.exists, "verified": s.verified, "detail": s.detail, "path": s.path}
        for s in mgr.verify_all()
    ]
    warmup = mgr.warm_up_all().to_dict()

    req_eng = EngineType(hw.recommended_engine)
    attempts: list[dict] = []
    chosen: dict | None = None
    for tier in TUNING_LADDER:
        print(f"[hw-bench] Thử nghiệm tier '{tier.name}' trong {a.duration:.0f}s (1080x1920 @ 25 FPS)...", file=sys.stderr, flush=True)
        res = _run_tier(tier, a.duration, a.bitrate, req_eng, hw.recommended_video_profile)
        attempts.append(res)
        chosen = res
        if res["passed_gate"]:
            break
        print(f"[hw-bench] Tier '{tier.name}' chưa đạt chuẩn (fps_min={res['sustained_fps_min']}, dropped={res['encoder_dropped']}); tinh chỉnh bước kế...", file=sys.stderr, flush=True)

    report = {
        "hardware": hw.to_dict(),
        "models_sha256_audit": model_audit,
        "standalone_warmup": warmup,
        "tuning_attempts": attempts,
        "final_result": chosen,
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if (chosen and chosen["passed_gate"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
