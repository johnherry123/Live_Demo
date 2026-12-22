"""Image-to-Video cho trạng thái IDLE_LISTENING (SRS FR-S1.2) bằng Veo trên Gemini API.

Yêu cầu: biến môi trường GEMINI_API_KEY (hoặc GOOGLE_API_KEY). KHÔNG truyền key qua tham số/dòng lệnh.

    python tools/generate_idle_video.py --image assets/composites/host_with_product_1080x1920.png \
        --out assets/video/idle_listening_raw.mp4

Prompt dương/âm nằm ở tools/prompts/idle_listening.{positive,negative}.txt (nguyên văn theo SRS Phụ lục B).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="veo-3.1-generate-preview")
    ap.add_argument("--resolution", default="1080p", choices=["720p", "1080p"])
    ap.add_argument("--duration", default=8, type=int, choices=[4, 6, 8], help="1080p chỉ hỗ trợ 8s")
    ap.add_argument("--positive", default=str(ROOT / "prompts" / "idle_listening.positive.txt"))
    ap.add_argument("--negative", default=str(ROOT / "prompts" / "idle_listening.negative.txt"))
    ap.add_argument("--timeout-s", default=900, type=int)
    a = ap.parse_args()

    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        print("Thiếu GEMINI_API_KEY (hoặc GOOGLE_API_KEY) trong biến môi trường.", file=sys.stderr)
        return 2
    if a.resolution == "1080p" and a.duration != 8:
        print("1080p chỉ hỗ trợ duration=8", file=sys.stderr)
        return 2

    from google import genai
    from google.genai import types

    image_path = Path(a.image)
    image_bytes = image_path.read_bytes()
    mime = mimetypes.guess_type(image_path.name)[0] or "image/png"
    prompt = Path(a.positive).read_text(encoding="utf-8").strip()
    negative = Path(a.negative).read_text(encoding="utf-8").strip()

    client = genai.Client()
    operation = client.models.generate_videos(
        model=a.model,
        prompt=prompt,
        image=types.Image(image_bytes=image_bytes, mime_type=mime),
        config=types.GenerateVideosConfig(
            aspect_ratio="9:16",
            resolution=a.resolution,
            duration_seconds=a.duration,
            negative_prompt=negative,
            person_generation="allow_adult",  # image-to-video chỉ chấp nhận allow_adult
        ),
    )

    deadline = time.monotonic() + a.timeout_s
    while not operation.done:
        if time.monotonic() > deadline:
            print("Hết thời gian chờ Veo.", file=sys.stderr)
            return 3
        print("Đang sinh video...", flush=True)
        time.sleep(10)
        operation = client.operations.get(operation)

    if operation.error or not operation.response or not operation.response.generated_videos:
        print(f"Veo không trả video: {operation.error or operation.response}", file=sys.stderr)
        return 4

    video = operation.response.generated_videos[0]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    client.files.download(file=video.video, destination=str(out))
    out.with_suffix(".json").write_text(json.dumps({
        "model": a.model, "resolution": a.resolution, "duration_seconds": a.duration, "aspect_ratio": "9:16",
        "input_image": str(image_path), "input_image_sha256": hashlib.sha256(image_bytes).hexdigest(),
        "positive_prompt": prompt, "negative_prompt": negative,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã lưu {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
