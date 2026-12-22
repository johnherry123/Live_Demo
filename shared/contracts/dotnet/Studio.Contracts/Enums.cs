using System.Runtime.Serialization;

namespace Studio.Contracts;

/// <summary>Phiên bản hợp đồng. Đổi MAJOR khi phá vỡ tương thích (Python từ chối khung sai phiên bản).</summary>
public static class ContractVersions
{
    public const string Protocol = "1.0";
    public const string Manifest = "1.0";
}

// Giá trị [EnumMember] là WIRE VALUE — phải trùng tuyệt đối với schemas/*.json và avlive_contracts/enums.py.

public enum PriorityTier
{
    [EnumMember(Value = "P0")] P0,
    [EnumMember(Value = "P1")] P1,
    [EnumMember(Value = "P2")] P2,
    [EnumMember(Value = "IGNORE")] Ignore,
}

/// <summary>Chỉ P0/P1 được vào PriorityInterruptQueue.</summary>
public enum InterruptPriority
{
    [EnumMember(Value = "P0")] P0,
    [EnumMember(Value = "P1")] P1,
}

public enum AvatarState
{
    [EnumMember(Value = "IDLE_LISTENING")] IdleListening,
    [EnumMember(Value = "SPEAKING_NORMAL")] SpeakingNormal,
    [EnumMember(Value = "POINTING_CTA")] PointingCta,
}

public enum LoopMode
{
    [EnumMember(Value = "PING_PONG")] PingPong,
    [EnumMember(Value = "FORWARD")] Forward,
}

public enum EngineType
{
    [EnumMember(Value = "musetalk_v15_fp16")] MuseTalkV15Fp16,
    [EnumMember(Value = "ditto_trt")] DittoTrt,
    [EnumMember(Value = "ultralight_onnx")] UltralightOnnx,
}

public enum BroadcastState
{
    [EnumMember(Value = "IDLE")] Idle,
    [EnumMember(Value = "STARTING")] Starting,
    [EnumMember(Value = "LIVE")] Live,
    [EnumMember(Value = "RECONNECTING")] Reconnecting,
    [EnumMember(Value = "STOPPING")] Stopping,
    [EnumMember(Value = "STOPPED")] Stopped,
    [EnumMember(Value = "FAILED")] Failed,
}

public enum SpeechSource
{
    [EnumMember(Value = "BASE_SCRIPT")] BaseScript,
    [EnumMember(Value = "INTERRUPT")] Interrupt,
    [EnumMember(Value = "FILLER")] Filler,
    [EnumMember(Value = "DIRECTOR_WHISPER")] DirectorWhisper,
    [EnumMember(Value = "MIC_TAKEOVER")] MicTakeover,
}

public enum SpeechPhase
{
    [EnumMember(Value = "STARTED")] Started,
    [EnumMember(Value = "FINISHED")] Finished,
    [EnumMember(Value = "DROPPED")] Dropped,
}

public enum PrecacheKind
{
    [EnumMember(Value = "SCRIPT")] Script,
    [EnumMember(Value = "FILLER")] Filler,
}

public enum AckStatus
{
    [EnumMember(Value = "OK")] Ok,
    [EnumMember(Value = "REJECTED")] Rejected,
}

public enum EngineErrorCode
{
    [EnumMember(Value = "AUTH_FAILED")] AuthFailed,
    [EnumMember(Value = "PROTOCOL_ERROR")] ProtocolError,
    [EnumMember(Value = "AVPKG_INVALID")] AvpkgInvalid,
    [EnumMember(Value = "AVPKG_SHOP_MISMATCH")] AvpkgShopMismatch,
    [EnumMember(Value = "ENGINE_LOAD_FAILED")] EngineLoadFailed,
    [EnumMember(Value = "TTS_FAILED")] TtsFailed,
    [EnumMember(Value = "NVENC_UNAVAILABLE")] NvencUnavailable,
    [EnumMember(Value = "RTMP_CONNECT_FAILED")] RtmpConnectFailed,
    [EnumMember(Value = "RTMP_DISCONNECTED")] RtmpDisconnected,
    [EnumMember(Value = "FRAME_OVERRUN")] FrameOverrun,
    [EnumMember(Value = "INVALID_STATE")] InvalidState,
    [EnumMember(Value = "INTERNAL")] Internal,
}

public enum SizeTieBreak
{
    [EnumMember(Value = "LARGER_SIZE")] LargerSize,
    [EnumMember(Value = "SMALLER_SIZE")] SmallerSize,
}

public enum MediaType
{
    [EnumMember(Value = "VIDEO")] Video,
    [EnumMember(Value = "IMAGE")] Image,
}

/// <summary>Id câu đệm mà LLM được phép chọn (SRS Phụ lục C).</summary>
public enum FillerWavId
{
    [EnumMember(Value = "filler_check_size_01")] CheckSize01,
    [EnumMember(Value = "filler_check_price_01")] CheckPrice01,
    [EnumMember(Value = "filler_policy_01")] Policy01,
}

// ---- Trạng thái trong DB (CHECK constraint ở migration 0001) ----

public enum ShopStatus
{
    [EnumMember(Value = "LOGIN_REQUIRED")] LoginRequired,
    [EnumMember(Value = "ACTIVE")] Active,
    [EnumMember(Value = "SUSPENDED")] Suspended,
    [EnumMember(Value = "ARCHIVED")] Archived,
}

public enum SessionStatus
{
    [EnumMember(Value = "CREATED")] Created,
    [EnumMember(Value = "STARTING")] Starting,
    [EnumMember(Value = "LIVE")] Live,
    [EnumMember(Value = "RECONNECTING")] Reconnecting,
    [EnumMember(Value = "ENDED")] Ended,
    [EnumMember(Value = "FAILED")] Failed,
}

public enum GuardrailVerdict
{
    [EnumMember(Value = "NOT_EVALUATED")] NotEvaluated,
    [EnumMember(Value = "PASS")] Pass,
    [EnumMember(Value = "BLOCKED_INJECTION")] BlockedInjection,
    [EnumMember(Value = "BLOCKED_PRICE_MISMATCH")] BlockedPriceMismatch,
    [EnumMember(Value = "BLOCKED_BANNED_KEYWORD")] BlockedBannedKeyword,
    [EnumMember(Value = "BLOCKED_SIZE_MISMATCH")] BlockedSizeMismatch,
    [EnumMember(Value = "BLOCKED_STOCK_MISMATCH")] BlockedStockMismatch,
    [EnumMember(Value = "BLOCKED_SCHEMA")] BlockedSchema,
}

public enum FillerCategory
{
    [EnumMember(Value = "CHECK_SIZE")] CheckSize,
    [EnumMember(Value = "CHECK_PRICE")] CheckPrice,
    [EnumMember(Value = "POLICY")] Policy,
    [EnumMember(Value = "GENERIC")] Generic,
}

public enum KeywordCategory
{
    [EnumMember(Value = "OFF_PLATFORM_CONTACT")] OffPlatformContact,
    [EnumMember(Value = "OFF_PLATFORM_PAYMENT")] OffPlatformPayment,
    [EnumMember(Value = "ABSOLUTE_CLAIM")] AbsoluteClaim,
    [EnumMember(Value = "PROMPT_INJECTION")] PromptInjection,
}

public enum KeywordMatchType
{
    [EnumMember(Value = "SUBSTRING")] Substring,
    [EnumMember(Value = "REGEX")] Regex,
}

public enum KeywordAppliesTo
{
    [EnumMember(Value = "INPUT")] Input,
    [EnumMember(Value = "OUTPUT")] Output,
    [EnumMember(Value = "BOTH")] Both,
}
