using Studio.Contracts.Json;

namespace Studio.Contracts.Database;

// Hợp đồng các cột *_json của products_sku. Schema: /shared/contracts/schemas/db/*.schema.json.

public static class AliasesColumn
{
    public static List<string> Parse(string json)
    {
        var list = ContractJson.Deserialize<List<string>>(json);
        var v = new Violations();
        v.That(list.Count <= 50, "aliases", "tối đa 50 alias");
        v.That(list.Distinct(StringComparer.Ordinal).Count() == list.Count, "aliases", "không được trùng");
        foreach (var a in list) v.That(a.Length is >= 1 and <= 80, "aliases", "mỗi alias dài 1-80 ký tự");
        v.ThrowIfInvalid("aliases_json");
        return list;
    }

    public static string ToJson(IEnumerable<string> aliases) => ContractJson.Serialize(aliases.ToList());
}

public sealed record VariantStock
{
    public required long ModelId { get; init; }
    public string? Color { get; init; }
    public string? Size { get; init; }
    public required int Stock { get; init; }
    public long? PriceVnd { get; init; }
}

public sealed record VariantsStock
{
    public required long SyncedAtMs { get; init; }
    public required List<VariantStock> Variants { get; init; }

    public static VariantsStock Empty => new() { SyncedAtMs = 0, Variants = new() };

    public static VariantsStock Parse(string json)
    {
        var m = ContractJson.Deserialize<VariantsStock>(json);
        var v = new Violations();
        v.That(m.SyncedAtMs >= 0, "synced_at_ms", "phải >= 0");
        for (var i = 0; i < m.Variants.Count; i++)
        {
            var x = m.Variants[i];
            v.That(x.Stock >= 0, $"variants[{i}].stock", "phải >= 0");
            if (x.PriceVnd is { } p) v.That(p >= 0, $"variants[{i}].price_vnd", "phải >= 0");
        }
        v.ThrowIfInvalid("variants_stock_json");
        return m;
    }

    public string ToJson() => ContractJson.Serialize(this);

    /// <summary>Tổng tồn của các biến thể khớp bộ lọc (null = bỏ qua tiêu chí).</summary>
    public int StockOf(string? color, string? size) => Variants
        .Where(x => (color is null || string.Equals(x.Color, color, StringComparison.OrdinalIgnoreCase))
                    && (size is null || string.Equals(x.Size, size, StringComparison.OrdinalIgnoreCase)))
        .Sum(x => x.Stock);
}

public sealed record NumericRange
{
    public required double Min { get; init; }
    public required double Max { get; init; }
    public bool Contains(double value) => value >= Min && value <= Max;
}

public sealed record SizeRule
{
    public required string Size { get; init; }
    public required NumericRange HeightCm { get; init; }
    public required NumericRange WeightKg { get; init; }
}

public sealed record SizeChartDisplay
{
    public string? Title { get; init; }
    public required List<string> Headers { get; init; }
    public required List<List<string>> Rows { get; init; }
}

/// <summary>Ma trận size_chart_rules cho tra cứu xác định (FR-S4.2).</summary>
public sealed record SizeRules
{
    public required List<string> SizeOrder { get; init; }
    public required SizeTieBreak TieBreak { get; init; }
    public required List<SizeRule> Rules { get; init; }
    public SizeChartDisplay? Chart { get; init; }

    public static SizeRules Parse(string json)
    {
        var m = ContractJson.Deserialize<SizeRules>(json);
        var v = new Violations();
        v.That(m.SizeOrder.Count >= 1, "size_order", "cần >= 1 phần tử");
        v.That(m.SizeOrder.Distinct().Count() == m.SizeOrder.Count, "size_order", "trùng lặp");
        v.That(m.Rules.Count >= 1, "rules", "cần >= 1 rule");
        v.That(m.Rules.Select(r => r.Size).Distinct().Count() == m.Rules.Count, "rules", "size trùng lặp");
        foreach (var r in m.Rules)
        {
            v.That(m.SizeOrder.Contains(r.Size), "rules", $"size '{r.Size}' không có trong size_order");
            v.That(r.HeightCm.Min >= 0 && r.HeightCm.Max >= r.HeightCm.Min, $"rules[{r.Size}].height_cm", "khoảng không hợp lệ");
            v.That(r.WeightKg.Min >= 0 && r.WeightKg.Max >= r.WeightKg.Min, $"rules[{r.Size}].weight_kg", "khoảng không hợp lệ");
        }
        v.ThrowIfInvalid("size_rules_json");
        return m;
    }

    public string ToJson() => ContractJson.Serialize(this);
}

public sealed record BrollEntry
{
    public required string Key { get; init; }
    public string? Color { get; init; }
    public required string MediaPath { get; init; }
    public required MediaType MediaType { get; init; }
}

public sealed record BrollMap
{
    public required List<BrollEntry> Entries { get; init; }

    public static BrollMap Empty => new() { Entries = new() };

    public static BrollMap Parse(string json)
    {
        var m = ContractJson.Deserialize<BrollMap>(json);
        var v = new Violations();
        foreach (var e in m.Entries)
        {
            v.Pattern(e.Key, Patterns.AssetKey, "entries[].key");
            v.Text(e.MediaPath, "entries[].media_path");
        }
        v.That(m.Entries.Select(e => e.Key).Distinct().Count() == m.Entries.Count, "entries", "key trùng lặp");
        v.ThrowIfInvalid("broll_map_json");
        return m;
    }

    public string ToJson() => ContractJson.Serialize(this);

    public BrollEntry? Find(string? key) => key is null ? null : Entries.FirstOrDefault(e => e.Key == key);
}
