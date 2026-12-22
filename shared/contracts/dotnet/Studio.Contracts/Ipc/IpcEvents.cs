namespace Studio.Contracts.Ipc;

public sealed record HandshakeOkEvent : IpcEvent
{
    public override string Event => IpcEventNames.HandshakeOk;
    public required string EngineVersion { get; init; }
    public string? GpuName { get; init; }
    public int? VramTotalMb { get; init; }
    public required bool NvencAvailable { get; init; }
    public required List<EngineType> AvailableEngines { get; init; }
    /// <summary>Tên MemoryMappedFile của Data Plane (layout: <see cref="Preview.PreviewHeader"/>).</summary>
    public required string PreviewShmName { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.Text(EngineVersion, "engine_version");
        v.Pattern(PreviewShmName, Patterns.ShmName, "preview_shm_name");
        v.That(AvailableEngines.Distinct().Count() == AvailableEngines.Count, "available_engines", "không được trùng");
    }
}

public sealed record AckEvent : IpcEvent
{
    public override string Event => IpcEventNames.Ack;
    public required string AckMsgId { get; init; }
    public required AckStatus Status { get; init; }
    public EngineErrorCode? ErrorCode { get; init; }
    public string? Detail { get; init; }

    protected override void ValidateCore(Violations v) => v.Pattern(AckMsgId, Patterns.Uuid, "ack_msg_id");
}

public sealed record EngineStateEvent : IpcEvent
{
    public override string Event => IpcEventNames.EngineState;
    public required BroadcastState BroadcastState { get; init; }
    public required AvatarState AvatarState { get; init; }
    public string? LoadedAvatarId { get; init; }
    public EngineType? Engine { get; init; }
    public required int ReconnectAttempt { get; init; }

    protected override void ValidateCore(Violations v) => v.That(ReconnectAttempt >= 0, "reconnect_attempt", "phải >= 0");
}

public sealed record EngineStatsEvent : IpcEvent
{
    public override string Event => IpcEventNames.EngineStats;
    public required int UptimeS { get; init; }
    public required double FpsActual { get; init; }
    public required double FrameDriftMsP99 { get; init; }
    public required int FramesDropped { get; init; }
    public required int BaseQueueDepth { get; init; }
    public required int InterruptQueueDepth { get; init; }
    public required double NvencBitrateKbps { get; init; }
    public double? GpuUtilPct { get; init; }
    public int? VramUsedMb { get; init; }
    public int? TtsTtfaMs { get; init; }
    public double? AvSyncErrorMs { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.That(UptimeS >= 0 && FramesDropped >= 0 && BaseQueueDepth >= 0 && InterruptQueueDepth >= 0,
            "counters", "các bộ đếm phải >= 0");
        v.That(FpsActual >= 0 && FrameDriftMsP99 >= 0 && NvencBitrateKbps >= 0, "gauges", "các thang đo phải >= 0");
        if (GpuUtilPct is { } g) v.Range(g, "gpu_util_pct", 0, 100);
    }
}

public sealed record SpeechProgressEvent : IpcEvent
{
    public override string Event => IpcEventNames.SpeechProgress;
    public required SpeechSource Source { get; init; }
    public required SpeechPhase Phase { get; init; }
    public string? SentenceId { get; init; }
    public int? PinIndex { get; init; }
    /// <summary>Từ lúc Engine nhận lệnh tới mẫu âm thanh đầu tiên (chỉ phase STARTED).</summary>
    public int? LatencyMs { get; init; }

    protected override void ValidateCore(Violations v)
    {
        if (PinIndex is { } p) v.That(p >= 1, "pin_index", "phải >= 1");
        if (LatencyMs is { } l) v.That(l >= 0, "latency_ms", "phải >= 0");
    }
}

public sealed record PrecacheResultEvent : IpcEvent
{
    public override string Event => IpcEventNames.PrecacheResult;
    public required int DoneCount { get; init; }
    public required int TotalCount { get; init; }
    public required bool BatchDone { get; init; }
    public required List<PrecacheResultItem> Results { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.That(DoneCount >= 0, "done_count", "phải >= 0");
        v.That(TotalCount >= 1, "total_count", "phải >= 1");
        for (var i = 0; i < Results.Count; i++) Results[i].Validate(v.Scope($"results[{i}]"));
    }
}

public sealed record EngineErrorEvent : IpcEvent
{
    public override string Event => IpcEventNames.EngineError;
    public required EngineErrorCode Code { get; init; }
    public required string Message { get; init; }
    public required bool Fatal { get; init; }
    public string? RelatedMsgId { get; init; }
}

public sealed record PongEvent : IpcEvent
{
    public override string Event => IpcEventNames.Pong;
    public required string PingMsgId { get; init; }
}
