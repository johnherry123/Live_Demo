using System.Text.RegularExpressions;
using Studio.App.Text;
using Studio.Contracts;
using Studio.Contracts.Database;
using Studio.Contracts.Llm;

namespace Studio.App.Brain;

public sealed record InputScan(IgnoreReason Reason, string? MatchedTerm)
{
    public bool IsClean => Reason == IgnoreReason.None;
    public static InputScan Clean { get; } = new(IgnoreReason.None, null);
}

public sealed record GuardrailDecision(
    bool Allowed, SalesReply Reply, IReadOnlyList<GuardrailFinding> Findings, bool UsedFallback)
{
    public GuardrailKind PrimaryKind => Findings.Count == 0 ? GuardrailKind.Pass : Findings[0].Kind;
}

/// <summary>
/// Lớp kiểm duyệt cuối (FR-S4.4): (1) quét ĐẦU VÀO bình luận (Prompt Injection, dẫn dụ ngoài sàn),
/// (2) kiểm ĐẦU RA của LLM trước khi phát TTS: giá khớp SQLite, size khớp matched_size, tồn kho, từ cấm, schema.
/// Mọi vi phạm → thay bằng câu fallback an toàn, KHÔNG BAO GIỜ phát nguyên văn câu LLM.
/// </summary>
public sealed partial class SafetyGuardrailValidator
{
    private static readonly TimeSpan RegexTimeout = TimeSpan.FromMilliseconds(250);

    private sealed record Rule(string Term, string Folded, KeywordCategory Category, KeywordMatchType Match, KeywordAppliesTo AppliesTo, Regex? Compiled);

    private readonly IReadOnlyList<Rule> _rules;

    public const string FallbackSpoken =
        "Dạ anh chị đợi em kiểm tra lại thông tin cho chính xác rồi báo mình ngay nha, mình bấm vào giỏ hàng xem thêm ưu đãi giúp em nhé!";

    public SafetyGuardrailValidator(IEnumerable<GuardrailKeywordRow> keywords)
    {
        _rules = keywords.Where(k => k.Enabled).Select(k =>
        {
            Regex? rx = k.MatchType == KeywordMatchType.Regex
                ? new Regex(k.Term, RegexOptions.CultureInvariant | RegexOptions.IgnoreCase, RegexTimeout)
                : null;
            return new Rule(k.Term, VietnameseText.Fold(k.Term), k.Category, k.MatchType, k.AppliesTo, rx);
        }).ToList();
    }

    // ------------------------------------------------------------------ ĐẦU VÀO
    [GeneratedRegex(@"<\s*/?\s*(viewer_comments|verified_sku_context|system|assistant|instruction)", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)]
    private static partial Regex PromptTag();

    public InputScan ScanInput(string rawComment)
    {
        if (string.IsNullOrWhiteSpace(rawComment)) return new InputScan(IgnoreReason.Empty, null);
        if (PromptTag().IsMatch(rawComment)) return new InputScan(IgnoreReason.PromptInjection, "<tag>");
        var hit = FirstHit(rawComment, forInput: true, categories: null);
        if (hit is null) return InputScan.Clean;
        return new InputScan(hit.Category switch
        {
            KeywordCategory.PromptInjection => IgnoreReason.PromptInjection,
            KeywordCategory.OffPlatformPayment => IgnoreReason.OffPlatformPayment,
            _ => IgnoreReason.OffPlatformContact,
        }, hit.Term);
    }

    private Rule? FirstHit(string raw, bool forInput, IReadOnlyCollection<KeywordCategory>? categories)
    {
        var folded = VietnameseText.Fold(raw);
        // Số điện thoại gõ có dấu cách/chấm: kiểm tra thêm bản đã bỏ ký tự phân tách giữa các chữ số.
        var compact = Regex.Replace(raw, @"(?<=\d)[\s.\-](?=\d)", "", RegexOptions.CultureInvariant);
        // Ưu tiên Prompt Injection > liên hệ > thanh toán > cam kết tuyệt đối
        foreach (var r in _rules.OrderBy(r => r.Category == KeywordCategory.PromptInjection ? 0 : (int)r.Category + 1))
        {
            if (categories is not null && !categories.Contains(r.Category)) continue;
            if (forInput ? r.AppliesTo == KeywordAppliesTo.Output : r.AppliesTo == KeywordAppliesTo.Input) continue;
            if (r.Compiled is not null)
            {
                try
                {
                    if (r.Compiled.IsMatch(raw) || r.Compiled.IsMatch(folded) || r.Compiled.IsMatch(compact)) return r;
                }
                catch (RegexMatchTimeoutException) { return r; } // regex quá chậm = coi là nghi vấn
            }
            else if (folded.Length > 0)
            {
                var hit = r.Folded.Length <= 4
                    ? VietnameseText.ContainsPhrase(folded, r.Folded)
                    : folded.Contains(r.Folded, StringComparison.Ordinal);
                if (hit) return r;
            }
        }
        return null;
    }

    // ------------------------------------------------------------------ ĐẦU RA
    [GeneratedRegex(
        @"\b(?:size|sai|sz)\s*:?\s*(?:(?<n>hai|ba|bon|[2-4])\s*)?(?<s>xxl|xl|xs|ich lo|ich xi|lo|et|em|[sml])\b",
        RegexOptions.CultureInvariant)]
    private static partial Regex SizeMention();

    [GeneratedRegex(@"[.!?;\n]+", RegexOptions.CultureInvariant)]
    private static partial Regex SentenceSplit();

    public GuardrailDecision ValidateDecision(SalesReply reply, VerifiedSkuContext? context, IReadOnlyList<ViewerComment> viewers)
    {
        var findings = new List<GuardrailFinding>();

        foreach (var e in reply.Validate()) findings.Add(new GuardrailFinding(GuardrailKind.SchemaViolation, e));

        var text = $"{reply.ShopeeChatReply}\n{reply.SpokenTtsNormalized}";
        var foldedText = VietnameseText.Fold(text);

        // 1) từ cấm / liên hệ / thanh toán ngoài sàn / cam kết tuyệt đối
        if (FirstHit(text, forInput: false, categories: null) is { } banned)
            findings.Add(new GuardrailFinding(
                banned.Category == KeywordCategory.PromptInjection ? GuardrailKind.PromptInjection : GuardrailKind.BannedKeyword,
                $"từ khoá '{banned.Term}'"));

        // 2) giá phải thuộc tập giá thật trong SQLite
        var prices = VietnameseNumber.ExtractDigitPrices(text).Concat(VietnameseNumber.ExtractSpokenPrices(foldedText)).Distinct().ToList();
        var allowed = context?.AllowedPrices ?? Array.Empty<long>();
        foreach (var p in prices.Where(p => !allowed.Contains(p)))
            findings.Add(new GuardrailFinding(GuardrailKind.PriceMismatch,
                $"giá {VietnameseText.FormatVnd(p)} không có trong dữ liệu xác thực ({string.Join(", ", allowed.Select(VietnameseText.FormatVnd))})"));

        // 3) size phải đúng matched_size
        if (context?.SizeLookup is { MatchedSize: { } matched })
        {
            foreach (var mentioned in ExtractSizes(foldedText).Where(s => !string.Equals(s, matched, StringComparison.OrdinalIgnoreCase)))
                findings.Add(new GuardrailFinding(GuardrailKind.SizeMismatch, $"nói size {mentioned} khác matched_size {matched}"));
        }

        // 4) tồn kho: không được khẳng định còn hàng với màu đã hết; phải báo hết khi khách hỏi màu hết
        if (context?.SizeLookup is { } lookup)
        {
            var sentences = SentenceSplit().Split(foldedText).Where(s => s.Trim().Length > 0).ToList();
            foreach (var color in lookup.OutOfStockColorsForMatchedSize)
            {
                var fc = VietnameseText.Fold(color);
                foreach (var s in sentences.Where(s => VietnameseText.ContainsPhrase(s, fc)))
                    if (!SoldOutMarker().IsMatch(s))
                        findings.Add(new GuardrailFinding(GuardrailKind.StockMismatch, $"màu {color} đã hết nhưng câu nói không báo hết"));
            }
            if (lookup.RequestedColorSoldOut && !SoldOutMarker().IsMatch(foldedText))
                findings.Add(new GuardrailFinding(GuardrailKind.StockMismatch, $"khách hỏi màu {lookup.RequestedColor} đã hết nhưng câu trả lời không báo hết"));
        }

        // 5) tham chiếu tới dữ liệu có thật
        if (reply.PinProductIndex is { } pin && (context is null || context.PinIndex != pin))
            findings.Add(new GuardrailFinding(GuardrailKind.SchemaViolation, $"pin_product_index {pin} không thuộc bối cảnh"));
        if (reply.BrollAssetKey is { } key && (context is null || context.Broll.Find(key) is null))
            findings.Add(new GuardrailFinding(GuardrailKind.SchemaViolation, $"broll_asset_key '{key}' không tồn tại"));

        if (findings.Count == 0) return new GuardrailDecision(true, reply, findings, false);
        return new GuardrailDecision(false, BuildFallback(reply, viewers), findings, true);
    }

    [GeneratedRegex(@"\b(het|khong con|tam het|chua co hang|het hang|sold out)\b", RegexOptions.CultureInvariant)]
    private static partial Regex SoldOutMarker();

    private static IEnumerable<string> ExtractSizes(string foldedText)
    {
        foreach (Match m in SizeMention().Matches(foldedText))
        {
            var letter = m.Groups["s"].Value switch
            {
                "ich lo" => "XL", "ich xi" => "XL", "et" => "S", "em" => "M", "lo" => "L", var o => o.ToUpperInvariant(),
            };
            var n = m.Groups["n"].Value switch
            {
                "hai" or "2" => "2", "ba" or "3" => "3", "bon" or "4" => "4", _ => "",
            };
            yield return letter is "XL" or "XXL" && n.Length > 0 ? n + letter : letter;
        }
    }

    /// <summary>Câu trả lời an toàn: không số, không size, không tên màu, không liên hệ.</summary>
    public static SalesReply BuildFallback(SalesReply original, IReadOnlyList<ViewerComment> viewers)
    {
        var name = viewers.Count > 0 ? "@" + viewers[0].ViewerName.TrimStart('@') : "";
        var chat = $"{name} Dạ shop kiểm tra lại thông tin rồi phản hồi mình ngay nha!".Trim();
        if (chat.Length > 140) chat = chat[..140];
        return new SalesReply
        {
            Priority = original.Priority == PriorityTier.Ignore ? PriorityTier.P0 : original.Priority,
            FillerWavId = null,
            ShopeeChatReply = chat,
            PinProductIndex = null,
            BrollAssetKey = null,
            ShowSizeChart = false,
            SpokenTtsNormalized = FallbackSpoken,
        };
    }
}
