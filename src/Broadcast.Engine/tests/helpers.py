"""Dữ liệu & tiện ích dùng chung cho test (khung MC tổng hợp, builder gói .avpkg, sinh lệnh IPC)."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Iterator

import cv2
import numpy as np
from avlive_contracts import ipc
from avlive_contracts.enums import AvatarState, AvatarState as AS

H, W = 1920, 1080
SHOP = "shopee_vn_882910"
TOKEN = "k3Jf9QxL0pW2vZb7NaTe5RyUc8HdMg1S"
FACE_HASH = "a" * 64


def _base_person(color_rgb: tuple[int, int, int]) -> np.ndarray:
    img = np.zeros((H, W, 4), dtype=np.uint8)
    r, g, b = color_rgb
    cv2.rectangle(img, (300, 700), (780, 1800), (r, g, b, 255), -1)       # thân (alpha đục)
    cv2.circle(img, (540, 520), 160, (230, 190, 160, 255), -1)           # đầu
    return img


def synthetic_clip(state: AvatarState, n: int = 50) -> Iterator[np.ndarray]:
    """Khung RGBA tổng hợp: thân màu theo state, mã chỉ số khung ở khối 20x20 góc (310,710)."""
    colour = {AS.IDLE_LISTENING: (40, 90, 220), AS.SPEAKING_NORMAL: (240, 140, 30),
              AS.POINTING_CTA: (30, 200, 90)}[state]
    base = _base_person(colour)
    code = {AS.IDLE_LISTENING: 10, AS.SPEAKING_NORMAL: 20, AS.POINTING_CTA: 30}[state]
    for i in range(n):
        f = base.copy()
        mouth_h = 6 + int(14 * abs(np.sin(i / 6.0)))
        cv2.rectangle(f, (500, 600), (580, 600 + mouth_h), (90, 20, 30, 255), -1)
        f[710:730, 310:330, 0] = i * 5          # R = chỉ số khung
        f[710:730, 310:330, 1] = code           # G = mã state
        f[710:730, 310:330, 2] = 0
        f[710:730, 310:330, 3] = 255
        yield f


def build_test_package(out: Path, shop: str = SHOP, n: int = 50, with_pointing: bool = False) -> Path:
    from broadcast_engine.avpkg import ClipSpec, build_avpkg

    clips: dict = {
        AS.IDLE_LISTENING: ClipSpec(synthetic_clip(AS.IDLE_LISTENING, n), frame_count=n),
        AS.SPEAKING_NORMAL: ClipSpec(synthetic_clip(AS.SPEAKING_NORMAL, n), frame_count=n),
    }
    if with_pointing:
        clips[AS.POINTING_CTA] = ClipSpec(synthetic_clip(AS.POINTING_CTA, n), frame_count=n)
    ref = (np.sin(np.arange(24000) * 0.05) * 2000).astype(np.int16)
    return build_avpkg(out, shop, "av_test_studio", FACE_HASH, clips, ref, overwrite=True)


# ----------------------------------------------------------------------------- lệnh IPC
def handshake(token: str = TOKEN, uid: str = SHOP, data_root: str = "C:/avlive_test_data_root") -> ipc.Handshake:
    return ipc.Handshake(client_name="pytest", client_version="0.0.1", auth_token=token, shop_profile_id=1,
                         shopee_uid=uid, data_root=data_root)


def scene(**kw) -> ipc.SceneOverlay:  # type: ignore[no-untyped-def]
    kw.setdefault("show_size_chart", False)
    return ipc.SceneOverlay(**kw)


def start_cmd(bitrate: int = 4000) -> ipc.StartBroadcast:
    return ipc.StartBroadcast(
        rtmp_url="rtmp://never-contacted.invalid/live", stream_key="sk_live_SECRET_TEST_KEY_123",
        video=ipc.VideoSettings(width=1080, height=1920, fps=25, bitrate_kbps=bitrate, gop_seconds=2,
                                nvenc_preset="p4"),
        audio=ipc.AudioSettings(sample_rate_hz=44100, bitrate_kbps=128, channels=2),
        bgm=ipc.BgmSettings(path=None, gain_db=-26),
        reconnect=ipc.ReconnectPolicy(min_delay_s=1, max_delay_s=3, max_attempts=5))


def wait_until(pred, timeout: float = 5.0, interval: float = 0.02) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(interval)
    return pred()
