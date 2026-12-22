using Studio.App.Text;
using Studio.Contracts;
using Studio.Contracts.Database;
using Studio.Contracts.Json;

namespace Studio.App.Brain;

/// <summary>
/// Tra cứu size + tồn kho XÁC ĐỊNH (FR-S4.2): chiều cao/cân nặng → size theo ma trận size_rules_json, rồi kiểm tra
/// tồn kho từng màu của size đó. Kết quả được đưa vào &lt;VERIFIED_SKU_CONTEXT&gt;; LLM chỉ được diễn đạt lại.
/// </summary>
public static class DeterministicSizeLookup
{
    public static SizeLookupResult Resolve(
        SizeRules? rules, VariantsStock stock, double? heightCm, double? weightKg, string? requestedColor, bool bellyHint = false)
    {
        if (rules is null)
        {
            return Build(SizeLookupStatus.NoSizeChart, null, "Sản phẩm không có bảng size.", bellyHint, requestedColor, stock, null);
        }
        if (heightCm is null && weightKg is null)
            return Build(SizeLookupStatus.NeedMoreInfo, null, "Chưa có chiều cao/cân nặng của khách.", bellyHint, requestedColor, stock, rules);

        var byHeight = heightCm is { } h ? rules.Rules.Where(r => r.HeightCm.Contains(h)).ToList() : new List<SizeRule>();
        var byWeight = weightKg is { } w ? rules.Rules.Where(r => r.WeightKg.Contains(w)).ToList() : new List<SizeRule>();

        string size;
        SizeLookupStatus status;
        string reason;

        if (heightCm is not null && weightKg is not null)
        {
            var both = byHeight.Intersect(byWeight).ToList();
            if (both.Count > 0)
            {
                size = Pick(both.Select(r => r.Size), rules);
                status = SizeLookupStatus.Matched;
                reason = $"Khớp cả chiều cao {heightCm:0} cm và cân nặng {weightKg:0.#} kg.";
            }
            else
            {
                var hBest = byHeight.Count > 0 ? Pick(byHeight.Select(r => r.Size), rules) : Nearest(rules, heightCm, null);
                var wBest = byWeight.Count > 0 ? Pick(byWeight.Select(r => r.Size), rules) : Nearest(rules, null, weightKg);
                size = Pick(new[] { hBest, wBest }, rules);
                status = byHeight.Count > 0 || byWeight.Count > 0 ? SizeLookupStatus.Matched : SizeLookupStatus.Approximate;
                reason = $"Chiều cao gợi ý {hBest}, cân nặng gợi ý {wBest}; chọn theo quy tắc {Wire.Of(rules.TieBreak)}.";
            }
        }
        else
        {
            var set = heightCm is not null ? byHeight : byWeight;
            if (set.Count > 0)
            {
                size = Pick(set.Select(r => r.Size), rules);
                status = SizeLookupStatus.Matched;
                reason = heightCm is not null ? $"Chỉ có chiều cao {heightCm:0} cm." : $"Chỉ có cân nặng {weightKg:0.#} kg.";
            }
            else
            {
                size = Nearest(rules, heightCm, weightKg);
                status = SizeLookupStatus.Approximate;
                reason = "Số đo nằm ngoài bảng size, chọn size gần nhất.";
            }
        }
        return Build(status, size, reason, bellyHint, requestedColor, stock, rules);
    }

    /// <summary>Chọn 1 size trong tập ứng viên theo tie_break và size_order.</summary>
    private static string Pick(IEnumerable<string> candidates, SizeRules rules)
    {
        var list = candidates.Distinct().ToList();
        int Index(string s) => rules.SizeOrder.IndexOf(s);
        return rules.TieBreak == SizeTieBreak.LargerSize
            ? list.OrderByDescending(Index).First()
            : list.OrderBy(Index).First();
    }

    private static string Nearest(SizeRules rules, double? h, double? w)
    {
        static double Dist(NumericRange r, double v) => v < r.Min ? r.Min - v : v > r.Max ? v - r.Max : 0;
        var scored = rules.Rules
            .Select(r => (r.Size, D: (h is { } hh ? Dist(r.HeightCm, hh) : 0) + (w is { } ww ? Dist(r.WeightKg, ww) : 0)))
            .ToList();
        var min = scored.Min(s => s.D);
        return Pick(scored.Where(s => Math.Abs(s.D - min) < 1e-9).Select(s => s.Size), rules);
    }

    private static SizeLookupResult Build(
        SizeLookupStatus status, string? size, string reason, bool belly, string? requestedColor, VariantsStock stock, SizeRules? _)
    {
        var buckets = ColorBuckets(stock, size);
        var inStock = buckets.Where(b => b.Stock > 0).OrderByDescending(b => b.Stock).Select(b => b.Color).ToList();
        var soldOut = buckets.Where(b => b.Stock == 0).Select(b => b.Color).ToList();

        bool? requestedInStock = null;
        var requestedStock = 0;
        var alternatives = new List<string>();
        if (requestedColor is not null)
        {
            var hit = buckets.FirstOrDefault(b => string.Equals(VietnameseText.Fold(b.Color), VietnameseText.Fold(requestedColor), StringComparison.Ordinal));
            if (hit.Color is not null)
            {
                requestedStock = hit.Stock;
                requestedInStock = hit.Stock > 0;
            }
            else
            {
                requestedInStock = false;   // màu khách hỏi không có ở size này
            }
            if (requestedInStock != true)
                alternatives = inStock.Where(c => !string.Equals(VietnameseText.Fold(c), VietnameseText.Fold(requestedColor), StringComparison.Ordinal)).ToList();
        }
        return new SizeLookupResult(status, size, reason, belly, requestedColor, requestedInStock, requestedStock, inStock, soldOut, alternatives);
    }

    /// <summary>Tồn theo màu cho một size (size = null: gộp mọi size).</summary>
    private static List<(string Color, int Stock)> ColorBuckets(VariantsStock stock, string? size) =>
        stock.Variants
            .Where(v => !string.IsNullOrWhiteSpace(v.Color))
            .Where(v => size is null || v.Size is null || string.Equals(v.Size, size, StringComparison.OrdinalIgnoreCase))
            .GroupBy(v => v.Color!, StringComparer.OrdinalIgnoreCase)
            .Select(g => (g.Key, g.Sum(v => v.Stock)))
            .ToList();
}
