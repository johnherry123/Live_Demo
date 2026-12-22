"""Hậu xử lý video nền I2V thành vòng lặp IDLE_LISTENING chuẩn 25 FPS (SRS FR-S1.2.2 + FR-S1.3.3).

  1. Chuẩn hoá: bỏ âm thanh, scale 1080x1920, fps=25 (dùng ffmpeg CLI nếu có, mặc định dùng PyAV tích hợp sẵn).
  2. Static Mask: ghi đè LẠI pixel sản phẩm thật (lõi mask) lên MỌI frame => chữ/logo bao bì không bao giờ biến dạng.
  3. Nối vòng lặp Ping-Pong 0..N-1..1 (không lặp frame biên) và xuất MP4 xem thử + báo cáo.

    python tools/postprocess_idle_loop.py --video assets/video/idle_listening_raw.mp4 \
        --reference assets/composites/host_with_product_1080x1920.png \
        --mask assets/composites/host_with_product_1080x1920_product_mask.png --out-dir assets/video/idle
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import av
import numpy as np
from PIL import Image


def extract_frames(video: Path, dest: Path) -> int:
    exe = shutil.which("ffmpeg")
    if exe:
        subprocess.run([exe, "-v", "error", "-y", "-i", str(video), "-an",
                        "-vf", "scale=1080:1920:flags=lanczos,fps=25", str(dest / "f_%05d.png")], check=True)
        return len(list(dest.glob("f_*.png")))

    # Fallback thuần PyAV (không cần cài ffmpeg CLI trên macOS/Windows)
    count = 0
    with av.open(str(video)) as c:
        stream = c.streams.video[0]
        src_fps = float(stream.average_rate or 25)
        step_t = 1.0 / 25.0
        next_t = 0.0
        for idx, fr in enumerate(c.decode(stream)):
            t = float(fr.pts * fr.time_base) if fr.pts is not None and fr.time_base is not None else (idx / max(1.0, src_fps))
            if count > 0 and t + 1e-4 < next_t:
                continue
            img = Image.fromarray(fr.to_ndarray(format="rgb24"))
            if img.size != (1080, 1920):
                img = img.resize((1080, 1920), Image.Resampling.LANCZOS)
            count += 1
            img.save(dest / f"f_{count:05d}.png", compress_level=1)
            while next_t <= t + 1e-4:
                next_t += step_t
    return count


def encode_pingpong_mp4(seq_dir: Path, frames_dir: Path, order: list[int], loop_mp4: Path) -> None:
    exe = shutil.which("ffmpeg")
    if exe:
        seq_dir.mkdir(parents=True, exist_ok=True)
        for k, idx in enumerate(order):
            shutil.copyfile(frames_dir / f"f_{idx:05d}.png", seq_dir / f"p_{k:05d}.png")
        subprocess.run([exe, "-v", "error", "-y", "-framerate", "25", "-i", str(seq_dir / "p_%05d.png"),
                        "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", str(loop_mp4)], check=True)
        shutil.rmtree(seq_dir)
        return

    with av.open(str(loop_mp4), mode="w") as out_c:
        vs = out_c.add_stream("libx264", rate=25)
        vs.width = 1080
        vs.height = 1920
        vs.pix_fmt = "yuv420p"
        vs.options = {"crf": "14"}
        cache: dict[int, av.VideoFrame] = {}
        for idx in order:
            vf = cache.get(idx)
            if vf is None:
                arr = np.asarray(Image.open(frames_dir / f"f_{idx:05d}.png").convert("RGB"))
                vf = av.VideoFrame.from_ndarray(arr, format="rgb24")
                cache[idx] = vf
            for pkt in vs.encode(vf):
                out_c.mux(pkt)
        for pkt in vs.encode(None):
            out_c.mux(pkt)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--reference", required=True, help="ảnh ghép gốc chứa pixel sản phẩm thật")
    ap.add_argument("--mask", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ref = np.asarray(Image.open(a.reference).convert("RGB"))
    mask = np.asarray(Image.open(a.mask).convert("L")) > 0
    assert ref.shape[:2] == (1920, 1080) and mask.shape == (1920, 1080), "reference/mask phải 1080x1920"

    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        n = extract_frames(Path(a.video), raw)
        if n < 50:
            raise SystemExit(f"Chỉ có {n} frame (<50 = 2 giây ở 25 FPS)")

        frames_dir = out / "frames"
        if frames_dir.exists():
            shutil.rmtree(frames_dir)
        frames_dir.mkdir()

        product_drift = 0
        first = last = None
        for i in range(n):
            fr = np.array(Image.open(raw / f"f_{i + 1:05d}.png").convert("RGB"))
            product_drift = max(product_drift, int(np.abs(fr[mask].astype(int) - ref[mask].astype(int)).max()))
            fr[mask] = ref[mask]  # khoá cứng sản phẩm thật
            Image.fromarray(fr).save(frames_dir / f"f_{i:05d}.png", compress_level=1)
            if i == 0:
                first = fr.copy()
            last = fr

        # Ping-Pong: 0..n-1 rồi n-2..1  => độ dài 2n-2, không lặp frame biên
        order = list(range(n)) + list(range(n - 2, 0, -1))
        seq_dir = out / "pingpong_seq"
        if seq_dir.exists():
            shutil.rmtree(seq_dir)
        loop_mp4 = out / "idle_listening_pingpong_25fps.mp4"
        encode_pingpong_mp4(seq_dir, frames_dir, order, loop_mp4)

        report = {
            "source_frames": n,
            "fps": 25,
            "pingpong_frames": len(order),
            "pingpong_seconds": round(len(order) / 25, 2),
            "max_product_pixel_drift_in_source_video": product_drift,
            "product_pixels_locked_each_frame": int(mask.sum()),
            "loop_seam_mean_abs_diff_last_vs_first": float(np.abs(last.astype(int) - first.astype(int)).mean()),
            "frames_dir": str(frames_dir),
            "preview_mp4": str(loop_mp4),
        }
        (out / "idle_loop_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
