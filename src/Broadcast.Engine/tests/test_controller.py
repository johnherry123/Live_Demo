from __future__ import annotations

import asyncio
import hashlib
import json
import mmap
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import jsonschema
import pytest
from avlive_contracts import ipc
from avlive_contracts.enums import (AckStatus, AvatarState, BroadcastState, EngineErrorCode, EngineType,
                                    InterruptPriority, PrecacheKind, SpeechPhase, SpeechSource)
from avlive_contracts.preview import PREVIEW_HEADER_SIZE, PreviewHeader
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

import helpers
from broadcast_engine.audio.mic import mic_available
from broadcast_engine.audio.pcm_io import write_wav_file
from broadcast_engine.engine import BroadcastEngine, EngineConfig
from broadcast_engine.ipc.controller import BroadcastEngineIpcController
from broadcast_engine.output.profile import resolve_profile

SCHEMA = json.loads((Path(__file__).resolve().parents[3] / "shared" / "contracts" / "schemas" / "ipc.schema.json")
                    .read_text(encoding="utf-8"))
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)


class Client:
    def __init__(self, ws) -> None:  # type: ignore[no-untyped-def]
        self.ws = ws
        self.frames: list[dict[str, Any]] = []
        self.raw: list[str] = []
        self.sent: dict[str, Any] = {}
        self.schema_errors: list[str] = []
        self.closed = asyncio.Event()
        self._task = asyncio.create_task(self._reader())

    async def _reader(self) -> None:
        try:
            async for raw in self.ws:
                self.raw.append(raw)
                obj = json.loads(raw)
                try:                                           # MỌI khung Engine phát ra phải hợp lệ schema + hợp đồng Python
                    VALIDATOR.validate(obj)
                    ipc.parse_event(obj)
                except Exception as e:  # noqa: BLE001
                    self.schema_errors.append(f"{e!s:.300} :: {raw[:200]}")
                self.frames.append(obj)
        except ConnectionClosed:
            self.closed.set()
        finally:
            self.closed.set()

    async def send(self, cmd) -> None:  # type: ignore[no-untyped-def]
        self.sent[cmd.msg_id] = cmd
        await self.ws.send(ipc.dump_message(cmd))

    async def wait(self, pred: Callable[[dict[str, Any]], bool], timeout: float = 10.0, start: int = 0) -> dict[str, Any]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for f in self.frames[start:]:
                if pred(f):
                    return f
            await asyncio.sleep(0.01)
        raise AssertionError(f"quá hạn chờ khung; đã nhận {[ (f.get('event'), f.get('status')) for f in self.frames[-15:] ]}")

    async def ack(self, cmd, timeout: float = 20.0) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        return await self.wait(lambda f: f.get("event") == "ACK" and f["ack_msg_id"] == cmd.msg_id, timeout)

    async def call(self, cmd, timeout: float = 20.0) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        await self.send(cmd)
        return await self.ack(cmd, timeout)

    def events(self, name: str) -> list[dict[str, Any]]:
        return [f for f in self.frames if f.get("event") == name]

    async def close(self) -> None:
        await self.ws.close()
        self._task.cancel()


class Env:
    def __init__(self, tmp: Path, **cfg: Any) -> None:
        self.tmp = tmp
        self.data_root = tmp / "data"
        self.data_root.mkdir()
        self.sink = tmp / "dry_run.flv"
        base = dict(profile=resolve_profile("cpu"), lipsync_mode="baseline", dry_run_sink=str(self.sink),
                    tts_prefer="synthetic", x264_preset="ultrafast", verify_avpkg=False)
        base.update(cfg)
        self.engine = BroadcastEngine(EngineConfig(**base))
        self.controller = BroadcastEngineIpcController(self.engine, helpers.TOKEN, stats_interval_s=0.5)

    async def __aenter__(self) -> "Env":
        self.port = await self.controller.start()
        self.engine.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        leftovers = await self.controller.stop()
        assert leftovers == []

    async def client(self, handshake: bool = True) -> Client:
        ws = await connect(f"ws://127.0.0.1:{self.port}", max_size=None)
        c = Client(ws)
        if handshake:
            await c.send(helpers.handshake(data_root=str(self.data_root)))
            await c.wait(lambda f: f.get("event") == "HANDSHAKE_OK")
        return c


def run(coro) -> None:  # type: ignore[no-untyped-def]
    asyncio.run(asyncio.wait_for(coro, 120))


# ----------------------------------------------------------------------------- xác thực & giao thức
def test_bad_token_gets_auth_failed_then_closed(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with Env(tmp_path) as env:
            c = await env.client(handshake=False)
            hs = helpers.handshake(token="x" * 40)
            await c.send(hs)
            err = await c.wait(lambda f: f.get("event") == "ENGINE_ERROR")
            assert err["code"] == "AUTH_FAILED" and err["fatal"] is True and err["related_msg_id"] == hs.msg_id
            ack = await c.ack(hs)
            assert ack["status"] == "REJECTED" and ack["error_code"] == "AUTH_FAILED"
            await asyncio.wait_for(c.closed.wait(), 5)
            assert not c.events("HANDSHAKE_OK")
            assert not c.schema_errors, c.schema_errors
            assert helpers.TOKEN not in " ".join(c.raw)

    run(scenario())


def test_command_before_handshake_is_rejected_and_closed(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with Env(tmp_path) as env:
            c = await env.client(handshake=False)
            ping = ipc.Ping()
            await c.send(ping)
            err = await c.wait(lambda f: f.get("event") == "ENGINE_ERROR")
            assert err["code"] == "PROTOCOL_ERROR" and err["fatal"] is True
            ack = await c.ack(ping)
            assert ack["status"] == "REJECTED"
            await asyncio.wait_for(c.closed.wait(), 5)
            assert not c.schema_errors

    run(scenario())


def test_malformed_frames_are_non_fatal_protocol_errors(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with Env(tmp_path) as env:
            c = await env.client()
            await c.ws.send("{không phải json")
            await c.ws.send("[1,2,3]")
            await c.ws.send(json.dumps({"command": "KHONG_TON_TAI", "msg_id": str(uuid.uuid4())}))
            await c.ws.send(b"\x00\x01binary")
            bad_id = str(uuid.uuid4())
            bad = {"protocol_version": "1.0", "msg_id": bad_id, "sent_at_ms": 1, "command": "SET_BGM", "gain_db": -5,
                   "trace_id": "bad_trace_1"}                   # gain_db ngoài [-60,-20]
            await c.ws.send(json.dumps(bad))
            await c.wait(lambda f: f.get("event") == "ACK" and f["ack_msg_id"] == bad_id)
            for _ in range(100):
                if len(c.events("ENGINE_ERROR")) >= 5:
                    break
                await asyncio.sleep(0.02)
            errs = c.events("ENGINE_ERROR")
            assert len(errs) == 5 and all(e["code"] == "PROTOCOL_ERROR" and e["fatal"] is False for e in errs)
            ack = next(f for f in c.events("ACK") if f["ack_msg_id"] == bad_id)
            assert ack["status"] == "REJECTED" and ack["error_code"] == "PROTOCOL_ERROR" and ack["trace_id"] == "bad_trace_1"
            ping = ipc.Ping(trace_id="after_garbage")           # server vẫn sống
            assert (await c.call(ping))["status"] == "OK"
            assert c.events("PONG")[-1]["ping_msg_id"] == ping.msg_id
            assert not c.schema_errors, c.schema_errors
            await c.close()

    run(scenario())


def test_only_one_controlling_client(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with Env(tmp_path) as env:
            c1 = await env.client()
            c2 = await env.client(handshake=False)
            await asyncio.wait_for(c2.closed.wait(), 5)
            err = c2.events("ENGINE_ERROR")
            assert err and err[0]["fatal"] is True
            assert (await c1.call(ipc.Ping()))["status"] == "OK"
            await c1.close()

    run(scenario())


# ----------------------------------------------------------------------------- luồng đầy đủ 13 lệnh
def test_full_command_flow_every_command_acked_and_every_frame_schema_valid(tmp_path: Path, avpkg_dir: Path) -> None:
    pytest.importorskip("psutil")

    async def scenario() -> None:
        async with Env(tmp_path) as env:
            c = await env.client()
            hs_ok = c.events("HANDSHAKE_OK")[0]
            assert hs_ok["engine_version"] and hs_ok["nvenc_available"] is env.engine.cfg.profile.nvenc_available
            assert hs_ok["available_engines"] == []                       # trung thực: không backend thần kinh nào nạp được
            assert hs_ok["gpu_name"].startswith("CPU baseline clip renderer (no neural lip-sync)")
            assert "TTS: SyntheticTts" in hs_ok["gpu_name"]
            assert hs_ok["preview_shm_name"] == f"avlive_preview_{helpers.SHOP}"
            assert (await c.wait(lambda f: f.get("event") == "ACK"))["status"] == "OK"        # ACK của HANDSHAKE
            st0 = await c.wait(lambda f: f.get("event") == "ENGINE_STATE")
            assert st0["broadcast_state"] == "IDLE" and st0["avatar_state"] == "IDLE_LISTENING"

            # --- preview chạy ngay cả khi chưa phát sóng (Data Plane)
            hdr_probe = PreviewHeader(width=360, height=640)
            shm = mmap.mmap(-1, hdr_probe.total_size, tagname=hs_ok["preview_shm_name"])
            try:
                h1 = PreviewHeader.unpack(shm[:PREVIEW_HEADER_SIZE])
                await asyncio.sleep(0.5)
                h2 = PreviewHeader.unpack(shm[:PREVIEW_HEADER_SIZE])
                assert (h2.width, h2.height, h2.slot_count) == (360, 640, 2)
                assert h2.frame_seq - h1.frame_seq >= 8, (h1.frame_seq, h2.frame_seq)         # ~25 khung/s
            finally:
                shm.close()

            # --- PING
            ping = ipc.Ping(trace_id="ping_trace_1")
            ack = await c.call(ping)
            assert ack["status"] == "OK" and ack["trace_id"] == "ping_trace_1"
            assert any(p["ping_msg_id"] == ping.msg_id for p in c.events("PONG"))

            # --- START trước LOAD_AVATAR -> INVALID_STATE
            ack = await c.call(helpers.start_cmd())
            assert ack["status"] == "REJECTED" and ack["error_code"] == "INVALID_STATE"

            # --- LOAD_AVATAR: các lỗi
            ack = await c.call(ipc.LoadAvatar(avpkg_path=str(avpkg_dir), engine=EngineType.ULTRALIGHT_ONNX,
                                              expected_bound_shop_id="shopee_vn_999"))
            assert (ack["status"], ack["error_code"]) == ("REJECTED", "AVPKG_SHOP_MISMATCH")
            ack = await c.call(ipc.LoadAvatar(avpkg_path=str(tmp_path / "khong_co.avpkg"),
                                              engine=EngineType.ULTRALIGHT_ONNX, expected_bound_shop_id=helpers.SHOP))
            assert (ack["status"], ack["error_code"]) == ("REJECTED", "AVPKG_INVALID")
            ack = await c.call(ipc.LoadAvatar(avpkg_path=str(avpkg_dir), engine=EngineType.MUSETALK_V15_FP16,
                                              expected_bound_shop_id=helpers.SHOP))
            assert (ack["status"], ack["error_code"]) == ("REJECTED", "ENGINE_LOAD_FAILED")
            # --- LOAD_AVATAR hợp lệ
            ack = await c.call(ipc.LoadAvatar(avpkg_path=str(avpkg_dir), engine=EngineType.ULTRALIGHT_ONNX,
                                              expected_bound_shop_id=helpers.SHOP))
            assert ack["status"] == "OK"
            st = await c.wait(lambda f: f.get("event") == "ENGINE_STATE" and f.get("loaded_avatar_id") == "av_test_studio")
            assert st["engine"] == "ultralight_onnx"

            # --- PRECACHE_AUDIO (12 mục -> 2 lô)
            texts = {str(i): f"Câu số {i} giá năm trăm chín mươi chín cành nha cả nhà" for i in range(1, 12)}
            items = [ipc.PrecacheItem(kind=PrecacheKind.SCRIPT, ref_id=k, text_normalized=v) for k, v in texts.items()]
            items.append(ipc.PrecacheItem(kind=PrecacheKind.FILLER, ref_id="filler_check_size_01",
                                          text_normalized="Dạ anh chị đợi em một nhịp nha!"))
            pre = ipc.PrecacheAudio(cache_dir="pcm_cache", items=items, overwrite=False, trace_id="pre_1")
            ack = await c.call(pre)
            assert ack["status"] == "OK"
            last = await c.wait(lambda f: f.get("event") == "PRECACHE_RESULT" and f["batch_done"])
            batches = c.events("PRECACHE_RESULT")
            assert [b["done_count"] for b in batches] == [10, 12] and [b["batch_done"] for b in batches] == [False, True]
            assert all(b["total_count"] == 12 and b["trace_id"] == "pre_1" for b in batches)
            results = [r for b in batches for r in b["results"]]
            assert len(results) == 12 and all(r["ok"] for r in results)
            r1 = next(r for r in results if r["ref_id"] == "3")
            assert r1["pcm_path"] == "pcm_cache/script_3.pcm"
            assert r1["text_sha256"] == hashlib.sha256(texts["3"].encode()).hexdigest()
            assert r1["duration_ms"] > 500 and (env.data_root / r1["pcm_path"]).stat().st_size > 10000
            filler = next(r for r in results if r["kind"] == "FILLER")
            assert filler["pcm_path"] == "pcm_cache/filler_check_size_01.wav" and (env.data_root / filler["pcm_path"]).is_file()
            _ = last

            # --- SET_BASE_SCRIPT (một câu dùng PCM đã cache, một câu tổng hợp tại chỗ)
            sbs = ipc.SetBaseScript(pin_index=3, loop=True, replace_existing=True, sentences=[
                ipc.BaseSentence(sentence_id="sku3_s1", text_normalized=texts["1"], pcm_path=r1["pcm_path"], est_duration_ms=3800),
                ipc.BaseSentence(sentence_id="sku3_s2", text_normalized="Chất cotton co giãn bốn chiều mặc cả ngày không bí",
                                 est_duration_ms=4200)])
            ack = await c.call(sbs)
            assert ack["status"] == "OK"

            # --- SET_BGM / MIC_TAKEOVER
            bgm = env.tmp / "bgm.wav"
            import numpy as np
            write_wav_file(bgm, (np.sin(np.arange(44100 * 2) * 0.02) * 12000).astype(np.int16))
            assert (await c.call(ipc.SetBgm(path=str(bgm), gain_db=-26)))["status"] == "OK"
            nf = await c.call(ipc.SetBgm(path=str(env.tmp / "khong_co.wav"), gain_db=-26))
            assert nf["status"] == "REJECTED"
            if not mic_available()[0]:
                mic = await c.call(ipc.MicTakeover(enabled=True, input_device_id="default"))
                assert mic["status"] == "REJECTED" and "sounddevice" in mic["detail"]
            assert (await c.call(ipc.MicTakeover(enabled=False)))["status"] == "OK"

            # --- START_BROADCAST (dry-run: bỏ qua rtmp_url/stream_key)
            start = helpers.start_cmd()
            ack = await c.call(start)
            assert ack["status"] == "OK" and "dry-run" in ack["detail"]
            await c.wait(lambda f: f.get("event") == "ENGINE_STATE" and f["broadcast_state"] == "LIVE", 20)
            ack = await c.call(helpers.start_cmd())
            assert (ack["status"], ack["error_code"]) == ("REJECTED", "INVALID_STATE")      # đang phát
            assert env.engine._pusher is not None and env.engine._pusher.current_sink == str(env.sink)

            ev = await c.wait(lambda f: f.get("event") == "SPEECH_PROGRESS" and f["source"] == "BASE_SCRIPT"
                              and f["phase"] == "STARTED", 10)
            assert ev["pin_index"] == 3 and ev["sentence_id"] == "sku3_s1" and "latency_ms" not in ev

            # --- ENQUEUE_INTERRUPT_SPEECH + filler + scene (bảng size + thẻ giá + @khách)
            overlay = ipc.SceneOverlay(
                active_pin_index=3, show_size_chart=True, price_badge_text="599.000đ", highlight_viewer="@anh_minh_89",
                size_chart=ipc.SizeChartTable(title="Bảng size áo polo", headers=["Size", "Cao (cm)", "Nặng (kg)"],
                                              rows=[["L", "165-174", "60-67"], ["XL", "170-178", "68-76"]],
                                              highlight_row_index=1))
            irq = ipc.EnqueueInterruptSpeech(
                trace_id="cmt_20261222_00918", priority=InterruptPriority.P0, filler_wav_id="filler_check_size_01",
                tts_text_normalized="Dạ anh Minh cao 1m75 nặng 72kg mặc size XL là chuẩn đẹp luôn nha",
                avatar_state=AvatarState.SPEAKING_NORMAL, scene_overlay=overlay)
            t_send = time.monotonic()
            ack = await c.call(irq)
            assert ack["status"] == "OK" and ack["trace_id"] == "cmt_20261222_00918" and "detail" not in ack
            fin = await c.wait(lambda f: f.get("event") == "SPEECH_PROGRESS" and f["source"] == "INTERRUPT"
                               and f["phase"] == "FINISHED", 30)
            seq = [(f["source"], f["phase"]) for f in c.events("SPEECH_PROGRESS")
                   if f.get("trace_id") == "cmt_20261222_00918"]
            assert seq == [("FILLER", "STARTED"), ("FILLER", "FINISHED"), ("INTERRUPT", "STARTED"),
                           ("INTERRUPT", "FINISHED")], seq
            filler_ev = next(f for f in c.events("SPEECH_PROGRESS") if f["source"] == "FILLER" and f["phase"] == "STARTED")
            assert filler_ev["latency_ms"] >= 0 and filler_ev["sentence_id"] == "filler_check_size_01"
            started = next(f for f in c.events("SPEECH_PROGRESS") if f["source"] == "INTERRUPT" and f["phase"] == "STARTED")
            assert started["latency_ms"] <= (time.monotonic() - t_send) * 1000 + 50 and started["pin_index"] == 3
            assert fin["trace_id"] == "cmt_20261222_00918"
            # câu base đang phát phải được phát TRỌN trước khi filler vào: base FINISHED xuất hiện trước FILLER STARTED
            order = [(f["source"], f["phase"], f.get("sentence_id")) for f in c.events("SPEECH_PROGRESS")]
            assert order.index(("BASE_SCRIPT", "FINISHED", "sku3_s1")) < order.index(("FILLER", "STARTED", "filler_check_size_01"))

            # --- UPDATE_SCENE
            ack = await c.call(ipc.UpdateScene(scene_overlay=ipc.SceneOverlay(active_pin_index=5, show_size_chart=False,
                                                                              price_badge_text="349.000đ")))
            assert ack["status"] == "OK"
            assert env.engine.compositor.panel_kind is None and env.engine.compositor._scene.pin_index == 5

            # --- filler không tồn tại -> vẫn OK nhưng có cảnh báo
            ack = await c.call(ipc.EnqueueInterruptSpeech(
                trace_id="cmt_nofiller", priority=InterruptPriority.P1, filler_wav_id="filler_khong_co",
                tts_text_normalized="Dạ có ạ", avatar_state=AvatarState.POINTING_CTA, scene_overlay=helpers.scene()))
            assert ack["status"] == "OK" and "filler_khong_co" in ack["detail"]

            # --- DIRECTOR_WHISPER
            ack = await c.call(ipc.DirectorWhisper(trace_id="whp_20261222_00007",
                                                   tts_text_normalized="Cả nhà ơi còn đúng mười suất voucher nha",
                                                   scene_overlay=helpers.scene()))
            assert ack["status"] == "OK"
            await c.wait(lambda f: f.get("event") == "SPEECH_PROGRESS" and f["source"] == "DIRECTOR_WHISPER"
                         and f["phase"] == "FINISHED", 30)

            # --- ENGINE_STATS
            stats = await c.wait(lambda f: f.get("event") == "ENGINE_STATS" and f["nvenc_bitrate_kbps"] > 0, 15)
            assert 18 <= stats["fps_actual"] <= 27 and stats["frame_drift_ms_p99"] < 50
            assert isinstance(stats["frames_dropped"], int) and stats["base_queue_depth"] >= 0
            assert "gpu_util_pct" not in stats and "vram_used_mb" not in stats
            assert stats["tts_ttfa_ms"] is not None and abs(stats["av_sync_error_ms"]) < 5
            print(f"\n[ENGINE_STATS] {stats}")

            # --- STOP_BROADCAST
            assert (await c.call(ipc.StopBroadcast(reason="user_requested"), 30))["status"] == "OK"
            await c.wait(lambda f: f.get("event") == "ENGINE_STATE" and f["broadcast_state"] == "STOPPED")
            assert env.sink.is_file() and env.sink.stat().st_size > 50_000

            # --- SHUTDOWN
            sd = ipc.Shutdown(grace_ms=3000)
            ack = await c.call(sd)
            assert ack["status"] == "OK"
            await asyncio.wait_for(env.controller.shutdown_event.wait(), 5)  # type: ignore[union-attr]

            # --- tổng kiểm: mọi lệnh đều có ACK khớp msg_id (+ trace_id), mọi khung hợp lệ schema, không lộ bí mật
            acks = {f["ack_msg_id"]: f for f in c.events("ACK")}
            for msg_id, cmd in c.sent.items():
                assert msg_id in acks, f"thiếu ACK cho {type(cmd).__name__}"
                assert acks[msg_id].get("trace_id") == cmd.trace_id
            assert not c.schema_errors, c.schema_errors
            blob = " ".join(c.raw)
            assert "SECRET_TEST_KEY" not in blob and helpers.TOKEN not in blob
            issued = {type(cmd).__name__ for cmd in c.sent.values()}
            assert issued == {"Handshake", "Ping", "StartBroadcast", "LoadAvatar", "PrecacheAudio", "SetBaseScript",
                              "SetBgm", "MicTakeover", "EnqueueInterruptSpeech", "UpdateScene", "DirectorWhisper",
                              "StopBroadcast", "Shutdown"}                     # đủ cả 13 lệnh
            await c.close()

    run(scenario())
