using Studio.Contracts;
using Studio.Contracts.Database;

namespace Studio.App.Brain;

/// <summary>Bình luận đã chuẩn hoá từ luồng WebSocket Shopee (CDP).</summary>
public sealed record ViewerComment(string ViewerName, string Text, DateTimeOffset ReceivedAt, string? ExternalId = null)
{
    /// <summary>Tên rút gọn lịch sự để MC gọi: "Nguyễn Văn Minh" → "Minh"; "anh_minh_89" giữ nguyên.</summary>
    public string ShortName
    {
        get
        {
            var n = ViewerName.Trim().TrimStart('@');
            var parts = n.Split(' ', StringSplitOptions.RemoveEmptyEntries);
            return parts.Length == 0 ? n : parts[^1];
        }
    }
}

public enum CommentIntent
{
    Ignored,
    SizeAdvice,
    ProductCode,
    StockCheck,
    PriceCheck,
    Shipping,
    Voucher,
    Policy,
    Chitchat,
}

public enum IgnoreReason
{
    None,
    PromptInjection,
    OffPlatformContact,
    OffPlatformPayment,
    Empty,
}

public sealed record TriageResult(
    PriorityTier Priority, CommentIntent Intent, IgnoreReason IgnoreReason, ParsedComment Parsed);

public sealed record ParsedComment(
    string Folded, double? HeightCm, double? WeightKg, int? PinIndex, bool BellyHint)
{
    public bool HasBodyMeasurements => HeightCm is not null || WeightKg is not null;
}

/// <summary>Một lần gọi LLM: nhiều khách cùng ý định P1 được gom lại (FR-S4.1).</summary>
public sealed record TriageBatch(
    PriorityTier Priority, CommentIntent Intent, IReadOnlyList<ViewerComment> Comments, IReadOnlyList<ParsedComment> Parsed)
{
    public IReadOnlyList<string> ViewerNames => Comments.Select(c => c.ViewerName).Distinct().ToList();
}

public enum SizeLookupStatus
{
    /// <summary>Không có số đo nào để tra.</summary>
    NeedMoreInfo,
    /// <summary>Số đo nằm trong ít nhất một khoảng của bảng size.</summary>
    Matched,
    /// <summary>Số đo ngoài mọi khoảng; trả về size gần nhất (độ tin cậy thấp).</summary>
    Approximate,
    /// <summary>Sản phẩm không có bảng size.</summary>
    NoSizeChart,
}

public sealed record SizeLookupResult(
    SizeLookupStatus Status,
    string? MatchedSize,
    string Reason,
    bool BellyHint,
    string? RequestedColor,
    bool? RequestedColorInStockForMatchedSize,
    int StockForRequested,
    IReadOnlyList<string> ColorsInStockForMatchedSize,
    IReadOnlyList<string> OutOfStockColorsForMatchedSize,
    IReadOnlyList<string> SuggestedAlternativeColors)
{
    /// <summary>true khi khách hỏi một màu cụ thể mà màu đó hết ở size đã khớp.</summary>
    public bool RequestedColorSoldOut => RequestedColorInStockForMatchedSize == false;
}

/// <summary>Bối cảnh xác thực đưa vào khối &lt;VERIFIED_SKU_CONTEXT&gt;: nguồn sự thật duy nhất mà LLM được phép dùng.</summary>
public sealed record VerifiedSkuContext(
    long SkuId,
    int PinIndex,
    string ProductName,
    long LivePriceVnd,
    VariantsStock Variants,
    SizeRules? SizeRules,
    BrollMap Broll,
    SizeLookupResult? SizeLookup,
    IReadOnlyList<long> ExtraAllowedPricesVnd)
{
    public IReadOnlyCollection<long> AllowedPrices
    {
        get
        {
            var set = new HashSet<long> { LivePriceVnd };
            foreach (var v in Variants.Variants)
                if (v.PriceVnd is { } p) set.Add(p);
            foreach (var p in ExtraAllowedPricesVnd) set.Add(p);
            return set;
        }
    }

    public IEnumerable<string> ColorNames => Variants.Variants.Select(v => v.Color).Where(c => !string.IsNullOrWhiteSpace(c))!
        .Distinct(StringComparer.OrdinalIgnoreCase)!;
}

public enum GuardrailKind
{
    Pass,
    PromptInjection,
    PriceMismatch,
    BannedKeyword,
    SizeMismatch,
    StockMismatch,
    SchemaViolation,
}

public sealed record GuardrailFinding(GuardrailKind Kind, string Detail);

public static class GuardrailMapping
{
    public static GuardrailVerdict ToVerdict(GuardrailKind kind) => kind switch
    {
        GuardrailKind.Pass => GuardrailVerdict.Pass,
        GuardrailKind.PromptInjection => GuardrailVerdict.BlockedInjection,
        GuardrailKind.PriceMismatch => GuardrailVerdict.BlockedPriceMismatch,
        GuardrailKind.BannedKeyword => GuardrailVerdict.BlockedBannedKeyword,
        GuardrailKind.SizeMismatch => GuardrailVerdict.BlockedSizeMismatch,
        GuardrailKind.StockMismatch => GuardrailVerdict.BlockedStockMismatch,
        _ => GuardrailVerdict.BlockedSchema,
    };
}
