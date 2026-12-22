from __future__ import annotations

import numpy as np
import pytest

from broadcast_engine import PCM_SAMPLE_RATE
from broadcast_engine.audio.cache import AudioCache
from broadcast_engine.tts import SyntheticTts, VieNeuTtsEngine, create_tts, stream_pcm44k, synthesize_pcm44k
from broadcast_engine.tts.text_utils import count_syllables, estimate_speech_seconds


def test_synthetic_duration_follows_syllable_count() -> None:
    tts = SyntheticTts()
    text = "chào cả nhà em giới thiệu mã số ba nha"            # 10 âm tiết
    pcm = tts.synthesize(text)
    assert pcm.dtype == np.int16
    secs = pcm.size / tts.sample_rate
    assert count_syllables(text) == 10
    assert secs == pytest.approx(10 / 4.5, abs=0.02)
    assert secs == pytest.approx(estimate_speech_seconds(text), abs=0.02)
    long = tts.synthesize(text + " " + text)
    assert long.size == pytest.approx(2 * pcm.size, abs=4)


def test_synthetic_has_audible_syllable_rate_envelope_and_is_deterministic() -> None:
    tts = SyntheticTts()
    text = "một hai ba bốn năm sáu bảy tám"                    # 8 âm tiết, không dấu câu
    a, b = tts.synthesize(text), tts.synthesize(text)
    assert np.array_equal(a, b)
    assert np.abs(a).max() > 5000                                 # nghe được (≈ -20 dBFS)
    frames = a[: a.size // 441 * 441].astype(np.float64).reshape(-1, 441)   # cửa sổ 10 ms
    energy = np.sqrt((frames ** 2).mean(axis=1))
    active = energy > 0.15 * energy.max()
    bursts = int(np.sum(active[1:] & ~active[:-1])) + int(active[0])
    assert bursts == 8                                            # đúng 1 xung biên độ cho mỗi âm tiết


def test_synthetic_pauses_on_punctuation_and_stream_equals_batch() -> None:
    tts = SyntheticTts()
    plain = tts.synthesize("xin chào cả nhà")
    punct = tts.synthesize("xin chào, cả nhà.")
    assert punct.size > plain.size                                # có dừng ở dấu câu
    streamed = np.concatenate(list(tts.synthesize_stream("xin chào, cả nhà. em chào mọi người")))
    assert np.array_equal(streamed, tts.synthesize("xin chào, cả nhà. em chào mọi người"))
    assert len(list(tts.synthesize_stream("một hai ba bốn năm sáu bảy tám chín mười"))) >= 3


def test_resampling_to_internal_44k() -> None:
    tts = SyntheticTts(sample_rate=22050)
    text = "một hai ba bốn năm sáu"
    pcm = synthesize_pcm44k(tts, text)
    assert pcm.dtype == np.int16
    assert pcm.size / PCM_SAMPLE_RATE == pytest.approx(6 / 4.5, abs=0.03)
    chunks = list(stream_pcm44k(tts, text))
    assert sum(c.size for c in chunks) == pytest.approx(pcm.size, abs=64)


def test_vieneu_adapter_reports_availability_honestly() -> None:
    ok, reason = VieNeuTtsEngine.is_available()
    if not ok:
        assert "vieneu" in reason
        with pytest.raises(RuntimeError, match="không khả dụng"):
            VieNeuTtsEngine()
        eng, desc = create_tts("auto")
        assert isinstance(eng, SyntheticTts) and "TEST" in desc
        eng2, desc2 = create_tts("vieneu")                           # ép VieNeu nhưng không có -> fallback có cảnh báo
        assert isinstance(eng2, SyntheticTts)
    else:  # pragma: no cover - chỉ khi người dùng đã cài vieneu
        assert VieNeuTtsEngine.is_available() == (True, "")


def test_audio_cache_hits_memory_and_disk(tmp_path) -> None:
    tts = SyntheticTts()
    c1 = AudioCache(tts, tmp_path)
    a = c1.synthesize("xin chào")
    assert c1.misses == 1
    b = c1.synthesize("xin chào")
    assert b is a and c1.hits == 1
    c2 = AudioCache(tts, tmp_path)                                   # cache mới -> đọc từ đĩa, không tổng hợp lại
    calls = tts.calls
    d = c2.synthesize("xin chào")
    assert tts.calls == calls and np.array_equal(a, d)
