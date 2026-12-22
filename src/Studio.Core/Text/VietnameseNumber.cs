using System.Globalization;
using System.Text.RegularExpressions;

namespace Studio.App.Text;

/// <summary>
/// Phân tích số tiền trong lời thoại, cả dạng chữ lẫn chữ số:
/// "năm trăm chín mươi chín cành" → 599.000; "năm trăm chín chín cành" → 599.000; "một triệu hai trăm nghìn" → 1.200.000;
/// "599.000đ" / "599k" / "1k" / "1tr2". Dùng bởi Output Validator để đối chiếu giá AI nói với giá thật trong SQLite.
/// </summary>
public static partial class VietnameseNumber
{
    private static readonly Dictionary<string, int> Digits = new(StringComparer.Ordinal)
    {
        ["khong"] = 0, ["mot"] = 1, ["hai"] = 2, ["ba"] = 3, ["bon"] = 4, ["tu"] = 4, ["nam"] = 5, ["lam"] = 5,
        ["sau"] = 6, ["bay"] = 7, ["tam"] = 8, ["chin"] = 9,
    };

    // "cành" = nghìn (tiếng lóng livestream).
    private static readonly Dictionary<string, long> CurrencyUnits = new(StringComparer.Ordinal)
    {
        ["canh"] = 1_000, ["nghin"] = 1_000, ["ngan"] = 1_000, ["k"] = 1_000,
        ["trieu"] = 1_000_000, ["tr"] = 1_000_000, ["dong"] = 1, ["d"] = 1, ["vnd"] = 1,
    };

    private static bool IsBigUnit(string t) => t is "nghin" or "ngan" or "canh" or "trieu";

    private static bool IsNumberWord(string t) => Digits.ContainsKey(t) || t is "muoi" or "tram" or "linh" or "le";

    /// <summary>Trích mọi số tiền (VND) được đọc thành chữ trong văn bản đã <see cref="VietnameseText.Fold"/>.</summary>
    public static IReadOnlyList<long> ExtractSpokenPrices(string foldedText)
    {
        var tokens = NonAlnum().Split(foldedText).Where(t => t.Length > 0).ToArray();
        var found = new List<long>();
        var i = 0;
        while (i < tokens.Length)
        {
            if (!IsNumberWord(tokens[i])) { i++; continue; }
            var start = i;
            while (i < tokens.Length && (IsNumberWord(tokens[i]) || IsBigUnit(tokens[i]))) i++;
            var run = tokens[start..i];

            string? unit = null;
            string[] body = run;
            if (IsBigUnit(run[^1])) { unit = run[^1]; body = run[..^1]; }
            else if (i < tokens.Length && CurrencyUnits.ContainsKey(tokens[i])) { unit = tokens[i]; i++; }
            else if (run.Any(IsBigUnit)) unit = "implicit";   // "một triệu hai": đơn vị ngầm
            if (unit is null) continue;

            var value = ParseBody(body, unit);
            if (value > 0) found.Add(value);
        }
        return found;
    }

    private static long ParseBody(string[] words, string unit)
    {
        long total = 0, group = 0, lastBig = 0;
        var pending = -1;
        foreach (var w in words)
        {
            switch (w)
            {
                case "tram":
                    group += (pending < 0 ? 1 : pending) * 100L;
                    pending = -1;
                    break;
                case "muoi":
                    // "mươi" (sau chữ số 2-9) nhân 10; "mười" đứng riêng = 10
                    if (pending is >= 2 and <= 9) group += pending * 10L; else group += 10;
                    pending = -1;
                    break;
                case "linh" or "le":
                    break;
                case "nghin" or "ngan" or "canh":
                    total += (group + Math.Max(pending, 0)) * 1_000L;
                    group = 0; pending = -1; lastBig = 1_000;
                    break;
                case "trieu":
                    total += (group + Math.Max(pending, 0)) * 1_000_000L;
                    group = 0; pending = -1; lastBig = 1_000_000;
                    break;
                default:
                    if (!Digits.TryGetValue(w, out var d)) break;
                    // hai chữ số liền nhau (vd "chín chín") = chục + đơn vị
                    if (pending >= 0) group += pending * 10L;
                    pending = d;
                    break;
            }
        }
        var rest = group + Math.Max(pending, 0);
        long mult;
        if (unit == "implicit") mult = rest < 10 ? lastBig / 10 : lastBig / 1000;
        else mult = CurrencyUnits[unit];
        return total + rest * mult;
    }

    // 599.000đ | 599000 | 599k | 1k | 1tr2 | 1,5 triệu | 1 triệu
    [GeneratedRegex(
        @"(?<![\p{L}\d@_])(?<num>\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)\s*(?<unit>đ|vnđ|vnd|đồng|dong|d|k|nghìn|nghin|ngàn|ngan|cành|canh|triệu|trieu|tr)?(?<tail>\d{1,3})?(?![\p{L}\d])",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)]
    private static partial Regex DigitPrice();

    [GeneratedRegex(@"[^a-z0-9]+", RegexOptions.CultureInvariant)]
    private static partial Regex NonAlnum();

    [GeneratedRegex(@"@\S+", RegexOptions.CultureInvariant)]
    private static partial Regex Mention();

    [GeneratedRegex(@"^\d{1,3}([.,]\d{3})+$", RegexOptions.CultureInvariant)]
    private static partial Regex Grouped();

    public static IReadOnlyList<long> ExtractDigitPrices(string rawText)
    {
        // Bỏ @mention (tên khách có thể chứa số) trước khi quét.
        var text = Mention().Replace(rawText, " ");
        var found = new List<long>();
        foreach (Match m in DigitPrice().Matches(text))
        {
            var numText = m.Groups["num"].Value;
            var unit = VietnameseText.Fold(m.Groups["unit"].Value);
            var number = Grouped().IsMatch(numText)
                ? double.Parse(numText.Replace(".", "").Replace(",", ""), CultureInfo.InvariantCulture)
                : double.Parse(numText.Replace(',', '.'), CultureInfo.InvariantCulture);

            long value;
            if (unit.Length > 0 && CurrencyUnits.TryGetValue(unit, out var mult))
            {
                value = (long)Math.Round(number * mult);
                // "1tr2" = 1,2 triệu; "5k2" = 5,2 nghìn
                if (m.Groups["tail"].Success && mult >= 1_000)
                    value += long.Parse(m.Groups["tail"].Value, CultureInfo.InvariantCulture) * (mult / 10);
            }
            else if (unit.Length == 0 && !m.Groups["tail"].Success && number >= 1000) value = (long)number; // 599000 trần
            else continue; // "3 chiếc", "5 cái": không phải giá
            if (value > 0) found.Add(value);
        }
        return found;
    }
}
