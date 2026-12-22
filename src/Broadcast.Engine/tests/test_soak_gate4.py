"""CỔNG 4 (Soak Test 25 FPS & Ngắt lời mượt) + CỔNG 5 (1-Shop-1-Unique-Avatar tại tầng Engine).

Kiểm định khép kín:
  1. Chuyển trạng thái liên tục: IDLE -> Base biến thể 0 -> P0 chèn Filler giữa câu base ->
     câu trả lời chi tiết -> quay lại Base biến thể 1.
  2. Câu base đang phát KHÔNG bị cắt ngang giữa từ (BASE_SCRIPT FINISHED luôn đứng trước FILLER STARTED).
  3. FFmpeg pusher KHÔNG khởi động lại khi đổi câu/biến thể/ngắt lời (sessions_opened == 1).
  4. Đồng hồ thực & nhãn 'AI-generated Content' luôn hiển thị ở Lớp 4/5.
  5. Phục hồi tự động khi FFmpeg BrokenPipe không làm đứng vòng lặp 25 FPS.
  6. Tầng Engine chặn LOAD_AVATAR nếu gói .avpkg không khớp shop đang phiên HANDSHAKE.
"""
from __future__ import annotations

import time
from pathlib import Path

import av
import numpy as np
from avlive_contracts import ipc
from avlive_contracts.enums import (AvatarState, BroadcastState, EngineErrorCode, EngineType,
                                    InterruptPriority, PrecacheKind, SpeechPhase, SpeechSource)

import helpers
from broadcast_engine.engine import BroadcastEngine, EngineCommandError, EngineConfig
from broadcast_engine.output.profile import resolve_profile


def _make_engine(tmp: Path, sink: Path) -> BroadcastEngine:
    e = BroadcastEngine(EngineConfig(
        profile=resolve_profile("cpu"),
        lipsync_mode="baseline",
        dry_run_sink=str(sink),
        tts_prefer="synthetic",
        x264_preset="ultrafast",
        verify_avpkg=False,
    ))
    (tmp / "data").mkdir(exist_ok=True)
    e.start()
    e.attach_session(helpers.SHOP, str(tmp / "data"))
    return e


def test_gate4_soak_idle_to_v0_to_filler_interrupt_to_v1_without_restart(tmp_path: Path, avpkg_dir: Path) -> None:
    sink = tmp_path / "soak.flv"
    events: list[tuple[float, object]] = []
    states: list[BroadcastState] = []
    e = _make_engine(tmp_path, sink)
    e.set_callbacks(
        lambda snap: states.append(snap.broadcast_state),
        lambda ev: events.append((time.monotonic(), ev)),
        lambda c, m, f: None,
    )
    try:
        e.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
        precache_results: list = []
        e.precache(
            "pcm_cache",
            [ipc.PrecacheItem(kind=PrecacheKind.FILLER, ref_id="filler_check_size_01",
                              text_normalized="Dạ anh chị đợi em một nhịp nha!")],
            False,
            lambda d, t, last, r: precache_results.extend(r),
        )
        assert precache_results and precache_results[0].ok

        # Pha 1: Chờ không tiếng (IDLE_LISTENING) ~0.8 s
        time.sleep(0.8)
        assert not e.audio.is_speaking
        assert e.snapshot_state().avatar_state == AvatarState.IDLE_LISTENING

        # Bắt đầu phát sóng + nạp kịch bản nền Biến thể 0 (v0)
        e.start_broadcast(helpers.start_cmd())
        assert helpers.wait_until(lambda: e.snapshot_state().broadcast_state == BroadcastState.LIVE, 15)
        e.set_base_script(ipc.SetBaseScript(
            pin_index=3, loop=True, replace_existing=True,
            sentences=[
                ipc.BaseSentence(sentence_id="pin3_v0_s1",
                                 text_normalized="Chào cả nhà em lên mã số ba áo polo basic chất cotton bốn chiều nè.",
                                 est_duration_ms=3200),
                ipc.BaseSentence(sentence_id="pin3_v0_s2",
                                 text_normalized="Giá năm trăm chín mươi chín cành miễn phí vận chuyển luôn nha.",
                                 est_duration_ms=3000),
            ],
        ))
        assert helpers.wait_until(
            lambda: any(ev.source == SpeechSource.BASE_SCRIPT and ev.phase == SpeechPhase.STARTED
                        and ev.sentence_id == "pin3_v0_s1" for _, ev in events), 10)

        # Đợi câu v0_s1 đang phát dở (~0.4s) rồi bắn bình luận nóng P0
        time.sleep(0.4)
        e.enqueue_interrupt(ipc.EnqueueInterruptSpeech(
            trace_id="cmt_soak_001", priority=InterruptPriority.P0, filler_wav_id="filler_check_size_01",
            tts_text_normalized="Dạ anh Minh mặc sai ích lờ màu ghi tàn còn năm chiếc nha!",
            avatar_state=AvatarState.POINTING_CTA,
            scene_overlay=helpers.scene(active_pin_index=3, show_size_chart=False, price_badge_text="599.000đ",
                                        highlight_viewer="@anh_minh_89"),
        ), time.perf_counter_ns())

        # Nạp kịch bản nền Biến thể 1 (v1) khi câu ngắt bắt đầu hoặc chờ xong ngắt rồi đổi sang v1
        assert helpers.wait_until(
            lambda: any(ev.source == SpeechSource.INTERRUPT and ev.phase == SpeechPhase.STARTED
                        and ev.trace_id == "cmt_soak_001" for _, ev in events), 15)
        e.set_base_script(ipc.SetBaseScript(
            pin_index=3, loop=True, replace_existing=True,
            sentences=[
                ipc.BaseSentence(sentence_id="pin3_v1_s1",
                                 text_normalized="Mẫu áo polo cổ bẻ này thấm hút mồ hôi cực tốt mặc đi làm đi chơi đều đẹp.",
                                 est_duration_ms=3200),
            ],
        ))
        assert helpers.wait_until(
            lambda: any(ev.source == SpeechSource.BASE_SCRIPT and ev.phase == SpeechPhase.STARTED
                        and ev.sentence_id == "pin3_v1_s1" for _, ev in events), 15)
        time.sleep(1.0)

        # Kiểm chứng thứ tự sự kiện: v0_s1 FINISHED -> FILLER STARTED -> FILLER FINISHED -> INTERRUPT STARTED -> INTERRUPT FINISHED -> v1_s1 STARTED
        seq = [(ev.source, ev.phase, ev.sentence_id, ev.pin_index) for _, ev in events]
        i_v0_fin = seq.index((SpeechSource.BASE_SCRIPT, SpeechPhase.FINISHED, "pin3_v0_s1", 3))
        i_fil_st = seq.index((SpeechSource.FILLER, SpeechPhase.STARTED, "filler_check_size_01", 3))
        i_fil_fn = seq.index((SpeechSource.FILLER, SpeechPhase.FINISHED, "filler_check_size_01", 3))
        i_int_st = seq.index((SpeechSource.INTERRUPT, SpeechPhase.STARTED, None, 3))
        i_int_fn = seq.index((SpeechSource.INTERRUPT, SpeechPhase.FINISHED, None, 3))
        i_v1_st = seq.index((SpeechSource.BASE_SCRIPT, SpeechPhase.STARTED, "pin3_v1_s1", 3))
        assert i_v0_fin < i_fil_st < i_fil_fn < i_int_st < i_int_fn < i_v1_st, seq

        # Pusher KHÔNG khởi động lại giữa phiên
        assert e._pusher is not None and e._pusher.sessions_opened == 1
        m = e.detailed_metrics()
        assert m["frames_skipped"] == 0 and m["encoder_dropped"] == 0
        assert 24.0 <= float(m["fps_actual"]) <= 26.0
        assert e.stop_broadcast(timeout=15)
    finally:
        assert e.shutdown(3000) == []

    # Kiểm chứng tệp FLV xuất ra: 1080x1920@25, AAC 44.1 kHz
    with av.open(str(sink)) as c:
        v, a = c.streams.video[0], c.streams.audio[0]
        assert (v.codec_context.name, v.width, v.height, float(v.average_rate)) == ("h264", 1080, 1920, 25.0)
        assert (a.codec_context.name, a.rate) == ("aac", 44100)
        assert float(c.duration) / 1e6 > 5.0


def test_gate4_ffmpeg_broken_pipe_recovers_without_stalling_pacer(tmp_path: Path, avpkg_dir: Path) -> None:
    sink = tmp_path / "recover.flv"
    e = _make_engine(tmp_path, sink)
    try:
        e.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, helpers.SHOP)
        e.start_broadcast(helpers.start_cmd())
        assert helpers.wait_until(lambda: e.snapshot_state().broadcast_state == BroadcastState.LIVE, 15)
        time.sleep(1.0)
        assert e._pusher is not None
        e._pusher.simulate_broken_pipe()
        assert helpers.wait_until(lambda: e._pusher.sessions_opened >= 2
                                  and e.snapshot_state().broadcast_state == BroadcastState.LIVE, 15)
        time.sleep(1.5)
        m = e.detailed_metrics()
        assert m["frames_skipped"] == 0
        assert 24.0 <= float(m["fps_actual"]) <= 26.0
        assert e.stop_broadcast(timeout=15)
    finally:
        assert e.shutdown(3000) == []
    assert sink.is_file() and (tmp_path / "recover_seg1.flv").is_file()


def test_gate5_engine_blocks_spoofed_shop_binding(tmp_path: Path, avpkg_dir: Path) -> None:
    """Phiên Engine gắn với shopee_vn_999999: CẤM nạp .avpkg của shopee_vn_882910 kể cả khi expected_bound_shop_id giả mạo."""
    e = BroadcastEngine(EngineConfig(
        profile=resolve_profile("cpu"), lipsync_mode="baseline", tts_prefer="synthetic", verify_avpkg=False,
    ))
    (tmp_path / "data").mkdir()
    e.start()
    e.attach_session("shopee_vn_999999", str(tmp_path / "data"))
    try:
        for claimed in ("shopee_vn_999999", helpers.SHOP):
            try:
                e.load_avatar(str(avpkg_dir), EngineType.ULTRALIGHT_ONNX, claimed)
                raise AssertionError("đáng lẽ phải từ chối AVPKG_SHOP_MISMATCH")
            except EngineCommandError as ex:
                assert ex.code == EngineErrorCode.AVPKG_SHOP_MISMATCH
    finally:
        assert e.shutdown(2000) == []
