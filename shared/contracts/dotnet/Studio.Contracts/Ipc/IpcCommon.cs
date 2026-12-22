namespace Studio.Contracts.Ipc;

/// <summary>Bảng quy đổi size hiển thị trên sân khấu (Layer 2).</summary>
public sealed record SizeChartTable
{
    public string? Title { get; init; }
    public required List<string> Headers { get; init; }
    public required List<List<string>> Rows { get; init; }
    public int? HighlightRowIndex { get; init; }

    public void Validate(Violations v)
    {
        v.OptText(Title, "title", 1, 80);
        v.That(Headers is { Count: >= 1 and <= 8 }, "headers", "cần 1-8 cột");
        foreach (var h in Headers ?? new()) v.That(h.Length <= 24, "headers", "mỗi tiêu đề tối đa 24 ký tự");
        v.That(Rows is { Count: <= 16 }, "rows", "tối đa 16 hàng");
        foreach (var r in Rows ?? new())
        {
            v.That(r.Count <= 8, "rows", "mỗi hàng tối đa 8 cột");
            foreach (var c in r) v.That(c.Length <= 24, "rows", "mỗi ô tối đa 24 ký tự");
        }
        if (HighlightRowIndex is { } i)
            v.That(i >= 0 && i < (Rows?.Count ?? 0), "highlight_row_index", "vượt quá số hàng");
    }
}

/// <summary>Trạng thái cảnh cho Layer 2 (B-Roll/bảng size) và Layer 4 (thẻ giá, @khách).</summary>
public sealed record SceneOverlay
{
    public int? ActivePinIndex { get; init; }
    public string? BrollMediaPath { get; init; }
    public required bool ShowSizeChart { get; init; }
    public SizeChartTable? SizeChart { get; init; }
    public string? PriceBadgeText { get; init; }
    public string? HighlightViewer { get; init; }

    public void Validate(Violations v)
    {
        if (ActivePinIndex is { } p) v.That(p >= 1, "active_pin_index", "phải >= 1");
        v.OptText(BrollMediaPath, "broll_media_path");
        v.OptText(PriceBadgeText, "price_badge_text", 1, 32);
        v.OptText(HighlightViewer, "highlight_viewer", 1, 64);
        SizeChart?.Validate(v.Scope("size_chart"));
    }
}

public sealed record BaseSentence
{
    public required string SentenceId { get; init; }
    public required string TextNormalized { get; init; }
    public string? PcmPath { get; init; }
    public required int EstDurationMs { get; init; }

    public void Validate(Violations v)
    {
        v.Pattern(SentenceId, Patterns.SentenceId, "sentence_id");
        v.Text(TextNormalized, "text_normalized", 1, 400);
        v.OptText(PcmPath, "pcm_path");
        v.Range(EstDurationMs, "est_duration_ms", 500, 15000);
    }
}

public sealed record PrecacheItem
{
    public required PrecacheKind Kind { get; init; }
    public required string RefId { get; init; }
    public required string TextNormalized { get; init; }

    public void Validate(Violations v)
    {
        v.Text(RefId, "ref_id", 1, 64);
        v.Text(TextNormalized, "text_normalized", 1, 600);
    }
}

public sealed record PrecacheResultItem
{
    public required PrecacheKind Kind { get; init; }
    public required string RefId { get; init; }
    public required bool Ok { get; init; }
    public string? PcmPath { get; init; }
    public int? DurationMs { get; init; }
    public string? TextSha256 { get; init; }
    public string? Error { get; init; }

    public void Validate(Violations v)
    {
        v.Text(RefId, "ref_id");
        if (DurationMs is { } d) v.That(d >= 1, "duration_ms", "phải >= 1");
        if (TextSha256 is not null) v.Pattern(TextSha256, Patterns.Sha256Hex, "text_sha256");
    }
}

/// <summary>CBR 3800-4500 kbps, GOP 2 giây, 1080x1920@25 (SRS FR-S2.4.2).</summary>
public sealed record VideoSettings
{
    public required int Width { get; init; }
    public required int Height { get; init; }
    public required int Fps { get; init; }
    public required int BitrateKbps { get; init; }
    public required int GopSeconds { get; init; }
    public required string NvencPreset { get; init; }

    public static VideoSettings Default => new()
    {
        Width = 1080, Height = 1920, Fps = 25, BitrateKbps = 4000, GopSeconds = 2, NvencPreset = "p4",
    };

    public void Validate(Violations v)
    {
        v.That(Width == 1080, "width", "phải = 1080");
        v.That(Height == 1920, "height", "phải = 1920");
        v.That(Fps == 25, "fps", "phải = 25 (MonotonicFramePacer 40 ms)");
        v.Range(BitrateKbps, "bitrate_kbps", 3800, 4500);
        v.That(GopSeconds == 2, "gop_seconds", "phải = 2");
        v.That(NvencPreset is "p1" or "p2" or "p3" or "p4" or "p5" or "p6" or "p7", "nvenc_preset", "phải thuộc p1..p7");
    }
}

public sealed record AudioSettings
{
    public required int SampleRateHz { get; init; }
    public required int BitrateKbps { get; init; }
    public required int Channels { get; init; }

    public static AudioSettings Default => new() { SampleRateHz = 44100, BitrateKbps = 128, Channels = 2 };

    public void Validate(Violations v)
    {
        v.That(SampleRateHz == 44100, "sample_rate_hz", "phải = 44100");
        v.That(BitrateKbps == 128, "bitrate_kbps", "phải = 128");
        v.That(Channels is 1 or 2, "channels", "phải là 1 hoặc 2");
    }
}

/// <summary>Chỉ nhạc nền không lời (royalty-free), mặc định -26 dB (SRS §1.2).</summary>
public sealed record BgmSettings
{
    public string? Path { get; init; }
    public required double GainDb { get; init; }

    public void Validate(Violations v)
    {
        v.OptText(Path, "path");
        v.Range(GainDb, "gain_db", -60, -20);
    }
}

public sealed record ReconnectPolicy
{
    public required int MinDelayS { get; init; }
    public required int MaxDelayS { get; init; }
    public required int MaxAttempts { get; init; }

    public static ReconnectPolicy Default => new() { MinDelayS = 3, MaxDelayS = 10, MaxAttempts = 100 };

    public void Validate(Violations v)
    {
        v.Range(MinDelayS, "min_delay_s", 1, 10);
        v.Range(MaxDelayS, "max_delay_s", 3, 60);
        v.Range(MaxAttempts, "max_attempts", 1, 1000);
        v.That(MaxDelayS >= MinDelayS, "max_delay_s", "phải >= min_delay_s");
    }
}
