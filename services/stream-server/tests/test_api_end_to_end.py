from __future__ import annotations

import time
import numpy as np
from fastapi.testclient import TestClient

from app.core.rtmp_runner import MultiTargetRtmpPusher, SAMPLES_PER_TICK_44K
from app.main import create_app


def test_multi_target_flv_pusher_writes_valid_dual_streams(tmp_path):
    out1 = tmp_path / "shopee_sim.flv"
    out2 = tmp_path / "tiktok_sim.flv"
    pusher = MultiTargetRtmpPusher([str(out1), str(out2)], width=256, height=448, fps=25, bitrate_kbps=600)
    try:
        frame = np.full((448, 256, 3), 80, dtype=np.uint8)
        pcm = np.zeros((SAMPLES_PER_TICK_44K, 2), dtype=np.int16)
        for tick in range(15):
            ok, err = pusher.push_tick(frame, pcm, tick)
            assert ok, err
    finally:
        pusher.close()

    assert out1.exists() and out1.stat().st_size > 1000
    assert out2.exists() and out2.stat().st_size > 1000
    assert out1.read_bytes()[:3] == b"FLV"
    assert out2.read_bytes()[:3] == b"FLV"


def test_full_bystream_server_api_lifecycle_and_unified_comments(tmp_path):
    app = create_app(data_dir=tmp_path / "server_data")
    with TestClient(app) as client:
        h = client.get("/api/health").json()
        assert h["ok"] is True and h["streams"] >= 1

        shops = client.get("/api/shops").json()
        assert len(shops) >= 2
        prods = client.get("/api/products").json()
        assert len(prods) >= 3
        streams = client.get("/api/streams").json()
        sid = streams[0]["id"]

        # Kiểm tra che Stream Key khi PATCH targets
        patched = client.patch(
            f"/api/streams/{sid}",
            json={
                "targets": [
                    {
                        "id": "tgt_shopee",
                        "platform": "shopee",
                        "label": "Shopee Live Test",
                        "rtmp_url": "rtmp://push.shopee.vn/live/",
                        "stream_key": "super_secret_shopee_key_9999",
                        "enabled": True,
                    }
                ]
            },
        ).json()
        assert patched["targets"][0]["has_key"] is True
        assert "9999" in patched["targets"][0]["masked_key"]
        assert "super_secret_shopee_key_9999" not in str(patched)

        # Khởi chạy Luồng Live chế độ Dry-Run 25 FPS độc lập trên Server
        started = client.post(f"/api/streams/{sid}/start?dry_run=true").json()
        assert started["status"] == "live"
        time.sleep(1.3)

        snap = client.get(f"/api/streams/{sid}/snapshot.jpg")
        assert snap.status_code == 200
        assert snap.content[:2] == b"\xff\xd8"
        assert len(snap.content) > 4000

        # Bật TVC + Đổi cảnh + Ghim SP ngay trong lúc đang Live
        tvc_res = client.post(f"/api/streams/{sid}/trigger-tvc")
        assert tvc_res.status_code == 200
        sc2 = streams[0]["scenes"][1]["id"]
        assert client.post(f"/api/streams/{sid}/scene/{sc2}").json()["active_scene_id"] == sc2
        assert client.post(f"/api/streams/{sid}/pin/{prods[2]['id']}").json()["active_pinned_product_id"] == prods[2]["id"]

        # Unified comments đa sàn: TikTok Freeship (Video Reply), Shopee Size + hết màu (AI Lookup), FB Zalo Spam (Guardrails)
        c1 = client.post(
            "/api/comments/ingest",
            json={"stream_id": sid, "platform": "tiktok", "username": "linh_chi", "content": "shop ơi có freeship không"},
        ).json()
        assert c1["reply_mode"] == "video_reply"
        assert c1["guardrails_verdict"] == "PASS"

        c2 = client.post(
            "/api/comments/ingest",
            json={"stream_id": sid, "platform": "shopee", "username": "tuan_anh", "content": "1m75 72kg mặc mã 3 màu đen"},
        ).json()
        assert c2["priority"] == "P0"
        assert "Ghi tàn" in c2["spoken_reply"] or "Ghi tàn" in c2["chat_reply"]

        c3 = client.post(
            "/api/comments/ingest",
            json={"stream_id": sid, "platform": "facebook", "username": "spammer", "content": "nhắn zalo 0912.345.678 nhé"},
        ).json()
        assert c3["guardrails_verdict"] != "PASS"
        assert c3["priority"] == "IGNORE"

        stopped = client.post(f"/api/streams/{sid}/stop").json()
        assert stopped["status"] in ("stopped", "scheduled")
