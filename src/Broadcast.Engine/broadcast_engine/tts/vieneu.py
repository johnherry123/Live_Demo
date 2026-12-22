"""Adapter VieNeu-TTS (Apache-2.0, https://github.com/pnnbao97/VieNeu-TTS).

API đã được ĐỐI CHIẾU với README chính thức của gói PyPI ``vieneu`` 3.9.0
(https://pypi.org/project/vieneu/, đọc qua PyPI JSON API ngày phát triển):

    from vieneu import Vieneu
    tts = Vieneu(backend="onnx")                 # CPU/ONNX, không cần torch; mặc định v3 Turbo 48 kHz
    audio = tts.infer("Xin chào", voice="Hải Đăng")            # preset voice theo tên
    audio = tts.infer("...", ref_audio="voice.wav", denoise=True)  # nhân bản giọng từ clip 3-8 s
    for chunk in tts.infer_stream("...", voice="..."):         # np.float32 @ 48 kHz
        ...
    tts.list_preset_voices()  -> [(label, voice_id), ...]

Những gì README KHÔNG nêu (nên adapter không giả định): thuộc tính tên của sample-rate trên đối tượng
và dtype chính xác của ``infer`` -> adapter dùng 48000 Hz (v3 Turbo, theo bảng "Model Overview")
và chuyển mọi dtype (float/int) về int16 qua ``to_int16``.

KHÔNG có trọng số mô hình / gói ``vieneu`` trên máy phát triển này (chưa cài; mô hình tải từ
HuggingFace khi khởi tạo) nên adapter CHƯA được chạy thật ở đây -> ``is_available()`` trả
(False, lý do) và Engine dùng ``SyntheticTts``.
"""
from __future__ import annotations

import importlib.util
import logging
from typing import Any, Iterator

import numpy as np

from ..audio.pcm_io import to_int16

log = logging.getLogger("broadcast_engine.tts.vieneu")

#: v3 Turbo (mặc định) = 48 kHz theo README; v3 Nano = 24 kHz.
VIENEU_TURBO_SAMPLE_RATE = 48000
VIENEU_NANO_SAMPLE_RATE = 24000


class VieNeuTtsEngine:
    """Bọc ``vieneu.Vieneu`` (ONNX/CPU). Chỉ dùng các phương thức đã nêu trong README."""

    name = "VieNeu-TTS"
    is_test_voice = False

    def __init__(self, *, voice: str | None = None, ref_audio: str | None = None, mode: str | None = None,
                 precision: str | None = None) -> None:
        ok, reason = self.is_available()
        if not ok:
            raise RuntimeError(f"VieNeu-TTS không khả dụng: {reason}")
        from vieneu import Vieneu  # type: ignore[import-not-found]  # noqa: PLC0415

        kwargs: dict[str, Any] = {"backend": "onnx"}
        if mode:
            kwargs["mode"] = mode          # "v3nano" theo README
        if precision:
            kwargs["precision"] = precision  # "int8" theo README (cần CPU VNNI)
        self._tts = Vieneu(**kwargs)
        self._voice = voice
        self._ref_audio = ref_audio
        self.sample_rate = VIENEU_NANO_SAMPLE_RATE if mode == "v3nano" else VIENEU_TURBO_SAMPLE_RATE
        self.backend_desc = f"onnx/cpu, {self.sample_rate} Hz"

    @staticmethod
    def is_available() -> tuple[bool, str]:
        """(True, '') nếu gói ``vieneu`` import được; ngược lại (False, lý do chính xác)."""
        if importlib.util.find_spec("vieneu") is None:
            return False, ("gói Python 'vieneu' chưa được cài (pip install vieneu; cần tải trọng số mô hình "
                           "từ HuggingFace lần đầu) — API chưa được xác minh bằng cách chạy thật trên máy này")
        return True, ""

    def _kw(self) -> dict[str, Any]:
        if self._ref_audio:
            return {"ref_audio": self._ref_audio, "denoise": True}
        if self._voice:
            return {"voice": self._voice}
        return {}

    def synthesize(self, text: str) -> np.ndarray:
        audio = self._tts.infer(text, **self._kw())
        return to_int16(np.asarray(audio))

    def synthesize_stream(self, text: str) -> Iterator[np.ndarray]:
        for chunk in self._tts.infer_stream(text, **self._kw()):
            yield to_int16(np.asarray(chunk))
