"""Hợp đồng IPC Control Plane (.NET Studio.App <-> Python Broadcast.Engine) — phía Python.

Quy ước truyền tải
------------------
* WebSocket TEXT frame = 1 JSON object UTF-8. Python là server (127.0.0.1), C# là client.
* C# -> Python: trường phân biệt `command`.   Python -> C#: trường phân biệt `event`.
* Trường tuỳ chọn vắng mặt được BỎ HẲN khỏi JSON (không gửi `null`) -> dùng `dump_message`.
* `stream_key`, `auth_token` là SECRET: log bằng `redact()`.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from .enums import (PROTOCOL_VERSION, AckStatus, AvatarState, BroadcastState, EngineErrorCode,
                    EngineType, InterruptPriority, PrecacheKind, SpeechPhase, SpeechSource)

UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
TraceId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_\-]{1,64}$")]
ShopUid = Annotated[str, StringConstraints(pattern=r"^shopee_vn_[0-9]+$")]
MsgId = Annotated[str, StringConstraints(pattern=UUID_PATTERN)]
NonEmpty = Annotated[str, StringConstraints(min_length=1)]


def new_msg_id() -> str:
    return str(uuid.uuid4())


def now_ms() -> int:
    return int(time.time() * 1000)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- shared types
class SizeChartTable(_Strict):
    title: Annotated[str, StringConstraints(max_length=80)] | None = None
    headers: list[Annotated[str, StringConstraints(max_length=24)]] = Field(min_length=1, max_length=8)
    rows: list[list[Annotated[str, StringConstraints(max_length=24)]]] = Field(max_length=16)
    highlight_row_index: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check(self) -> "SizeChartTable":
        if any(len(r) > 8 for r in self.rows):
            raise ValueError("mỗi hàng tối đa 8 cột")
        if self.highlight_row_index is not None and self.highlight_row_index >= len(self.rows):
            raise ValueError("highlight_row_index vượt quá số hàng")
        return self


class SceneOverlay(_Strict):
    """Trạng thái cảnh cho Layer 2 (B-Roll / bảng size) & Layer 4 (thẻ giá, @khách)."""

    active_pin_index: int | None = Field(default=None, ge=1)
    broll_media_path: NonEmpty | None = None
    show_size_chart: bool
    size_chart: SizeChartTable | None = None
    price_badge_text: Annotated[str, StringConstraints(max_length=32)] | None = None
    highlight_viewer: Annotated[str, StringConstraints(max_length=64)] | None = None


class BaseSentence(_Strict):
    sentence_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_\-:.]{1,64}$")]
    text_normalized: str = Field(min_length=1, max_length=400)
    pcm_path: NonEmpty | None = None
    est_duration_ms: int = Field(ge=500, le=15000)


class PrecacheItem(_Strict):
    kind: PrecacheKind
    ref_id: str = Field(min_length=1, max_length=64)
    text_normalized: str = Field(min_length=1, max_length=600)


class PrecacheResultItem(_Strict):
    kind: PrecacheKind
    ref_id: NonEmpty
    ok: bool
    pcm_path: str | None = None
    duration_ms: int | None = Field(default=None, ge=1)
    text_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None
    error: str | None = None


class VideoSettings(_Strict):
    width: Literal[1080]
    height: Literal[1920]
    fps: Literal[25]
    bitrate_kbps: int = Field(ge=3800, le=4500)
    gop_seconds: Literal[2]
    nvenc_preset: Literal["p1", "p2", "p3", "p4", "p5", "p6", "p7"]


class AudioSettings(_Strict):
    sample_rate_hz: Literal[44100]
    bitrate_kbps: Literal[128]
    channels: Literal[1, 2]


class BgmSettings(_Strict):
    path: NonEmpty | None = None
    gain_db: float = Field(ge=-60, le=-20)


class ReconnectPolicy(_Strict):
    min_delay_s: int = Field(ge=1, le=10)
    max_delay_s: int = Field(ge=3, le=60)
    max_attempts: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def _order(self) -> "ReconnectPolicy":
        if self.max_delay_s < self.min_delay_s:
            raise ValueError("max_delay_s phải >= min_delay_s")
        return self


# --------------------------------------------------------------------------- header
class _Header(_Strict):
    protocol_version: Literal["1.0"] = PROTOCOL_VERSION  # type: ignore[assignment]
    msg_id: MsgId = Field(default_factory=new_msg_id)
    sent_at_ms: int = Field(default_factory=now_ms, ge=0)
    trace_id: TraceId | None = None


# --------------------------------------------------------------------------- commands (C# -> Python)
class Handshake(_Header):
    command: Literal["HANDSHAKE"] = "HANDSHAKE"
    client_name: NonEmpty
    client_version: NonEmpty
    auth_token: str = Field(min_length=32, repr=False)
    shop_profile_id: int = Field(ge=1)
    shopee_uid: ShopUid
    data_root: NonEmpty


class LoadAvatar(_Header):
    command: Literal["LOAD_AVATAR"] = "LOAD_AVATAR"
    avpkg_path: NonEmpty
    engine: EngineType
    expected_bound_shop_id: ShopUid


class PrecacheAudio(_Header):
    command: Literal["PRECACHE_AUDIO"] = "PRECACHE_AUDIO"
    cache_dir: NonEmpty
    items: list[PrecacheItem] = Field(min_length=1, max_length=500)
    overwrite: bool


class SetBaseScript(_Header):
    command: Literal["SET_BASE_SCRIPT"] = "SET_BASE_SCRIPT"
    pin_index: int | None = Field(default=None, ge=1)
    loop: bool
    replace_existing: bool
    sentences: list[BaseSentence] = Field(min_length=1, max_length=200)


class StartBroadcast(_Header):
    command: Literal["START_BROADCAST"] = "START_BROADCAST"
    rtmp_url: Annotated[str, StringConstraints(pattern=r"^rtmps?://[^\s/]+(/[^\s]*)?$")]
    stream_key: str = Field(min_length=1, repr=False)
    video: VideoSettings
    audio: AudioSettings
    bgm: BgmSettings
    reconnect: ReconnectPolicy


class StopBroadcast(_Header):
    command: Literal["STOP_BROADCAST"] = "STOP_BROADCAST"
    reason: str | None = None


class EnqueueInterruptSpeech(_Header):
    """SRS §6.3. Engine: chờ hết câu hiện tại -> phát filler (nếu có) -> TTS stream -> quay lại BaseScript."""

    command: Literal["ENQUEUE_INTERRUPT_SPEECH"] = "ENQUEUE_INTERRUPT_SPEECH"
    trace_id: TraceId  # type: ignore[assignment]  # bắt buộc với lệnh này
    priority: InterruptPriority
    filler_wav_id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")] | None = None
    tts_text_normalized: str = Field(min_length=1, max_length=800)
    avatar_state: AvatarState
    scene_overlay: SceneOverlay


class UpdateScene(_Header):
    command: Literal["UPDATE_SCENE"] = "UPDATE_SCENE"
    scene_overlay: SceneOverlay


class DirectorWhisper(_Header):
    command: Literal["DIRECTOR_WHISPER"] = "DIRECTOR_WHISPER"
    trace_id: TraceId  # type: ignore[assignment]
    tts_text_normalized: str = Field(min_length=1, max_length=400)
    scene_overlay: SceneOverlay | None = None


class MicTakeover(_Header):
    command: Literal["MIC_TAKEOVER"] = "MIC_TAKEOVER"
    enabled: bool
    input_device_id: NonEmpty | None = None


class SetBgm(_Header):
    command: Literal["SET_BGM"] = "SET_BGM"
    path: NonEmpty | None = None
    gain_db: float = Field(ge=-60, le=-20)


class Ping(_Header):
    command: Literal["PING"] = "PING"


class Shutdown(_Header):
    command: Literal["SHUTDOWN"] = "SHUTDOWN"
    grace_ms: int = Field(ge=0, le=60000)


Command = Annotated[
    Union[Handshake, LoadAvatar, PrecacheAudio, SetBaseScript, StartBroadcast, StopBroadcast,
          EnqueueInterruptSpeech, UpdateScene, DirectorWhisper, MicTakeover, SetBgm, Ping, Shutdown],
    Field(discriminator="command"),
]


# --------------------------------------------------------------------------- events (Python -> C#)
class HandshakeOk(_Header):
    event: Literal["HANDSHAKE_OK"] = "HANDSHAKE_OK"
    engine_version: NonEmpty
    gpu_name: str | None = None
    vram_total_mb: int | None = Field(default=None, ge=0)
    nvenc_available: bool
    available_engines: list[EngineType]
    preview_shm_name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.\-]{1,128}$")]


class Ack(_Header):
    event: Literal["ACK"] = "ACK"
    ack_msg_id: MsgId
    status: AckStatus
    error_code: EngineErrorCode | None = None
    detail: str | None = None


class EngineState(_Header):
    event: Literal["ENGINE_STATE"] = "ENGINE_STATE"
    broadcast_state: BroadcastState
    avatar_state: AvatarState
    loaded_avatar_id: str | None = None
    engine: EngineType | None = None
    reconnect_attempt: int = Field(ge=0)


class EngineStats(_Header):
    event: Literal["ENGINE_STATS"] = "ENGINE_STATS"
    uptime_s: int = Field(ge=0)
    fps_actual: float = Field(ge=0)
    frame_drift_ms_p99: float = Field(ge=0)
    frames_dropped: int = Field(ge=0)
    base_queue_depth: int = Field(ge=0)
    interrupt_queue_depth: int = Field(ge=0)
    nvenc_bitrate_kbps: float = Field(ge=0)
    gpu_util_pct: float | None = Field(default=None, ge=0, le=100)
    vram_used_mb: int | None = Field(default=None, ge=0)
    tts_ttfa_ms: int | None = Field(default=None, ge=0)
    av_sync_error_ms: float | None = None


class SpeechProgress(_Header):
    event: Literal["SPEECH_PROGRESS"] = "SPEECH_PROGRESS"
    source: SpeechSource
    phase: SpeechPhase
    sentence_id: str | None = None
    pin_index: int | None = Field(default=None, ge=1)
    latency_ms: int | None = Field(default=None, ge=0)


class PrecacheResult(_Header):
    event: Literal["PRECACHE_RESULT"] = "PRECACHE_RESULT"
    done_count: int = Field(ge=0)
    total_count: int = Field(ge=1)
    batch_done: bool
    results: list[PrecacheResultItem]


class EngineError(_Header):
    event: Literal["ENGINE_ERROR"] = "ENGINE_ERROR"
    code: EngineErrorCode
    message: str
    fatal: bool
    related_msg_id: str | None = None


class Pong(_Header):
    event: Literal["PONG"] = "PONG"
    ping_msg_id: str


Event = Annotated[
    Union[HandshakeOk, Ack, EngineState, EngineStats, SpeechProgress, PrecacheResult, EngineError, Pong],
    Field(discriminator="event"),
]

AnyMessage = Union[
    Handshake, LoadAvatar, PrecacheAudio, SetBaseScript, StartBroadcast, StopBroadcast,
    EnqueueInterruptSpeech, UpdateScene, DirectorWhisper, MicTakeover, SetBgm, Ping, Shutdown,
    HandshakeOk, Ack, EngineState, EngineStats, SpeechProgress, PrecacheResult, EngineError, Pong,
]

_COMMAND_ADAPTER: TypeAdapter[Any] = TypeAdapter(Command)
_EVENT_ADAPTER: TypeAdapter[Any] = TypeAdapter(Event)

SECRET_FIELDS = frozenset({"stream_key", "auth_token"})


def _to_obj(raw: str | bytes | bytearray | dict[str, Any]) -> dict[str, Any]:
    obj = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
    if not isinstance(obj, dict):
        raise ValueError("IPC frame phải là JSON object")
    return obj


def parse_command(raw: str | bytes | bytearray | dict[str, Any]) -> Any:
    """Python nhận lệnh từ C#. Ném pydantic.ValidationError / ValueError khi sai hợp đồng."""
    return _COMMAND_ADAPTER.validate_python(_to_obj(raw))


def parse_event(raw: str | bytes | bytearray | dict[str, Any]) -> Any:
    """Dùng ở phía test/mô phỏng client: parse sự kiện do Engine gửi."""
    return _EVENT_ADAPTER.validate_python(_to_obj(raw))


def parse_message(raw: str | bytes | bytearray | dict[str, Any]) -> Any:
    obj = _to_obj(raw)
    if "command" in obj:
        return _COMMAND_ADAPTER.validate_python(obj)
    if "event" in obj:
        return _EVENT_ADAPTER.validate_python(obj)
    raise ValueError("IPC frame thiếu trường phân biệt 'command' hoặc 'event'")


def message_to_dict(msg: BaseModel) -> dict[str, Any]:
    return msg.model_dump(mode="json", exclude_none=True)


def dump_message(msg: BaseModel) -> str:
    """JSON gọn (UTF-8, giữ tiếng Việt), bỏ trường None."""
    return json.dumps(message_to_dict(msg), ensure_ascii=False, separators=(",", ":"))


def redact(msg: BaseModel | dict[str, Any]) -> dict[str, Any]:
    """Bản sao an toàn để ghi log: che stream_key / auth_token."""
    d = message_to_dict(msg) if isinstance(msg, BaseModel) else dict(msg)
    return {k: ("***" if k in SECRET_FIELDS else v) for k, v in d.items()}
