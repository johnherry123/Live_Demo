using System.Text.Json;
using Studio.App.Infrastructure;

namespace Studio.App.UI;

/// <summary>Một ca phát sóng trong Lịch phát 24/7 theo từng gian hàng.</summary>
public sealed record ScheduleShiftSetting
{
    public required string Id { get; init; }
    public required string Label { get; init; }
    public required string StartHm { get; init; }
    public required string EndHm { get; init; }
    public bool Enabled { get; init; }
}

/// <summary>Quy tắc Hỏi đáp Từ khóa tức thì (Q&amp;A) giống cấu hình tương tác Shopee Live (0L8_xreILIM).</summary>
public sealed record KeywordQaRule
{
    public required string Id { get; init; }
    public required string KeywordsCsv { get; init; }
    public List<string> Replies { get; init; } = new();
    public bool Enabled { get; init; } = true;
}

/// <summary>
/// Thiết lập UI cục bộ theo từng shop (`{DataRoot}\shop_ui_settings.json`), không làm thay đổi schema SQLite dùng chung:
///   • Tọa độ/kích thước packshot bàn live &amp; Prompt cử động nền (Workspace 1)
///   • Cấu hình tương tác Shopee (Bắt bình luận / Tự ghim SP / Chat Shopee / Persona Host / Hỏi đáp Từ khóa / Độ phân giải / Ảnh nền)
///   • Lịch phát sóng 24/7, chu kỳ xoay biến thể &amp; tham số nhân bản giọng nói (Workspace 3)
///   Lưu ý bảo mật: Stream Key &amp; Gemini API Key KHÔNG bao giờ được lưu xuống tệp JSON hay SQLite.
/// </summary>
public sealed record ShopUiSettings
{
    public int PackshotCenterX { get; init; } = 880;
    public int PackshotBaseY { get; init; } = 1815;
    public int PackshotHeightPx { get; init; } = 340;
    public string MotionPositivePrompt { get; init; } =
        "Subtle natural idle listening motion for a Vietnamese livestream host. Lips gently closed in a warm smile, natural blinks, soft breathing, minimal head nods straight to camera. Tripod-locked static camera, table items 100% stationary.";
    public string MotionNegativePrompt { get; init; } =
        "talking, open mouth, teeth showing, hand crossing chin or mouth, camera pan, camera zoom, warping packaging text or logo.";
    public bool AutoScheduleEnabled { get; init; }
    public int AutoRotateVariantMinutes { get; init; } = 15;
    public int VoiceCloneSpeedPct { get; init; } = 100;
    public string VoiceCloneTone { get; init; } = "Nhiệt tình bán hàng (Shopee Live)";
    public string HostPersona { get; init; } =
        "Xưng \"em\", gọi khách là \"anh/chị\" kèm tên rút gọn lịch sự, tư vấn nhiệt tình và luôn nhắc bấm giỏ hàng áp voucher.";
    public bool EnableCommentCapture { get; init; } = true;
    public bool EnableAutoPin { get; init; } = true;
    public bool EnableAutoChatReply { get; init; } = true;
    public string OutputResolution { get; init; } = "1080p";
    public string? LiveBackgroundPath { get; init; }
    public string? ManualRtmpUrl { get; init; }
    public List<KeywordQaRule> QaRules { get; init; } = new();
    public List<ScheduleShiftSetting> Shifts { get; init; } = DefaultShifts();

    public static List<KeywordQaRule> DefaultQaRules() => new()
    {
        new()
        {
            Id = "qa_ship",
            KeywordsCsv = "freeship, free ship, mien ship, phi ship, van chuyen",
            Replies = new()
            {
                "Dạ bên em có hỗ trợ mã miễn phí vận chuyển trên giỏ hàng Shopee nha anh chị, mình bấm vào giỏ góc trái để áp mã ạ!",
                "Dạ đơn hàng đủ điều kiện sẽ được miễn phí vận chuyển khi áp voucher Shopee Video và Live trong giỏ hàng nha mình!",
            },
            Enabled = true,
        },
        new()
        {
            Id = "qa_buy",
            KeywordsCsv = "cach mua, dat hang, mua sao, voucher, ma giam gia",
            Replies = new()
            {
                "Dạ anh chị bấm vào nút giỏ hàng góc trái màn hình, chọn đúng phân loại màu và sai rồi áp mã giảm giá của sàn giúp em nhé!",
            },
            Enabled = true,
        },
    };

    public static List<ScheduleShiftSetting> DefaultShifts() => new()
    {
        new() { Id = "morning", Label = "Ca Sáng", StartHm = "08:00", EndHm = "12:00", Enabled = true },
        new() { Id = "afternoon", Label = "Ca Chiều", StartHm = "13:30", EndHm = "17:30", Enabled = true },
        new() { Id = "prime", Label = "Giờ Vàng Tối", StartHm = "19:00", EndHm = "23:30", Enabled = true },
        new() { Id = "night", Label = "Phiên Xuyên Đêm 24/7", StartHm = "00:00", EndHm = "06:00", Enabled = false },
    };
}

public static class ShopUiSettingsStore
{
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        WriteIndented = true,
        TypeInfoResolver = new System.Text.Json.Serialization.Metadata.DefaultJsonTypeInfoResolver(),
    };

    public static string GetPath(ShopPaths shopPaths) => Path.Combine(shopPaths.DataRoot, "shop_ui_settings.json");

    public static ShopUiSettings Load(ShopPaths shopPaths)
    {
        var path = GetPath(shopPaths);
        if (!File.Exists(path)) return new ShopUiSettings();
        try
        {
            var raw = File.ReadAllText(path);
            return JsonSerializer.Deserialize<ShopUiSettings>(raw, JsonOpts) ?? new ShopUiSettings();
        }
        catch (Exception ex) when (ex is IOException or JsonException)
        {
            return new ShopUiSettings();
        }
    }

    public static void Save(ShopPaths shopPaths, ShopUiSettings settings)
    {
        Directory.CreateDirectory(shopPaths.DataRoot);
        var path = GetPath(shopPaths);
        var tmp = path + ".tmp";
        File.WriteAllText(tmp, JsonSerializer.Serialize(settings, JsonOpts));
        File.Move(tmp, path, overwrite: true);
    }
}
