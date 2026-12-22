using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using Studio.Contracts.Database;

namespace Studio.App.Cdp;

public sealed record ShopeeComment(string ViewerName, string Text, string? ExternalId, long? TimestampMs);

public sealed record ShopeeCartItem(
    long ItemId, int PinIndex, string Name, long PriceVnd, IReadOnlyList<VariantStock> Variants);

public sealed record StreamCredentials(string RtmpUrl, string StreamKey)
{
    // Không để lộ stream key khi in/ghi log record này.
    public override string ToString() => $"StreamCredentials {{ RtmpUrl = {RtmpUrl}, StreamKey = *** }}";
}

/// <summary>
/// Diễn giải JSON bắt được từ phiên Shopee Live (HTTP response + khung WebSocket) thành đối tượng nghiệp vụ.
///
/// QUAN TRỌNG — chưa kiểm chứng với lưu lượng Shopee thật: không thể đăng nhập Shopee trong môi trường phát triển nên tên trường
/// thật chưa được xác nhận. Bộ diễn giải duyệt cây JSON theo ĐẶC TRƯNG cấu trúc (đối tượng có item_id + tên + giá + models/stock;
/// đối tượng có nội dung + tên người dùng; chuỗi rtmp://) và chấp nhận nhiều tên trường (xem hằng số bên dưới). Khi Shopee đổi tên
/// trường chỉ cần bổ sung vào các danh sách này; <see cref="CdpTrafficRecorder"/> ghi lại payload thật để hiệu chỉnh.
/// </summary>
public static class ShopeePayloadInterpreter
{
    private static readonly string[] CommentTextKeys = { "content", "text", "msg", "message", "comment", "comment_content", "chat_content" };
    private static readonly string[] UserKeys = { "username", "user_name", "nickname", "nick_name", "display_name", "uname", "name" };
    private static readonly string[] CommentIdKeys = { "msg_id", "message_id", "comment_id", "id", "uuid" };
    private static readonly string[] TimeKeys = { "timestamp", "ts", "create_time", "send_time", "time", "ctime" };

    private static readonly string[] ItemIdKeys = { "item_id", "itemid", "itemId" };
    private static readonly string[] ItemNameKeys = { "name", "title", "item_name" };
    private static readonly string[] PriceKeys = { "live_price", "promotion_price", "price", "price_min", "current_price", "min_price" };
    private static readonly string[] PinKeys = { "pin_index", "pin_no", "sort_order", "order", "position", "index" };
    private static readonly string[] ModelListKeys = { "models", "model_list", "variants", "sku_list", "skus" };
    private static readonly string[] ModelIdKeys = { "model_id", "modelid", "modelId", "sku_id" };
    private static readonly string[] StockKeys = { "stock", "current_stock", "normal_stock", "quantity", "available_stock" };
    private static readonly string[] KeyKeys = { "stream_key", "streamKey", "push_key", "pushKey", "key" };

    // ------------------------------------------------------------------ chung
    private static IEnumerable<JsonObject> Objects(JsonNode? node, int depth = 0)
    {
        if (node is null || depth > 14) yield break;
        if (node is JsonObject o)
        {
            yield return o;
            foreach (var (_, v) in o)
            {
                // chuỗi chứa JSON lồng (WebSocket thường bọc "data": "{...}")
                var inner = v is JsonValue jv && jv.TryGetValue<string>(out var s) ? TryParseEmbedded(s) : v;
                foreach (var x in Objects(inner, depth + 1)) yield return x;
            }
        }
        else if (node is JsonArray a)
        {
            foreach (var v in a)
                foreach (var x in Objects(v, depth + 1)) yield return x;
        }
    }

    private static JsonNode? TryParseEmbedded(string s)
    {
        s = s.Trim();
        if (s.Length < 2 || s.Length > 2_000_000 || (s[0] != '{' && s[0] != '[')) return null;
        try { return JsonNode.Parse(s); } catch (JsonException) { return null; }
    }

    public static JsonNode? ParseJson(string text)
    {
        try { return JsonNode.Parse(text); } catch (JsonException) { return null; }
    }

    private static string? Str(JsonObject o, string[] keys)
    {
        foreach (var k in keys)
            if (o.TryGetPropertyValue(k, out var v) && v is JsonValue jv)
            {
                if (jv.TryGetValue<string>(out var s) && !string.IsNullOrWhiteSpace(s)) return s;
                if (jv.TryGetValue<long>(out var l)) return l.ToString(CultureInfo.InvariantCulture);
            }
        return null;
    }

    private static long? Long(JsonObject o, string[] keys)
    {
        foreach (var k in keys)
            if (o.TryGetPropertyValue(k, out var v) && v is JsonValue jv)
            {
                if (jv.TryGetValue<long>(out var l)) return l;
                if (jv.TryGetValue<double>(out var d)) return (long)d;
                if (jv.TryGetValue<string>(out var s) && long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out var p)) return p;
            }
        return null;
    }

    // ------------------------------------------------------------------ bình luận
    public static IReadOnlyList<ShopeeComment> ParseComments(JsonNode? root)
    {
        var list = new List<ShopeeComment>();
        foreach (var o in Objects(root))
        {
            var text = Str(o, CommentTextKeys);
            if (text is null) continue;
            var user = Str(o, UserKeys.Where(k => k != "name").ToArray());
            if (user is null && o.TryGetPropertyValue("user", out var u) && u is JsonObject uo) user = Str(uo, UserKeys);
            if (user is null && o.TryGetPropertyValue("sender", out var s) && s is JsonObject so) user = Str(so, UserKeys);
            if (user is null) continue;
            // loại đối tượng sản phẩm (có item_id) bị nhầm là bình luận
            if (Str(o, ItemIdKeys) is not null) continue;
            list.Add(new ShopeeComment(user, text.Trim(), Str(o, CommentIdKeys), Long(o, TimeKeys)));
        }
        return list;
    }

    // ------------------------------------------------------------------ giỏ hàng + tồn kho
    public static IReadOnlyList<ShopeeCartItem> ParseCart(JsonNode? root)
    {
        var items = new List<ShopeeCartItem>();
        var seen = new HashSet<long>();
        var order = 0;
        foreach (var o in Objects(root))
        {
            var id = Long(o, ItemIdKeys);
            var name = Str(o, ItemNameKeys);
            var price = Long(o, PriceKeys);
            if (id is null || name is null || price is null) continue;
            if (!seen.Add(id.Value)) continue;
            order++;
            var pin = (int?)Long(o, PinKeys) ?? order;
            if (pin < 1) pin = order;
            items.Add(new ShopeeCartItem(id.Value, pin, name, NormalizePrice(price.Value), ParseVariants(o)));
        }
        return items;
    }

    /// <summary>Shopee thường trả giá ×100000 (vd 59900000000 = 599.000đ). Tự nhận biết khi giá quá lớn và chia hết cho 100000.</summary>
    public static long NormalizePrice(long raw) => raw >= 10_000_000_000 && raw % 100_000 == 0 ? raw / 100_000 : raw;

    private static readonly Regex SizeToken = new(@"^(?:[2-5]?x{0,2}[sml]|[2-5]?xl|xxl|\d{2})$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static IReadOnlyList<VariantStock> ParseVariants(JsonObject item)
    {
        foreach (var key in ModelListKeys)
        {
            if (!item.TryGetPropertyValue(key, out var node) || node is not JsonArray arr) continue;
            var list = new List<VariantStock>();
            foreach (var m in arr.OfType<JsonObject>())
            {
                var stock = Long(m, StockKeys);
                if (stock is null) continue;
                var label = Str(m, new[] { "name", "model_name", "title" }) ?? "";
                SplitLabel(label, out var color, out var size);
                long? price = Long(m, PriceKeys) is { } p ? NormalizePrice(p) : null;
                var id = Long(m, ModelIdKeys) ?? list.Count + 1;
                list.Add(new VariantStock { ModelId = id, Color = color, Size = size, Stock = (int)Math.Max(0, stock.Value), PriceVnd = price });
            }
            if (list.Count > 0) return list;
        }
        return Array.Empty<VariantStock>();
    }

    /// <summary>"Ghi tàn,XL" | "XL - Ghi tàn" | "Đen / 2XL" → (màu, size).</summary>
    public static void SplitLabel(string label, out string? color, out string? size)
    {
        var parts = label.Split(new[] { ',', '/', '|', '-', ';' }, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        color = null; size = null;
        if (parts.Length == 0) return;
        if (parts.Length == 1)
        {
            if (SizeToken.IsMatch(parts[0])) size = parts[0].ToUpperInvariant(); else color = parts[0];
            return;
        }
        foreach (var p in parts)
        {
            if (size is null && SizeToken.IsMatch(p)) size = p.ToUpperInvariant();
            else color ??= p;
        }
    }

    // ------------------------------------------------------------------ RTMP + Stream Key
    public static StreamCredentials? ParseStreamCredentials(JsonNode? root)
    {
        foreach (var o in Objects(root))
        {
            foreach (var (k, v) in o)
            {
                if (v is not JsonValue jv || !jv.TryGetValue<string>(out var s)) continue;
                if (!Regex.IsMatch(s, @"^rtmps?://\S+$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)) continue;
                _ = k;
                var key = Str(o, KeyKeys);
                if (key is not null) return new StreamCredentials(s.TrimEnd('/'), key);
                // URL chứa luôn key ở đoạn cuối: rtmp://host/app/KEY[?query]
                var m = Regex.Match(s, @"^(?<base>rtmps?://[^/\s]+/[^/\s?]+)/(?<key>[^/\s]+)$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
                if (m.Success) return new StreamCredentials(m.Groups["base"].Value, m.Groups["key"].Value);
            }
        }
        return null;
    }
}
