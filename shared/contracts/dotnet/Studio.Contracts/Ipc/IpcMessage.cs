using System.Text.Json.Serialization;

namespace Studio.Contracts.Ipc;

/// <summary>
/// Header chung của mọi khung IPC. Trường phân biệt (`command`/`event`) nằm ở lớp dẫn xuất.
/// </summary>
public abstract record IpcMessage
{
    public string ProtocolVersion { get; init; } = ContractVersions.Protocol;
    public string MsgId { get; init; } = Guid.NewGuid().ToString("D");
    public long SentAtMs { get; init; } = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
    public string? TraceId { get; init; }

    /// <summary>Lệnh/sự kiện bắt buộc có trace_id (xuyên suốt comment_logs.trace_id).</summary>
    [JsonIgnore] protected virtual bool RequiresTraceId => false;

    /// <summary>Tên hợp đồng (giá trị trường phân biệt) — phục vụ thông báo lỗi.</summary>
    [JsonIgnore] public abstract string Kind { get; }

    public IReadOnlyList<string> Validate()
    {
        var v = new Violations();
        v.That(ProtocolVersion == ContractVersions.Protocol, "protocol_version",
            $"chỉ hỗ trợ '{ContractVersions.Protocol}', nhận '{ProtocolVersion}'");
        v.Pattern(MsgId, Patterns.Uuid, "msg_id");
        v.That(SentAtMs >= 0, "sent_at_ms", "phải >= 0");
        if (TraceId is not null) v.Pattern(TraceId, Patterns.TraceId, "trace_id");
        else v.That(!RequiresTraceId, "trace_id", "bắt buộc với thông điệp này");
        ValidateCore(v);
        return v.Errors;
    }

    protected virtual void ValidateCore(Violations v) { }
}

/// <summary>Lệnh C# -> Python. Trường phân biệt JSON: <c>command</c>.</summary>
public abstract record IpcCommand : IpcMessage
{
    [JsonPropertyName("command")] public abstract string Command { get; }
    [JsonIgnore] public sealed override string Kind => Command;
}

/// <summary>Sự kiện Python -> C#. Trường phân biệt JSON: <c>event</c>.</summary>
public abstract record IpcEvent : IpcMessage
{
    [JsonPropertyName("event")] public abstract string Event { get; }
    [JsonIgnore] public sealed override string Kind => Event;
}

public static class IpcCommandNames
{
    public const string Handshake = "HANDSHAKE";
    public const string LoadAvatar = "LOAD_AVATAR";
    public const string PrecacheAudio = "PRECACHE_AUDIO";
    public const string SetBaseScript = "SET_BASE_SCRIPT";
    public const string StartBroadcast = "START_BROADCAST";
    public const string StopBroadcast = "STOP_BROADCAST";
    public const string EnqueueInterruptSpeech = "ENQUEUE_INTERRUPT_SPEECH";
    public const string UpdateScene = "UPDATE_SCENE";
    public const string DirectorWhisper = "DIRECTOR_WHISPER";
    public const string MicTakeover = "MIC_TAKEOVER";
    public const string SetBgm = "SET_BGM";
    public const string Ping = "PING";
    public const string Shutdown = "SHUTDOWN";
}

public static class IpcEventNames
{
    public const string HandshakeOk = "HANDSHAKE_OK";
    public const string Ack = "ACK";
    public const string EngineState = "ENGINE_STATE";
    public const string EngineStats = "ENGINE_STATS";
    public const string SpeechProgress = "SPEECH_PROGRESS";
    public const string PrecacheResult = "PRECACHE_RESULT";
    public const string EngineError = "ENGINE_ERROR";
    public const string Pong = "PONG";
}
