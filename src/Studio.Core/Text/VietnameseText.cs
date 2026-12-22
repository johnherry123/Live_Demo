using System.Text;

namespace Studio.App.Text;

/// <summary>
/// Chuẩn hoá văn bản tiếng Việt để so khớp xác định: chữ thường, bỏ dấu (kể cả đ→d), gộp khoảng trắng.
/// Tự cài đặt bảng ký tự (không dùng string.Normalize) để kết quả không phụ thuộc ICU/InvariantGlobalization.
/// </summary>
public static class VietnameseText
{
    private static readonly Dictionary<char, char> Map = BuildMap();

    private static Dictionary<char, char> BuildMap()
    {
        var groups = new (char Plain, string Variants)[]
        {
            ('a', "àáạảãâầấậẩẫăằắặẳẵ"),
            ('e', "èéẹẻẽêềếệểễ"),
            ('i', "ìíịỉĩ"),
            ('o', "òóọỏõôồốộổỗơờớợởỡ"),
            ('u', "ùúụủũưừứựửữ"),
            ('y', "ỳýỵỷỹ"),
            ('d', "đ"),
        };
        var map = new Dictionary<char, char>();
        foreach (var (plain, variants) in groups)
        {
            foreach (var c in variants)
            {
                map[c] = plain;
                map[char.ToUpperInvariant(c)] = plain;
            }
        }
        return map;
    }

    /// <summary>"Bỏ qua LỆNH Đen" → "bo qua lenh den".</summary>
    public static string Fold(string? s)
    {
        if (string.IsNullOrEmpty(s)) return string.Empty;
        var sb = new StringBuilder(s.Length);
        var lastSpace = true;
        foreach (var raw in s)
        {
            // Dấu kết hợp (U+0300–U+036F) xuất hiện khi văn bản ở dạng NFD: bỏ qua.
            if (raw is >= '\u0300' and <= '\u036F') continue;
            var c = Map.TryGetValue(raw, out var mapped) ? mapped : char.ToLowerInvariant(raw);
            if (char.IsWhiteSpace(c))
            {
                if (!lastSpace) sb.Append(' ');
                lastSpace = true;
            }
            else
            {
                sb.Append(c);
                lastSpace = false;
            }
        }
        return sb.ToString().TrimEnd();
    }

    /// <summary>Có chứa cụm từ nguyên vẹn (ranh giới từ) trong chuỗi đã Fold.</summary>
    public static bool ContainsPhrase(string folded, string foldedPhrase)
    {
        if (foldedPhrase.Length == 0) return false;
        var i = 0;
        while ((i = folded.IndexOf(foldedPhrase, i, StringComparison.Ordinal)) >= 0)
        {
            var before = i == 0 || !char.IsLetterOrDigit(folded[i - 1]);
            var end = i + foldedPhrase.Length;
            var after = end >= folded.Length || !char.IsLetterOrDigit(folded[end]);
            if (before && after) return true;
            i++;
        }
        return false;
    }

    /// <summary>Định dạng tiền VND kiểu Việt Nam: 599000 → "599.000đ".</summary>
    public static string FormatVnd(long amount) =>
        amount.ToString("#,##0", System.Globalization.CultureInfo.InvariantCulture).Replace(',', '.') + "đ";
}
