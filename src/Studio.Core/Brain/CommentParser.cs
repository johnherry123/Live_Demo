using System.Globalization;
using System.Text.RegularExpressions;
using Studio.App.Text;

namespace Studio.App.Brain;

/// <summary>Rút trích số đo, mã ghim, gợi ý thân hình từ bình luận tiếng Việt (xác định, không dùng LLM).</summary>
public static partial class CommentParser
{
    // "1m75", "1m 75", "1 m 7", "1m7" (=1m70)
    [GeneratedRegex(@"(?<![\d])([12])\s?m\s?(\d{1,2})(?!\d)", RegexOptions.CultureInvariant)]
    private static partial Regex MeterCm();

    // "1m8" dạng gõ tắt đã gộp ở MeterCm; "175cm", "175 cm"
    [GeneratedRegex(@"(?<!\d)(1[3-9]\d|2[01]\d)\s?cm\b", RegexOptions.CultureInvariant)]
    private static partial Regex Centimeters();

    // "cao 175", "chieu cao 1 75" -> chỉ chấp nhận khi có từ khoá "cao"
    [GeneratedRegex(@"\bcao\s*(1[3-9]\d|2[01]\d)\b", RegexOptions.CultureInvariant)]
    private static partial Regex CaoNumber();

    // "72kg", "72 kg", "72 ky", "72 ki", "72 kilo", "72,5kg"
    [GeneratedRegex(@"(?<!\d)(\d{2,3}(?:[.,]\d)?)\s?(?:kg|kgs|ky|ki|kilo|kilogram)\b", RegexOptions.CultureInvariant)]
    private static partial Regex Kg();

    // "nang 72", "can nang 72"
    [GeneratedRegex(@"\bnang\s*(\d{2,3})\b(?!\s?(?:m|cm))", RegexOptions.CultureInvariant)]
    private static partial Regex NangNumber();

    // "ma 3", "ma so 3", "sp 3", "san pham 3", "so 3", "mau so 3" (không bắt "ma size")
    [GeneratedRegex(@"\b(?:ma|ma so|sp|san pham|so|stt)\s*(?:so\s*)?(\d{1,3})\b", RegexOptions.CultureInvariant)]
    private static partial Regex PinCode();

    private static readonly string[] BellyPhrases =
    {
        "bung", "co bung", "bung bia", "bia", "mo bung", "bung to", "bung bu", "hoi map", "map map", "to bung",
        "thich mac rong", "mac rong", "form rong", "thich rong", "rong rai", "mac thoai mai",
    };

    public static ParsedComment Parse(string rawText)
    {
        var folded = VietnameseText.Fold(rawText);
        double? height = null;
        double? weight = null;
        int? pin = null;

        var m = MeterCm().Match(folded);
        if (m.Success)
        {
            var meters = int.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture);
            var frac = m.Groups[2].Value;
            var cm = frac.Length == 1 ? int.Parse(frac, CultureInfo.InvariantCulture) * 10 : int.Parse(frac, CultureInfo.InvariantCulture);
            height = meters * 100 + cm;
        }
        else if (Centimeters().Match(folded) is { Success: true } c)
            height = int.Parse(c.Groups[1].Value, CultureInfo.InvariantCulture);
        else if (CaoNumber().Match(folded) is { Success: true } c2)
            height = int.Parse(c2.Groups[1].Value, CultureInfo.InvariantCulture);

        if (Kg().Match(folded) is { Success: true } k)
            weight = double.Parse(k.Groups[1].Value.Replace(',', '.'), CultureInfo.InvariantCulture);
        else if (NangNumber().Match(folded) is { Success: true } n)
            weight = double.Parse(n.Groups[1].Value, CultureInfo.InvariantCulture);

        if (height is < 120 or > 220) height = null;
        if (weight is < 25 or > 200) weight = null;

        if (PinCode().Match(folded) is { Success: true } p)
            pin = int.Parse(p.Groups[1].Value, CultureInfo.InvariantCulture);

        var belly = BellyPhrases.Any(b => VietnameseText.ContainsPhrase(folded, b));
        return new ParsedComment(folded, height, weight, pin, belly);
    }

    /// <summary>Tìm màu khách nhắc tới (khớp cụm dài nhất, theo ranh giới từ) trong danh sách màu của SKU.</summary>
    public static string? FindColor(string foldedText, IEnumerable<string> colors)
    {
        string? best = null;
        foreach (var color in colors)
        {
            var f = VietnameseText.Fold(color);
            if (f.Length == 0) continue;
            if (VietnameseText.ContainsPhrase(foldedText, f) && (best is null || f.Length > VietnameseText.Fold(best).Length))
                best = color;
        }
        return best;
    }
}
