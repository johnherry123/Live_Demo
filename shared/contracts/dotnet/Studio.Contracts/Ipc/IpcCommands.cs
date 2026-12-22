namespace Studio.Contracts.Ipc;

/// <summary>Khung đầu tiên bắt buộc. Python từ chối mọi lệnh khác trước khi HANDSHAKE thành công.</summary>
public sealed record HandshakeCommand : IpcCommand
{
    public override string Command => IpcCommandNames.Handshake;
    public required string ClientName { get; init; }
    public required string ClientVersion { get; init; }
    /// <summary>SECRET. Token ngẫu nhiên do Studio.App sinh, truyền cho tiến trình Python qua biến môi trường.</summary>
    public required string AuthToken { get; init; }
    public required int ShopProfileId { get; init; }
    public required string ShopeeUid { get; init; }
    /// <summary>Thư mục gốc của shop; mọi đường dẫn tương đối trong IPC được phân giải từ đây.</summary>
    public required string DataRoot { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.Text(ClientName, "client_name");
        v.Text(ClientVersion, "client_version");
        v.Text(AuthToken, "auth_token", 32);
        v.That(ShopProfileId >= 1, "shop_profile_id", "phải >= 1");
        v.Pattern(ShopeeUid, Patterns.ShopUid, "shopee_uid");
        v.Text(DataRoot, "data_root");
    }
}

public sealed record LoadAvatarCommand : IpcCommand
{
    public override string Command => IpcCommandNames.LoadAvatar;
    public required string AvpkgPath { get; init; }
    public required EngineType Engine { get; init; }
    /// <summary>Engine so khớp với manifest.bound_shop_id; lệch => ACK REJECTED / AVPKG_SHOP_MISMATCH.</summary>
    public required string ExpectedBoundShopId { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.Text(AvpkgPath, "avpkg_path");
        v.Pattern(ExpectedBoundShopId, Patterns.ShopUid, "expected_bound_shop_id");
    }
}

public sealed record PrecacheAudioCommand : IpcCommand
{
    public override string Command => IpcCommandNames.PrecacheAudio;
    public required string CacheDir { get; init; }
    public required List<PrecacheItem> Items { get; init; }
    public required bool Overwrite { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.Text(CacheDir, "cache_dir");
        v.That(Items is { Count: >= 1 and <= 500 }, "items", "cần 1-500 phần tử");
        for (var i = 0; i < (Items?.Count ?? 0); i++) Items![i].Validate(v.Scope($"items[{i}]"));
    }
}

public sealed record SetBaseScriptCommand : IpcCommand
{
    public override string Command => IpcCommandNames.SetBaseScript;
    /// <summary>Mã ghim mà kịch bản này nói về; Engine báo lại trong SPEECH_PROGRESS để C# tự ghim giỏ.</summary>
    public int? PinIndex { get; init; }
    public required bool Loop { get; init; }
    public required bool ReplaceExisting { get; init; }
    public required List<BaseSentence> Sentences { get; init; }

    protected override void ValidateCore(Violations v)
    {
        if (PinIndex is { } p) v.That(p >= 1, "pin_index", "phải >= 1");
        v.That(Sentences is { Count: >= 1 and <= 200 }, "sentences", "cần 1-200 câu");
        for (var i = 0; i < (Sentences?.Count ?? 0); i++) Sentences![i].Validate(v.Scope($"sentences[{i}]"));
    }
}

/// <summary>Bắt đầu đẩy NVENC -> RTMP. `StreamKey` là SECRET: không log, không lưu DB.</summary>
public sealed record StartBroadcastCommand : IpcCommand
{
    public override string Command => IpcCommandNames.StartBroadcast;
    public required string RtmpUrl { get; init; }
    public required string StreamKey { get; init; }
    public required VideoSettings Video { get; init; }
    public required AudioSettings Audio { get; init; }
    public required BgmSettings Bgm { get; init; }
    public required ReconnectPolicy Reconnect { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.Pattern(RtmpUrl, Patterns.RtmpUrl, "rtmp_url");
        v.Text(StreamKey, "stream_key");
        Video.Validate(v.Scope("video"));
        Audio.Validate(v.Scope("audio"));
        Bgm.Validate(v.Scope("bgm"));
        Reconnect.Validate(v.Scope("reconnect"));
    }
}

public sealed record StopBroadcastCommand : IpcCommand
{
    public override string Command => IpcCommandNames.StopBroadcast;
    public string? Reason { get; init; }
}

/// <summary>
/// SRS §6.3. Engine: chờ hết câu hiện tại (ranh giới câu) -> phát Filler (nếu có) -> TTS stream câu trả lời
/// -> tự quay lại BaseScriptQueue.
/// </summary>
public sealed record EnqueueInterruptSpeechCommand : IpcCommand
{
    public override string Command => IpcCommandNames.EnqueueInterruptSpeech;
    protected override bool RequiresTraceId => true;
    public required InterruptPriority Priority { get; init; }
    public string? FillerWavId { get; init; }
    public required string TtsTextNormalized { get; init; }
    public required AvatarState AvatarState { get; init; }
    public required SceneOverlay SceneOverlay { get; init; }

    protected override void ValidateCore(Violations v)
    {
        if (FillerWavId is not null) v.Pattern(FillerWavId, Patterns.FillerId, "filler_wav_id");
        v.Text(TtsTextNormalized, "tts_text_normalized", 1, 800);
        SceneOverlay.Validate(v.Scope("scene_overlay"));
    }
}

public sealed record UpdateSceneCommand : IpcCommand
{
    public override string Command => IpcCommandNames.UpdateScene;
    public required SceneOverlay SceneOverlay { get; init; }
    protected override void ValidateCore(Violations v) => SceneOverlay.Validate(v.Scope("scene_overlay"));
}

/// <summary>Director Whisper (FR-S4.3): nhân viên gõ thông báo nóng, AI nói ngay ở ranh giới câu kế tiếp.</summary>
public sealed record DirectorWhisperCommand : IpcCommand
{
    public override string Command => IpcCommandNames.DirectorWhisper;
    protected override bool RequiresTraceId => true;
    public required string TtsTextNormalized { get; init; }
    public SceneOverlay? SceneOverlay { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.Text(TtsTextNormalized, "tts_text_normalized", 1, 400);
        SceneOverlay?.Validate(v.Scope("scene_overlay"));
    }
}

/// <summary>Cướp Mic người thật (FR-S4.3): giọng người điều khiển trực tiếp khẩu hình Avatar.</summary>
public sealed record MicTakeoverCommand : IpcCommand
{
    public override string Command => IpcCommandNames.MicTakeover;
    public required bool Enabled { get; init; }
    public string? InputDeviceId { get; init; }
    protected override void ValidateCore(Violations v) => v.OptText(InputDeviceId, "input_device_id");
}

public sealed record SetBgmCommand : IpcCommand
{
    public override string Command => IpcCommandNames.SetBgm;
    public string? Path { get; init; }
    public required double GainDb { get; init; }

    protected override void ValidateCore(Violations v)
    {
        v.OptText(Path, "path");
        v.Range(GainDb, "gain_db", -60, -20);
    }
}

public sealed record PingCommand : IpcCommand
{
    public override string Command => IpcCommandNames.Ping;
}

public sealed record ShutdownCommand : IpcCommand
{
    public override string Command => IpcCommandNames.Shutdown;
    public required int GraceMs { get; init; }
    protected override void ValidateCore(Violations v) => v.Range(GraceMs, "grace_ms", 0, 60000);
}
