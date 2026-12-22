"""Benchmark Engine thật: khởi chạy ``python -m broadcast_engine`` (profile cpu, dry-run sink), nạp avatar, phát kịch bản
base + ngắt định kỳ >= N giây, rồi in/ghi JSON số đo.

    .venv\\Scripts\\python tools\\engine_benchmark.py --duration 25 [--cpu-scale 0.5] [--x264-preset ultrafast]

Số đo lấy từ: ENGINE_STATS qua IPC (fps_actual, drift p99, frames_dropped), tệp metrics của Engine (--metrics-file: compositor ms,
độ trễ nhịp p50/p99, hàng đợi encoder, encoder_dropped) và psutil (CPU% của tiến trình Engine).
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
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
ENGINE_DIR = ROOT / "src" / "Broadcast.Engine"
sys.path.insert(0, str(ENGINE_DIR))
sys.path.insert(0, str(Path(__file__).parent))

from avlive_contracts import ipc  # noqa: E402
from avlive_contracts.enums import AvatarState, EngineType, InterruptPriority, PrecacheKind  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

from engine_make_avpkg import build_from_video  # noqa: E402

SHOP = "shopee_vn_882910"
TOKEN = "bench-" + "k3Jf9QxL0pW2vZb7NaTe5RyUc8HdMg1S"
DEFAULT_VIDEO = ROOT / "assets" / "video" / "_synthetic_test" / "idle" / "idle_listening_pingpong_25fps.mp4"

SCRIPT = [
    "Chào cả nhà, em giới thiệu mã số ba áo polo basic nè.",
    "Chất cotton co giãn bốn chiều, mặc cả ngày không bí.",
    "Giá chỉ năm trăm chín mươi chín cành, miễn phí vận chuyển luôn nha.",
    "Cả nhà thả tim để em lên mã liền cho nóng nha.",
    "Còn đúng năm chiếc thôi, ai nhanh tay thì chốt đơn ngay nhé.",
    "Size từ ét tới ba ích lờ đều còn đủ, cả nhà yên tâm nha.",
]
QUESTIONS = [
    "Dạ anh Minh cao 1m75 nặng 72kg mặc size XL là chuẩn đẹp luôn nha, mã này còn 5 chiếc giá 599.000đ.",
    "Dạ chị ơi mã này vải cotton mát lắm, freeship toàn quốc, nhận hàng mới thanh toán nha chị.",
    "Dạ size M cho bạn cao 1m65 nặng 55kg là vừa đẹp ạ, bạn chốt đơn giúp em nhé.",
]


async def drive(port: int, data_root: Path, avpkg: Path, duration: float, bitrate: int) -> dict:
    stats_samples: list[dict] = []
    speech: list[dict] = []
    async with connect(f"ws://127.0.0.1:{port}", max_size=None) as ws:
        frames: list[dict] = []

        async def reader() -> None:
            async for raw in ws:
                f = json.loads(raw)
                frames.append(f)
                if f.get("event") == "ENGINE_STATS":
                    stats_samples.append(f)
                elif f.get("event") == "SPEECH_PROGRESS":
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

        await ws.send(ipc.dump_message(ipc.Handshake(client_name="bench", client_version="1", auth_token=TOKEN,
                                                     shop_profile_id=1, shopee_uid=SHOP, data_root=str(data_root))))
        t0 = time.monotonic()
        while not any(f.get("event") == "HANDSHAKE_OK" for f in frames):
            await asyncio.sleep(0.01)
        hs = next(f for f in frames if f.get("event") == "HANDSHAKE_OK")
        t = time.monotonic()
        ack = await call(ipc.LoadAvatar(avpkg_path=str(avpkg), engine=EngineType.ULTRALIGHT_ONNX, expected_bound_shop_id=SHOP))
        assert ack["status"] == "OK", ack
        load_s = time.monotonic() - t
        items = [ipc.PrecacheItem(kind=PrecacheKind.SCRIPT, ref_id=str(i), text_normalized=s) for i, s in enumerate(SCRIPT)]
        items.append(ipc.PrecacheItem(kind=PrecacheKind.FILLER, ref_id="filler_check_size_01",
                                      text_normalized="Dạ anh chị đợi em một nhịp em lên mã này liền nha!"))
        await call(ipc.PrecacheAudio(cache_dir="pcm_cache", items=items, overwrite=False))
        await call(ipc.SetBaseScript(pin_index=3, loop=True, replace_existing=True, sentences=[
            ipc.BaseSentence(sentence_id=f"s{i}", text_normalized=s, est_duration_ms=4000) for i, s in enumerate(SCRIPT)]))
        start = ipc.StartBroadcast(
            rtmp_url="rtmp://never-contacted.invalid/live", stream_key="bench_stream_key_not_used",
            video=ipc.VideoSettings(width=1080, height=1920, fps=25, bitrate_kbps=bitrate, gop_seconds=2, nvenc_preset="p4"),
            audio=ipc.AudioSettings(sample_rate_hz=44100, bitrate_kbps=128, channels=2),
            bgm=ipc.BgmSettings(path=None, gain_db=-26),
            reconnect=ipc.ReconnectPolicy(min_delay_s=1, max_delay_s=3, max_attempts=5))
        ack = await call(start)
        assert ack["status"] == "OK", ack
        t_live = time.monotonic()

        proc = None
        cpu_samples: list[float] = []
        pid = int(os.environ.get("BENCH_ENGINE_PID", "0"))
        if pid:
            proc = psutil.Process(pid)
            proc.cpu_percent(None)
        next_q = t_live + 3.0
        qi = 0
        irq_sent: list[float] = []
        while time.monotonic() - t_live < duration:
            await asyncio.sleep(1.0)
            if proc is not None:
                cpu_samples.append(proc.cpu_percent(None))
            if time.monotonic() >= next_q:
                prio = InterruptPriority.P0 if qi % 2 == 0 else InterruptPriority.P1
                await ws.send(ipc.dump_message(ipc.EnqueueInterruptSpeech(
                    trace_id=f"bench_{qi:04d}", priority=prio, filler_wav_id="filler_check_size_01",
                    tts_text_normalized=QUESTIONS[qi % len(QUESTIONS)], avatar_state=AvatarState.SPEAKING_NORMAL,
                    scene_overlay=ipc.SceneOverlay(show_size_chart=False, price_badge_text="599.000đ",
                                                   highlight_viewer="@anh_minh_89", active_pin_index=3))))
                irq_sent.append(time.monotonic())
                qi += 1
                next_q += 6.0
        elapsed = time.monotonic() - t_live
        await call(ipc.StopBroadcast(reason="bench_done"), 60)
        await call(ipc.Shutdown(grace_ms=5000))
        await asyncio.sleep(0.3)
        rt.cancel()
    return {"stats": stats_samples, "speech": speech, "cpu": cpu_samples, "elapsed_s": elapsed, "avatar_load_s": load_s,
            "handshake": hs, "interrupts_sent": len(irq_sent)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=25.0, help="giây phát sóng (>= 20)")
    ap.add_argument("--video", type=Path, default=DEFAULT_VIDEO)
    ap.add_argument("--frames", type=int, default=60)
    ap.add_argument("--bitrate", type=int, default=4000)
    ap.add_argument("--x264-preset", default="veryfast")
    ap.add_argument("--cpu-scale", type=float, default=1.0)
    ap.add_argument("--out", type=Path, default=ROOT / "tools" / "engine_benchmark_result.json")
    a = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="avlive_bench_"))
    data_root = work / "data"
    data_root.mkdir()
    sink = work / "bench_out.flv"
    metrics = work / "metrics.json"
    print(f"[bench] thư mục tạm {work}", file=sys.stderr)
    avpkg = work / "bench.avpkg"
    t = time.monotonic()
    build_from_video(a.video, avpkg, SHOP, a.frames)
    print(f"[bench] dựng avpkg {a.frames} khung/state trong {time.monotonic() - t:.1f}s", file=sys.stderr)

    env = dict(os.environ, AVLIVE_AUTH_TOKEN=TOKEN, PYTHONPATH=str(ENGINE_DIR))
    cmd = [sys.executable, "-m", "broadcast_engine", "--host", "127.0.0.1", "--port", "0", "--profile", "cpu",
           "--lipsync", "baseline", "--tts", "synthetic", "--dry-run-sink", str(sink), "--x264-preset", a.x264_preset,
           "--cpu-scale", str(a.cpu_scale), "--metrics-file", str(metrics)]
    err_path = work / "engine_stderr.log"
    with err_path.open("wb") as errf:
        proc = subprocess.Popen(cmd, cwd=ENGINE_DIR, env=env, stdout=subprocess.PIPE, stderr=errf)
        try:
            line = proc.stdout.readline()          # type: ignore[union-attr]
            info = json.loads(line)
            assert info["event"] == "ENGINE_LISTENING", info
            os.environ["BENCH_ENGINE_PID"] = str(info["pid"])
            snaps: list[dict] = []

            async def run() -> dict:
                async def sampler() -> None:
                    while True:
                        await asyncio.sleep(1.0)
                        try:
                            snaps.append(json.loads(metrics.read_text(encoding="utf-8")))
                        except (OSError, ValueError):
                            await asyncio.sleep(0)
                st = asyncio.create_task(sampler())
                try:
                    return await drive(info["port"], data_root, avpkg, a.duration, a.bitrate)
                finally:
                    st.cancel()

            res = asyncio.run(run())
            rc = proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()

    stats = [s for s in res["stats"] if s["uptime_s"] >= 0][3:]       # bỏ vài giây khởi động
    live = [s for s in snaps if s.get("pusher_state") == "LIVE"][2:] or snaps
    last = live[-1] if live else {}
    fps = [s["fps_actual"] for s in stats if s["fps_actual"] > 0]
    out_info = {}
    try:
        import av
        with av.open(str(sink)) as c:
            v = c.streams.video[0]
            out_info = {"codec": v.codec_context.name, "size": f"{v.width}x{v.height}", "fps": float(v.average_rate),
                        "duration_s": round(float(c.duration) / 1e6, 2), "file_mb": round(sink.stat().st_size / 1e6, 2)}
    except Exception as e:  # noqa: BLE001
        out_info = {"error": str(e)}
    sp = res["speech"]
    latencies = [f["latency_ms"] for f in sp if f.get("latency_ms") is not None and f["source"] == "FILLER" and f["phase"] == "STARTED"]
    result = {
        "profile": info["profile"], "engine_pid": info["pid"], "cpu_scale": a.cpu_scale, "x264_preset": a.x264_preset,
        "broadcast_seconds": round(res["elapsed_s"], 1), "engine_exit_code": rc,
        "sustained_fps_mean": round(statistics.mean(fps), 3) if fps else None,
        "sustained_fps_min": round(min(fps), 3) if fps else None,
        "frame_lateness_p50_ms": round(statistics.median([s["lateness_p50_ms"] for s in live]), 4) if live else None,
        "frame_lateness_p99_ms_median_of_windows": round(statistics.median([s["lateness_p99_ms"] for s in live]), 3) if live else None,
        "frame_lateness_p99_ms_worst_window": round(max(s["lateness_p99_ms"] for s in live), 3) if live else None,
        "frame_lateness_max_ms": round(max(s["lateness_max_ms"] for s in live), 3) if live else None,
        "frames_skipped_by_pacer": last.get("frames_skipped"),
        "frames_dropped_reported": stats[-1]["frames_dropped"] if stats else None,
        "encoder_dropped": last.get("encoder_dropped"),
        "compositor_median_ms": round(statistics.median([s["compositor_median_ms"] for s in live]), 3) if live else None,
        "compositor_p99_ms_worst_window": round(max(s["compositor_p99_ms"] for s in live), 3) if live else None,
        "encoder_queue_depth_mean": round(statistics.mean([s["encoder_queue_depth"] for s in live]), 2) if live else None,
        "encoder_queue_depth_max": max(s["encoder_queue_depth"] for s in live) if live else None,
        "max_tick_work_ms": round(last.get("max_tick_work_ms", 0), 2),
        "measured_bitrate_kbps_mean": round(statistics.mean([s["measured_bitrate_kbps"] for s in live]), 0) if live else None,
        "av_sync_error_ms_last": last.get("av_sync_error_ms"),
        "tts_ttfa_ms_last": last.get("tts_ttfa_ms"),
        "process_cpu_percent_mean": round(statistics.mean(res["cpu"][2:]), 1) if len(res["cpu"]) > 2 else None,
        "process_cpu_percent_max": round(max(res["cpu"]), 1) if res["cpu"] else None,
        "logical_cpus": psutil.cpu_count(),
        "interrupts_sent": res["interrupts_sent"],
        "filler_latency_ms_samples": latencies,
        "avatar_load_s": round(res["avatar_load_s"], 2),
        "output_file": out_info,
        "gpu_name": res["handshake"].get("gpu_name"),
    }
    a.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    try:
        import shutil
        shutil.rmtree(work, ignore_errors=True)
    except OSError as e:
        print(f"[bench] dọn thư mục tạm bỏ qua: {e}", file=sys.stderr)
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
