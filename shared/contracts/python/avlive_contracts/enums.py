"""Enum dùng chung. Giá trị chuỗi (wire value) PHẢI trùng khớp tuyệt đối với
/shared/contracts/schemas/*.json và Studio.Contracts/Enums.cs."""
from __future__ import annotations

from enum import Enum

PROTOCOL_VERSION = "1.0"
MANIFEST_VERSION = "1.0"


class _StrEnum(str, Enum):
    def __str__(self) -> str:  # noqa: D105
        return self.value


class PriorityTier(_StrEnum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    IGNORE = "IGNORE"


class InterruptPriority(_StrEnum):
    """Chỉ P0/P1 được phép vào PriorityInterruptQueue."""

    P0 = "P0"
    P1 = "P1"


class AvatarState(_StrEnum):
    IDLE_LISTENING = "IDLE_LISTENING"
    SPEAKING_NORMAL = "SPEAKING_NORMAL"
    POINTING_CTA = "POINTING_CTA"


class LoopMode(_StrEnum):
    PING_PONG = "PING_PONG"
    FORWARD = "FORWARD"


class EngineType(_StrEnum):
    MUSETALK_V15_FP16 = "musetalk_v15_fp16"
    DITTO_TRT = "ditto_trt"
    ULTRALIGHT_ONNX = "ultralight_onnx"


class BroadcastState(_StrEnum):
    IDLE = "IDLE"
    STARTING = "STARTING"
    LIVE = "LIVE"
    RECONNECTING = "RECONNECTING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


class SpeechSource(_StrEnum):
    BASE_SCRIPT = "BASE_SCRIPT"
    INTERRUPT = "INTERRUPT"
    FILLER = "FILLER"
    DIRECTOR_WHISPER = "DIRECTOR_WHISPER"
    MIC_TAKEOVER = "MIC_TAKEOVER"


class SpeechPhase(_StrEnum):
    STARTED = "STARTED"
    FINISHED = "FINISHED"
    DROPPED = "DROPPED"


class PrecacheKind(_StrEnum):
    SCRIPT = "SCRIPT"
    FILLER = "FILLER"


class AckStatus(_StrEnum):
    OK = "OK"
    REJECTED = "REJECTED"


class EngineErrorCode(_StrEnum):
    AUTH_FAILED = "AUTH_FAILED"
    PROTOCOL_ERROR = "PROTOCOL_ERROR"
    AVPKG_INVALID = "AVPKG_INVALID"
    AVPKG_SHOP_MISMATCH = "AVPKG_SHOP_MISMATCH"
    ENGINE_LOAD_FAILED = "ENGINE_LOAD_FAILED"
    TTS_FAILED = "TTS_FAILED"
    NVENC_UNAVAILABLE = "NVENC_UNAVAILABLE"
    RTMP_CONNECT_FAILED = "RTMP_CONNECT_FAILED"
    RTMP_DISCONNECTED = "RTMP_DISCONNECTED"
    FRAME_OVERRUN = "FRAME_OVERRUN"
    INVALID_STATE = "INVALID_STATE"
    INTERNAL = "INTERNAL"


class SizeTieBreak(_StrEnum):
    LARGER_SIZE = "LARGER_SIZE"
    SMALLER_SIZE = "SMALLER_SIZE"


class MediaType(_StrEnum):
    VIDEO = "VIDEO"
    IMAGE = "IMAGE"


class FillerWavId(_StrEnum):
    CHECK_SIZE_01 = "filler_check_size_01"
    CHECK_PRICE_01 = "filler_check_price_01"
    POLICY_01 = "filler_policy_01"
