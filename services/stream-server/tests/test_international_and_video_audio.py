from __future__ import annotations

from fractions import Fraction
import av
import numpy as np
from fastapi.testclient import TestClient

from app.core.media_compositor import AudioLoopReader, MediaSourcePool, ensure_audio_wav_cache
from app.core.regions import format_price, get_region_timezone, infer_gtts_lang
from app.core.rtmp_runner import MultiTargetRtmpPusher, SAMPLES_PER_TICK_44K, build_rtmp_push_url
from app.main import create_app


def test_rtmp_url_builder_and_reconnect_pts_reset(tmp_path):
    assert build_rtmp_push_url("rtmp://push.shopee.sg/live/", "abc123") == "rtmp://push.shopee.sg/live/abc123"
    assert build_rtmp_push_url("rtmp://push.shopee.sg/live/abc123", "abc123") == "rtmp://push.shopee.sg/live/abc123"
    assert (
        build_rtmp_push_url("rtmp://push.shopee.com.my/live?token=xyz", "stream_01")
        == "rtmp://push.shopee.com.my/live/stream_01?token=xyz"
    )

    out_flv = tmp_path / "reconnect_test.flv"
    pusher = MultiTargetRtmpPusher([str(out_flv)], width=256, height=448, fps=25, bitrate_kbps=600)
    try:
        frame = np.full((448, 256, 3), 64, dtype=np.uint8)
        pcm = np.zeros((SAMPLES_PER_TICK_44K, 2), dtype=np.int16)
        for tick in range(10):
            ok, err = pusher.push_tick(frame, pcm, tick)
            assert ok, err
        # Giả lập rớt ống dẫn giữa phiên ở tick lớn (5000) -> mở lại vẫn phải reset PTS về 0 sạch
        pusher._close_containers()
        pusher._last_reconnect_attempt = 0.0
        for tick in range(5000, 5012):
            ok, err = pusher.push_tick(frame, pcm, tick)
            assert ok, err
        assert pusher._v_pts == 12
        assert pusher._a_pts == 12 * SAMPLES_PER_TICK_44K
    finally:
        pusher.close()

    with av.open(str(out_flv)) as c:
        assert len(c.streams.video) == 1
        assert len(c.streams.audio) == 1


def test_long_mp4_streaming_over_250_frames_and_native_audio(tmp_path):
    # Tạo video MP4 dài 320 frame (~12.8s @ 25fps) có tiếng sin 440Hz để kiểm chứng KHÔNG bị cắt 10s (250 frame)
    vid_path = tmp_path / "long_promo.mp4"
    t_grid = np.arange(SAMPLES_PER_TICK_44K, dtype=np.float32) / 44100.0
    tone = (np.sin(2 * np.pi * 440.0 * t_grid) * 9000).astype(np.int16)
    tone_stereo = np.column_stack([tone, tone])

    with av.open(str(vid_path), mode="w") as container:
        vs = container.add_stream("libx264", rate=25)
        vs.width = 128
        vs.height = 224
        vs.pix_fmt = "yuv420p"
        vs.time_base = Fraction(1, 25)
        ast = container.add_stream("aac", rate=44100)
        ast.layout = "stereo"
        ast.time_base = Fraction(1, 44100)

        a_pts = 0
        for idx in range(320):
            color_val = min(255, idx // 2 + 20)
            arr = np.full((224, 128, 3), color_val, dtype=np.uint8)
            arr[:, :, 0] = (idx * 3) % 255
            vf = av.VideoFrame.from_ndarray(arr, format="bgr24")
            vf.pts = idx
            vf.time_base = Fraction(1, 25)
            for pkt in vs.encode(vf):
                container.mux(pkt)

            af = av.AudioFrame.from_ndarray(np.ascontiguousarray(tone_stereo.reshape(1, -1)), format="s16", layout="stereo")
            af.sample_rate = 44100
            af.pts = a_pts
            af.time_base = Fraction(1, 44100)
            a_pts += SAMPLES_PER_TICK_44K
            for pkt in ast.encode(af):
                container.mux(pkt)
        for pkt in vs.encode(None):
            container.mux(pkt)
        for pkt in ast.encode(None):
            container.mux(pkt)

    pool = MediaSourcePool()
    try:
        frames: list[np.ndarray] = []
        has_motion = False
        for tick in range(310):
            f, m = pool.get_frame_with_meta(str(vid_path), tick, 128, 224)
            assert f is not None
            has_motion = m
            frames.append(f.copy())
        assert has_motion is True
        # Frame thứ 300 phải tiếp tục diễn tiến chứ không quay vòng lại frame 50 (nếu bị cắt 250 frame sẽ giống 300%250=50)
        assert float(np.mean(np.abs(frames[300].astype(np.float32) - frames[50].astype(np.float32)))) > 2.0
    finally:
        pool.clear()

    wav_path = ensure_audio_wav_cache(str(vid_path), tmp_path / "aud_cache")
    assert wav_path is not None and wav_path.exists()
    reader = AudioLoopReader(wav_path)
    try:
        chunks = [reader.next_chunk(SAMPLES_PER_TICK_44K) for _ in range(10)]
        rms_vals = [float(np.sqrt(np.mean(c.astype(np.float32) ** 2))) for c in chunks if c is not None]
        assert any(v > 1000.0 for v in rms_vals)
    finally:
        reader.close()


def test_international_shopee_regions_and_api(tmp_path):
    assert format_price(29.9, "SG") == "S$29.90"
    assert format_price(49.5, "MY") == "RM49.50"
    assert format_price(299, "TH") == "฿299"
    assert format_price(149000, "ID") == "Rp149.000"
    assert infer_gtts_lang("en-SG-LunaNeural", "SG") == "en"
    assert infer_gtts_lang("th-TH-PremwadeeNeural", "TH") == "th"
    assert get_region_timezone("SG").utcoffset(None).total_seconds() == 8 * 3600

    app = create_app(data_dir=tmp_path / "intl_data")
    with TestClient(app) as client:
        # Tạo shop Shopee Singapore
        shop = client.post(
            "/api/shops",
            json={"shop_name": "Maison SG Official", "platform": "shopee", "region": "SG"},
        ).json()
        assert shop["region"] == "SG"

        # Tạo sản phẩm giá SGD có số lẻ
        prod = client.post(
            "/api/products",
            json={
                "shop_id": shop["id"],
                "pin_index": 3,
                "name": "Cotton Polo Tee",
                "price_vnd": 29.9,
                "variants": [
                    {"color": "Black", "size": "XL", "stock": 0},
                    {"color": "Ash Grey", "size": "XL", "stock": 7},
                ],
                "size_rules": [{"size": "XL", "height_min": 170, "height_max": 178, "weight_min": 68, "weight_max": 76}],
            },
        ).json()
        assert prod["price_vnd"] == 29.9
        assert "S$29.90" in prod["scripts"][0]

        # Tạo luồng live quốc tế chế độ video_only
        st = client.post(
            "/api/streams",
            json={
                "name": "SG 24/7 Loop",
                "shop_id": shop["id"],
                "region": "SG",
                "ai_mode": "video_only",
                "targets": [{"platform": "shopee", "label": "Shopee SG", "rtmp_url": "rtmp://push.shopee.sg/live/my_full_key", "enabled": True}],
                "dry_run": True,
            },
        ).json()
        assert st["region"] == "SG"
        assert st["ai_host"]["mode"] == "video_only"
        assert st["ai_host"]["voice_id"] == "en-SG-LunaNeural"

        # Bình luận tiếng Anh hỏi size + màu hết hàng
        cmt = client.post(
            "/api/comments/ingest",
            json={"stream_id": st["id"], "platform": "shopee", "username": "kevin_sg", "content": "175cm 72kg #3 Black"},
        ).json()
        assert cmt["priority"] == "P0"
        assert "Ash Grey" in cmt["chat_reply"]
        assert "S$29.90" in cmt["chat_reply"]

        # Test kiểm tra cú pháp RTMP URL xấu & URL hợp lệ
        bad_rtmp = client.post("/api/streams/test-rtmp", json={"rtmp_url": "http://bad-proto.com", "stream_key": ""}).json()
        assert bad_rtmp["ok"] is False

        # Bật Dry-Run chế độ video_only xác nhận không crash
        started = client.post(f"/api/streams/{st['id']}/start?dry_run=true").json()
        assert started["status"] == "live"
        client.post(f"/api/streams/{st['id']}/stop")


def test_auth_gate_protects_api_and_ws_when_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("BYSTREAM_AUTH_USER", "admin")
    monkeypatch.setenv("BYSTREAM_AUTH_PASS", "StrongPass_2026")
    app = create_app(data_dir=tmp_path / "auth_data")
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/auth/status").json()["authenticated"] is False
        assert client.get("/api/streams").status_code == 401
        assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401

        ok_login = client.post("/api/auth/login", json={"username": "admin", "password": "StrongPass_2026"})
        assert ok_login.status_code == 200
        assert client.get("/api/auth/status").json()["authenticated"] is True
        assert client.get("/api/streams").status_code == 200

