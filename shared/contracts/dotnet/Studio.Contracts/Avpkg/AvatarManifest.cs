using System.Text.Json.Serialization;
using Studio.Contracts.Json;

namespace Studio.Contracts.Avpkg;

/// <summary>Hợp đồng `.avpkg/manifest.json` (SRS §6.2). Khoá cứng với 1 gian hàng: bound_shop_id == shop_profiles.shopee_uid.</summary>
public sealed record AvatarManifest
{
    public required string ManifestVersion { get; init; }
    public required string AvatarId { get; init; }
    public required string BoundShopId { get; init; }
    /// <summary>sha256 khuôn mặt chuẩn hoá; UNIQUE toàn hệ thống (1-Shop-1-Unique-Avatar).</summary>
    public required string FaceHash { get; init; }
    public required int[] Resolution { get; init; }
    public required int Fps { get; init; }
    public required string CompositingMode { get; init; }
    public required string FrameEncoding { get; init; }
    public required List<EngineType> SupportedEngines { get; init; }
    public required AvatarStates States { get; init; }
    public required VoiceProfile VoiceProfile { get; init; }
    public FaceMeshGate? FacemeshGate { get; init; }
    public string? MattingModel { get; init; }
    public long? CreatedAtMs { get; init; }
    public required PackageIntegrity Integrity { get; init; }

    public static AvatarManifest Parse(string json)
    {
        var m = ContractJson.Deserialize<AvatarManifest>(json);
        var errors = m.Validate();
        if (errors.Count > 0) throw new ContractViolationException(nameof(AvatarManifest), errors);
        return m;
    }

    public string ToJson() => ContractJson.Serialize(this);

    /// <summary>Kiểm tra cấu trúc + ràng buộc liên trường (tương đương pydantic model_validator).</summary>
    public IReadOnlyList<string> Validate()
    {
        var v = new Violations();
        v.That(ManifestVersion == ContractVersions.Manifest, "manifest_version", $"phải = '{ContractVersions.Manifest}'");
        v.Pattern(AvatarId, Patterns.AvatarId, "avatar_id");
        v.Pattern(BoundShopId, Patterns.ShopUid, "bound_shop_id");
        v.Pattern(FaceHash, Patterns.Sha256Hex, "face_hash");
        v.That(Resolution is { Length: 2 } && Resolution[0] == 1080 && Resolution[1] == 1920, "resolution", "phải = [1080, 1920]");
        v.That(Fps == 25, "fps", "phải = 25");
        v.That(CompositingMode == "RGBA_ALPHA_LAYER", "compositing_mode", "phải = RGBA_ALPHA_LAYER");
        v.That(FrameEncoding == "RGBA8_RAW", "frame_encoding", "phải = RGBA8_RAW");
        v.That(SupportedEngines is { Count: >= 1 }, "supported_engines", "cần >= 1 engine");
        v.That(SupportedEngines.Distinct().Count() == SupportedEngines.Count, "supported_engines", "không được trùng");
        v.That(MattingModel is null or "birefnet" or "matanyone2", "matting_model", "phải là birefnet | matanyone2");
        if (CreatedAtMs is { } c) v.That(c >= 0, "created_at_ms", "phải >= 0");

        v.That(VoiceProfile.Engine == "vieneu_tts_v3_onnx", "voice_profile.engine", "phải = vieneu_tts_v3_onnx");
        v.Text(VoiceProfile.ReferenceWav, "voice_profile.reference_wav");
        v.Range(VoiceProfile.SpeedRatio, "voice_profile.speed_ratio", 0.8, 1.3);

        var referenced = new HashSet<string>(StringComparer.Ordinal) { VoiceProfile.ReferenceWav };
        foreach (var (state, clip) in States.Enumerate())
        {
            var s = v.Scope($"states.{state}");
            clip.Validate(s);
            if (SupportedEngines.Contains(EngineType.MuseTalkV15Fp16) && string.IsNullOrEmpty(clip.VaeLatents))
                s.Add("vae_latents", "bắt buộc (engine musetalk_v15_fp16)");
            if (SupportedEngines.Contains(EngineType.DittoTrt) && string.IsNullOrEmpty(clip.MotionNpz))
                s.Add("motion_npz", "bắt buộc (engine ditto_trt)");
            foreach (var f in clip.ReferencedFiles()) referenced.Add(f);
        }

        v.That(Integrity.Algorithm == "sha256", "integrity.algorithm", "phải = sha256");
        v.That(Integrity.Files is { Count: >= 1 }, "integrity.files", "cần >= 1 tệp");
        foreach (var (path, hash) in Integrity.Files)
        {
            v.Pattern(path, Patterns.RelativePath, "integrity.files[key]");
            v.Pattern(hash, Patterns.Sha256Hex, $"integrity.files[{path}]");
        }
        var missing = referenced.Where(p => !Integrity.Files.ContainsKey(p)).OrderBy(p => p, StringComparer.Ordinal).ToList();
        v.That(missing.Count == 0, "integrity.files", "thiếu băm cho: " + string.Join(", ", missing));

        if (FacemeshGate is { } g)
        {
            v.That(g.FramesChecked >= 1 && g.FramesRejected >= 0, "facemesh_gate", "bộ đếm frame không hợp lệ");
            v.That(g.Passed, "facemesh_gate.passed", "false: gói không đủ điều kiện phát sóng");
        }
        return v.Errors;
    }

    /// <summary>POINTING_CTA vắng mặt thì rơi về SPEAKING_NORMAL.</summary>
    public StateClip ClipFor(AvatarState state) =>
        States.Enumerate().Where(t => t.State == state).Select(t => t.Clip).FirstOrDefault() ?? States.SpeakingNormal;
}

public sealed record AvatarStates
{
    [JsonPropertyName("IDLE_LISTENING")] public required StateClip IdleListening { get; init; }
    [JsonPropertyName("SPEAKING_NORMAL")] public required StateClip SpeakingNormal { get; init; }
    [JsonPropertyName("POINTING_CTA")] public StateClip? PointingCta { get; init; }

    public IEnumerable<(AvatarState State, StateClip Clip)> Enumerate()
    {
        yield return (AvatarState.IdleListening, IdleListening);
        yield return (AvatarState.SpeakingNormal, SpeakingNormal);
        if (PointingCta is not null) yield return (AvatarState.PointingCta, PointingCta);
    }
}

public sealed record StateClip
{
    public required string FramesBin { get; init; }
    public required int FrameCount { get; init; }
    public required LoopMode LoopMode { get; init; }
    public int? CrossfadeFrames { get; init; }
    public required string BboxesNpy { get; init; }
    public string? FeatherMasksNpy { get; init; }
    public string? VaeLatents { get; init; }
    public string? MotionNpz { get; init; }

    public IEnumerable<string> ReferencedFiles()
    {
        yield return FramesBin;
        yield return BboxesNpy;
        if (FeatherMasksNpy is not null) yield return FeatherMasksNpy;
        if (VaeLatents is not null) yield return VaeLatents;
        if (MotionNpz is not null) yield return MotionNpz;
    }

    public void Validate(Violations v)
    {
        v.Pattern(FramesBin, Patterns.RelativePath, "frames_bin");
        v.Pattern(BboxesNpy, Patterns.RelativePath, "bboxes_npy");
        if (FeatherMasksNpy is not null) v.Pattern(FeatherMasksNpy, Patterns.RelativePath, "feather_masks_npy");
        if (VaeLatents is not null) v.Pattern(VaeLatents, Patterns.RelativePath, "vae_latents");
        if (MotionNpz is not null) v.Pattern(MotionNpz, Patterns.RelativePath, "motion_npz");
        v.That(FrameCount >= 50, "frame_count", "tối thiểu 50 (2 giây ở 25 FPS)");
        if (CrossfadeFrames is { } cf)
        {
            v.Range(cf, "crossfade_frames", 0, 25);
            v.That(cf * 2 < FrameCount, "crossfade_frames", "quá lớn so với frame_count");
        }
    }
}

public sealed record VoiceProfile
{
    public required string Engine { get; init; }
    public required string ReferenceWav { get; init; }
    public required double SpeedRatio { get; init; }
}

public sealed record FaceMeshGate
{
    public required bool Passed { get; init; }
    public required int FramesChecked { get; init; }
    public required int FramesRejected { get; init; }
    public required double MaxAbsYawDeg { get; init; }
    public required double MaxAbsPitchDeg { get; init; }
}

public sealed record PackageIntegrity
{
    public required string Algorithm { get; init; }
    public required Dictionary<string, string> Files { get; init; }
}
