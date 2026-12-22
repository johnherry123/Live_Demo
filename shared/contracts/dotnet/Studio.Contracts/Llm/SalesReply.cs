using Studio.Contracts.Json;

namespace Studio.Contracts.Llm;

/// <summary>
/// Đầu ra có cấu trúc của LLM (SRS Phụ lục C). Dữ liệu CHƯA tin cậy: bắt buộc qua OutputValidator
/// (đối chiếu giá/size/tồn kho + từ cấm) trước khi sinh lệnh IPC.
/// </summary>
public sealed record SalesReply
{
    public required PriorityTier Priority { get; init; }
    public FillerWavId? FillerWavId { get; init; }
    public required string ShopeeChatReply { get; init; }
    public int? PinProductIndex { get; init; }
    public string? BrollAssetKey { get; init; }
    public required bool ShowSizeChart { get; init; }
    public required string SpokenTtsNormalized { get; init; }

    public static SalesReply Parse(string json)
    {
        var r = ContractJson.Deserialize<SalesReply>(json);
        var errors = r.Validate();
        if (errors.Count > 0) throw new ContractViolationException(nameof(SalesReply), errors);
        return r;
    }

    public IReadOnlyList<string> Validate()
    {
        var v = new Violations();
        v.Text(ShopeeChatReply, "shopee_chat_reply", 0, 140);
        if (PinProductIndex is { } p) v.That(p >= 1, "pin_product_index", "phải >= 1");
        if (BrollAssetKey is not null) v.Pattern(BrollAssetKey, Patterns.AssetKey, "broll_asset_key");
        v.Text(SpokenTtsNormalized, "spoken_tts_normalized", 0, 600);
        return v.Errors;
    }
}
