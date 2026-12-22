using System.Globalization;
using System.Text.RegularExpressions;
using Studio.Contracts;
using Studio.Contracts.Database;

namespace Studio.App.Text;

/// <summary>
/// Chuẩn hoá văn nói tiếng Việt cho TTS (số/giá/size/đơn vị → chữ đọc tự nhiên) và sinh/làm sạch 5 biến thể
/// kịch bản bán hàng cho từng SKU ngay trên Studio.App.
/// </summary>
public static partial class VietnameseSpeechNormalizer
{
    private static readonly string[] Digits = { "không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín" };

    [GeneratedRegex(@"(?i)(?<![\p{L}\d])(\d{1,3}(?:[.,]\d{3})+|\d+)\s*(?:đ|vnđ|vnd|đồng)\b", RegexOptions.CultureInvariant)]
    private static partial Regex PriceVndRegex();

    [GeneratedRegex(@"(?i)(?<![\p{L}\d])(\d+)\s*k\b", RegexOptions.CultureInvariant)]
    private static partial Regex PriceKRegex();

    [GeneratedRegex(@"(?i)\b([12])\s*m\s*(\d{1,2})\b", RegexOptions.CultureInvariant)]
    private static partial Regex HeightRegex();

    [GeneratedRegex(@"(?i)\b(\d{2,3})\s*kg\b", RegexOptions.CultureInvariant)]
    private static partial Regex WeightRegex();

    [GeneratedRegex(@"(?i)\bsize\s*([2-4]?x{0,2}[sml]|[sml])\b", RegexOptions.CultureInvariant)]
    private static partial Regex SizePhraseRegex();

    [GeneratedRegex(@"(?i)\bfreeship\b", RegexOptions.CultureInvariant)]
    private static partial Regex FreeshipRegex();

    [GeneratedRegex(@"(\d+)%", RegexOptions.CultureInvariant)]
    private static partial Regex PercentRegex();

    [GeneratedRegex(@"(?<![\p{L}\d])\d{1,6}(?![\p{L}\d])", RegexOptions.CultureInvariant)]
    private static partial Regex PlainNumberRegex();

    /// <summary>Chuyển văn bản bán hàng có số/ký hiệu sang khẩu ngữ đọc mượt cho VieNeu-TTS.</summary>
    public static string NormalizeForTts(string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return string.Empty;
        var s = text.Trim();
        s = FreeshipRegex().Replace(s, "miễn phí vận chuyển");
        s = PriceVndRegex().Replace(s, m =>
        {
            var clean = m.Groups[1].Value.Replace(".", "").Replace(",", "");
            return long.TryParse(clean, NumberStyles.Integer, CultureInfo.InvariantCulture, out var v)
                ? AmountToWords(v)
                : m.Value;
        });
        s = PriceKRegex().Replace(s, m =>
            long.TryParse(m.Groups[1].Value, NumberStyles.Integer, CultureInfo.InvariantCulture, out var v)
                ? NumberToWords(v) + " cành"
                : m.Value);
        s = HeightRegex().Replace(s, m =>
        {
            var mt = int.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture);
            var cm = m.Groups[2].Value.Length == 1
                ? int.Parse(m.Groups[2].Value, CultureInfo.InvariantCulture) * 10
                : int.Parse(m.Groups[2].Value, CultureInfo.InvariantCulture);
            return $"{NumberToWords(mt)} mét {NumberToWords(cm)}";
        });
        s = WeightRegex().Replace(s, m =>
            $"{NumberToWords(int.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture))} ký");
        s = SizePhraseRegex().Replace(s, m => "sai " + SizeCodeToWords(m.Groups[1].Value));
        s = PercentRegex().Replace(s, m =>
            $"{NumberToWords(int.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture))} phần trăm");
        s = PlainNumberRegex().Replace(s, m =>
            long.TryParse(m.Value, NumberStyles.Integer, CultureInfo.InvariantCulture, out var v) ? NumberToWords(v) : m.Value);
        return Regex.Replace(s, @"\s+", " ").Trim();
    }

    public static string SizeCodeToWords(string code) => code.Trim().ToUpperInvariant() switch
    {
        "XS" => "ích ét",
        "S" => "ét",
        "M" => "em",
        "L" => "lờ",
        "XL" => "ích lờ",
        "XXL" or "2XL" => "hai ích lờ",
        "3XL" => "ba ích lờ",
        "4XL" => "bốn ích lờ",
        _ => code,
    };

    public static string AmountToWords(long vnd)
    {
        if (vnd <= 0) return "không đồng";
        if (vnd >= 1_000_000)
        {
            var tr = vnd / 1_000_000;
            var nghin = (vnd % 1_000_000) / 1_000;
            return nghin > 0
                ? $"{NumberToWords(tr)} triệu {NumberToWords(nghin)} nghìn"
                : $"{NumberToWords(tr)} triệu đồng";
        }
        if (vnd >= 1_000 && vnd % 1_000 == 0)
            return $"{NumberToWords(vnd / 1_000)} cành";
        return $"{NumberToWords(vnd)} đồng";
    }

    public static string NumberToWords(long n)
    {
        if (n == 0) return "không";
        if (n < 0) return "âm " + NumberToWords(-n);
        if (n >= 1_000_000)
        {
            var m = n / 1_000_000;
            var rem = n % 1_000_000;
            return rem == 0 ? $"{NumberToWords(m)} triệu" : $"{NumberToWords(m)} triệu {NumberToWords(rem)}";
        }
        if (n >= 1_000)
        {
            var k = n / 1_000;
            var rem = n % 1_000;
            if (rem == 0) return $"{NumberToWords(k)} nghìn";
            return rem < 100
                ? $"{NumberToWords(k)} nghìn không trăm {ReadUnder100(rem, zeroTen: true)}"
                : $"{NumberToWords(k)} nghìn {ReadUnder1000(rem)}";
        }
        return ReadUnder1000(n);
    }

    private static string ReadUnder1000(long n)
    {
        var h = n / 100;
        var rem = n % 100;
        if (h == 0) return ReadUnder100(rem, zeroTen: false);
        if (rem == 0) return $"{Digits[h]} trăm";
        return $"{Digits[h]} trăm {ReadUnder100(rem, zeroTen: true)}";
    }

    private static string ReadUnder100(long n, bool zeroTen)
    {
        if (n < 10) return zeroTen ? $"linh {Digits[n]}" : Digits[n];
        var t = n / 10;
        var u = n % 10;
        if (t == 1) return u switch { 0 => "mười", 5 => "mười lăm", _ => $"mười {Digits[u]}" };
        var tens = $"{Digits[t]} mươi";
        return u switch
        {
            0 => tens,
            1 => $"{tens} mốt",
            4 => $"{tens} tư",
            5 => $"{tens} lăm",
            _ => $"{tens} {Digits[u]}",
        };
    }

    /// <summary>Loại bỏ từ khoá vi phạm chính sách sàn (Zalo, Facebook, SĐT, STK, cam kết tuyệt đối...).</summary>
    public static string SanitizeBannedWords(string text, IEnumerable<GuardrailKeywordRow> keywords)
    {
        if (string.IsNullOrWhiteSpace(text)) return string.Empty;
        var result = text;
        foreach (var k in keywords.Where(r => r.Enabled && r.Category != KeywordCategory.PromptInjection))
        {
            if (k.MatchType == KeywordMatchType.Regex)
            {
                result = Regex.Replace(result, k.Term, " ", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, TimeSpan.FromMilliseconds(200));
            }
            else if (!string.IsNullOrWhiteSpace(k.Term))
            {
                result = Regex.Replace(result, Regex.Escape(k.Term), " ", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
            }
        }
        // Xoá luôn phiên bản không dấu của các từ cấm dài >= 4 ký tự nếu tồn tại nguyên văn không dấu
        foreach (var term in new[] { "zalo", "facebook", "fb.com", "messenger", "telegram", "tiktok shop", "momo", "chuyển khoản", "chuyen khoan", "số điện thoại", "so dien thoai", "số tài khoản", "so tai khoan", "cam kết tuyệt đối", "cam kết 100%" })
        {
            result = Regex.Replace(result, Regex.Escape(term), " ", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
        }
        return Regex.Replace(result, @"[ \t]{2,}", " ").Trim();
    }

    /// <summary>Sinh 5 biến thể kịch bản bán hàng (variant 0..4) xác định từ dữ liệu SKU thật để chống lặp.</summary>
    public static IReadOnlyList<string> BuildDeterministicVariants(ProductSkuRow sku, string? hostPersona = null)
    {
        var pin = sku.PinIndex;
        var name = sku.ProductName;
        var price = VietnameseText.FormatVnd(sku.LivePrice);
        var inStockVariants = sku.VariantsStock.Variants.Where(v => v.Stock > 0).ToList();
        var colors = inStockVariants.Select(v => v.Color).Where(c => !string.IsNullOrWhiteSpace(c)).Distinct().ToList();
        var sizes = inStockVariants.Select(v => v.Size).Where(s => !string.IsNullOrWhiteSpace(s)).Distinct().ToList();
        var stockSum = inStockVariants.Sum(v => v.Stock);

        var colorNote = colors.Count > 0 ? $"đủ màu {string.Join(", ", colors.Take(4))}" : "mẫu cực đẹp";
        var sizeNote = sizes.Count > 0 ? $"đủ size {string.Join(", ", sizes.Take(5))}" : "form chuẩn dễ mặc";
        var stockHint = stockSum is > 0 and <= 12 ? $"hiện chỉ còn {stockSum} sản phẩm trong giỏ" : "hàng đang sẵn số lượng đẹp";
        var signOff = string.IsNullOrWhiteSpace(hostPersona)
            ? "anh chị bấm vào giỏ hàng áp voucher nha"
            : "mình bấm vào giỏ hàng áp voucher ủng hộ em nha";

        return new[]
        {
            $"Chào cả nhà, em giới thiệu mã số {pin} {name}, {colorNote}, {sizeNote}. Giá live hôm nay chỉ {price}, {signOff}.",
            $"Lên tiếp mã {pin} {name} cho anh chị đang tìm đồ chất lượng nè! Hiện {stockHint}, giá ưu đãi trên live đúng {price}, mình để lại chiều cao cân nặng em tư vấn size chuẩn cho ạ.",
            $"Anh chị nào mới vào phiên live xem ngay mã số {pin} {name} giúp em nhé! Form cực kỳ tôn dáng với {sizeNote}, nhấn giỏ hàng góc trái để lấy freeship ạ.",
            $"Mã số {pin} {name} là mẫu bán chạy nhất phiên hôm nay đó cả nhà, {colorNote} rất dễ phối đồ. Giá chốt live {price}, còn hàng sẵn giao ngay ạ.",
            $"Nhắc nhẹ cả nhà mã {pin} {name} đang áp mức giá live {price}, {stockHint}. Anh chị cần xem cận cảnh hay chọn size cứ bình luận chiều cao cân nặng em lên ngay nhé!",
        };
    }
}
