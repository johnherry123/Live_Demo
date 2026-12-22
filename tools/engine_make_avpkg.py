"""Tạo gói .avpkg THẬT từ video/chuỗi ảnh có sẵn (cho benchmark & thử nghiệm thủ công).

Ví dụ::

    .venv\\Scripts\\python tools\\engine_make_avpkg.py --video assets\\video\\_synthetic_test\\idle\\idle_listening_pingpong_25fps.mp4 ^
        --shop shopee_vn_882910 --out ./demo.avpkg --frames 60

Lưu ý trung thực: video mp4 không có kênh alpha nên alpha = 255 toàn khung (MC phủ kín canvas) — đây cũng là
trường hợp TỆ NHẤT về chi phí blend. Cả hai state IDLE_LISTENING và SPEAKING_NORMAL đều dùng cùng đoạn video
(SPEAKING được ``--speaking-tint`` nhuộm nhẹ để nhìn thấy khi chuyển state); KHÔNG có lip-sync thật.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Iterator

import av
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "Broadcast.Engine"))

from avlive_contracts.enums import AvatarState  # noqa: E402

from broadcast_engine.audio.pcm_io import decode_audio_file, resample_int16  # noqa: E402
from broadcast_engine.avpkg import ClipSpec, build_avpkg  # noqa: E402
from broadcast_engine.avpkg.facemesh_gate import FaceMeshGateChecker  # noqa: E402

H, W = 1920, 1080


def video_frames_rgba(video: Path, max_frames: int, tint: tuple[int, int, int] | None = None) -> Iterator[np.ndarray]:
    n = 0
    with av.open(str(video)) as c:
        for frame in c.decode(video=0):
            bgr = frame.to_ndarray(format="bgr24")
            if bgr.shape[:2] != (H, W):
                sc = max(W / bgr.shape[1], H / bgr.shape[0])
                bgr = cv2.resize(bgr, (round(bgr.shape[1] * sc), round(bgr.shape[0] * sc)), interpolation=cv2.INTER_AREA)
                y0, x0 = (bgr.shape[0] - H) // 2, (bgr.shape[1] - W) // 2
                bgr = np.ascontiguousarray(bgr[y0:y0 + H, x0:x0 + W])
            if tint is not None:
                bgr = cv2.addWeighted(bgr, 0.9, np.full_like(bgr, tint), 0.1, 0)
            rgba = np.empty((H, W, 4), np.uint8)
            cv2.cvtColor(bgr, cv2.COLOR_BGR2RGBA, dst=rgba)
            yield rgba
            n += 1
            if n >= max_frames:
                return


def _compute_face_hash(video: Path) -> str:
    first = next(video_frames_rgba(video, 1), None)
    if first is None:
        return "b" * 64
    crop = first[H // 6:H // 2, W // 4:(W * 3) // 4, :3]
    return hashlib.sha256(np.ascontiguousarray(crop).tobytes()).hexdigest()


def _load_voice_ref(voice_wav: Path | None) -> np.ndarray:
    if voice_wav is not None and voice_wav.is_file():
        pcm44k = decode_audio_file(voice_wav)
        if pcm44k.size > 0:
            return resample_int16(pcm44k, 44100, 24000)
    return (np.sin(np.arange(24000 * 3) * 0.03) * 3000).astype(np.int16)


def build_from_video(video: Path, out: Path, shop: str, frames: int = 60, avatar_id: str = "av_demo_from_video",
                     speaking_tint: tuple[int, int, int] | None = (0, 80, 255),
                     run_facemesh_gate: bool = False, face_hash: str | None = None,
                     voice_wav: Path | None = None) -> Path:
    if frames < 50:
        raise SystemExit("hợp đồng yêu cầu frame_count >= 50")
    ref = _load_voice_ref(voice_wav)
    resolved_hash = face_hash or _compute_face_hash(video)
    gate_dict = None
    if run_facemesh_gate:
        report, bboxes = FaceMeshGateChecker().check_frames(video_frames_rgba(video, frames))
        gate_dict = report.to_manifest_dict()
        clips = {
            AvatarState.IDLE_LISTENING: ClipSpec(video_frames_rgba(video, frames), frame_count=frames,
                                                 bboxes=np.asarray(bboxes, dtype=np.int32)),
            AvatarState.SPEAKING_NORMAL: ClipSpec(video_frames_rgba(video, frames, speaking_tint), frame_count=frames,
                                                  bboxes=np.asarray(bboxes, dtype=np.int32)),
        }
    else:
        clips = {
            AvatarState.IDLE_LISTENING: ClipSpec(video_frames_rgba(video, frames), frame_count=frames),
            AvatarState.SPEAKING_NORMAL: ClipSpec(video_frames_rgba(video, frames, speaking_tint), frame_count=frames),
        }
    return build_avpkg(out, shop, avatar_id, resolved_hash, clips, ref, facemesh_gate=gate_dict, overwrite=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--shop", default="shopee_vn_882910")
    ap.add_argument("--frames", type=int, default=60)
    ap.add_argument("--avatar-id", default="av_demo_from_video")
    ap.add_argument("--face-hash", default=None)
    ap.add_argument("--voice-wav", type=Path, default=None)
    ap.add_argument("--facemesh-gate", action="store_true")
    a = ap.parse_args()
    p = build_from_video(a.video, a.out, a.shop, a.frames, avatar_id=a.avatar_id,
                         run_facemesh_gate=a.facemesh_gate, face_hash=a.face_hash, voice_wav=a.voice_wav)
    manifest = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
    print(json.dumps({"avpkg_dir": str(p), "avatar_id": manifest["avatar_id"], "face_hash": manifest["face_hash"]}))


if __name__ == "__main__":
    main()
