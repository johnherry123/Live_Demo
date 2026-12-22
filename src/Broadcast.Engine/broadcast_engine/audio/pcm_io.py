"""Tiện ích PCM: đọc/ghi tệp, đổi tần số lấy mẫu, đổi kiểu dữ liệu.

PCM nội bộ của Engine: 44100 Hz, mono, int16 little-endian.
"""
from __future__ import annotations

import wave
from pathlib import Path

import av
import numpy as np

from .. import PCM_SAMPLE_RATE


def to_int16(x: np.ndarray) -> np.ndarray:
    """Chuyển mảng âm thanh bất kỳ về int16 mono (float giả định trong [-1, 1])."""
    a = np.asarray(x)
    if a.ndim > 1:
        a = a.reshape(a.shape[0], -1).mean(axis=1) if a.shape[0] >= a.shape[-1] else a.mean(axis=0)
    if a.dtype == np.int16:
        return np.ascontiguousarray(a)
    if np.issubdtype(a.dtype, np.floating):
        return np.ascontiguousarray(np.clip(a, -1.0, 1.0) * 32767.0).astype(np.int16)
    if np.issubdtype(a.dtype, np.integer):
        return np.ascontiguousarray(np.clip(a, -32768, 32767)).astype(np.int16)
    raise TypeError(f"kiểu âm thanh không hỗ trợ: {a.dtype}")


class StreamResampler:
    """Bộ đổi tần số có trạng thái (swresample) cho luồng PCM int16 mono."""

    def __init__(self, src_rate: int, dst_rate: int = PCM_SAMPLE_RATE) -> None:
        self.src_rate = src_rate
        self.dst_rate = dst_rate
        self._rs: av.AudioResampler | None = None
        if src_rate != dst_rate:
            self._rs = av.AudioResampler(format="s16", layout="mono", rate=dst_rate)

    def _frames_to_array(self, frames: list[av.AudioFrame]) -> np.ndarray:
        parts = [f.to_ndarray().reshape(-1) for f in frames if f is not None]
        if not parts:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(parts).astype(np.int16, copy=False)

    def process(self, chunk: np.ndarray) -> np.ndarray:
        chunk = to_int16(chunk)
        if self._rs is None or chunk.size == 0:
            return chunk
        frame = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = self.src_rate
        return self._frames_to_array(self._rs.resample(frame))

    def flush(self) -> np.ndarray:
        if self._rs is None:
            return np.zeros(0, dtype=np.int16)
        return self._frames_to_array(self._rs.resample(None))


def resample_int16(x: np.ndarray, src_rate: int, dst_rate: int = PCM_SAMPLE_RATE) -> np.ndarray:
    rs = StreamResampler(src_rate, dst_rate)
    if src_rate == dst_rate:
        return to_int16(x)
    return np.concatenate([rs.process(x), rs.flush()])


def decode_audio_file(path: str | Path, target_rate: int = PCM_SAMPLE_RATE) -> np.ndarray:
    """Giải mã tệp âm thanh bất kỳ mà FFmpeg hiểu (wav/mp3/flac/...) -> int16 mono ``target_rate``."""
    out: list[np.ndarray] = []
    rs = av.AudioResampler(format="s16", layout="mono", rate=target_rate)
    with av.open(str(path)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError(f"không có luồng âm thanh trong {path}")
        for frame in container.decode(stream):
            for f in rs.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
        for f in rs.resample(None):
            out.append(f.to_ndarray().reshape(-1))
    if not out:
        return np.zeros(0, dtype=np.int16)
    return np.concatenate(out).astype(np.int16, copy=False)


def read_pcm_file(path: str | Path) -> np.ndarray:
    """``.pcm``/``.raw`` = int16 LE mono 44.1 kHz thô; còn lại giải mã bằng FFmpeg."""
    p = Path(path)
    if p.suffix.lower() in (".pcm", ".raw"):
        data = p.read_bytes()
        return np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2").astype(np.int16, copy=True)
    return decode_audio_file(p)


def write_pcm_file(path: str | Path, pcm: np.ndarray) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(to_int16(pcm).astype("<i2", copy=False).tobytes())
    tmp.replace(p)


def write_wav_file(path: str | Path, pcm: np.ndarray, rate: int = PCM_SAMPLE_RATE) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(to_int16(pcm).astype("<i2", copy=False).tobytes())
    tmp.replace(p)


def duration_ms(n_samples: int, rate: int = PCM_SAMPLE_RATE) -> int:
    return int(round(n_samples * 1000 / rate))
