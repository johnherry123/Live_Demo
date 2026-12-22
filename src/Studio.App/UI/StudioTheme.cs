using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Platform.Storage;
using Avalonia.Threading;

namespace Studio.App.UI;

public enum StudioIcon
{
    None,
    Broadcast,
    Play,
    Pause,
    Stop,
    Mic,
    Lock,
    ShieldCheck,
    Warning,
    Plus,
    Refresh,
    ArrowLeft,
    ArrowRight,
    Sliders,
    Store,
    Chart,
    Check,
    Edit,
    Trash,
    Globe,
}

/// <summary>
/// Design Tokens phong cách Braun / Teenage Engineering Industrial Warm Daylight + Shopee Vermilion:
///   • Khung vỏ xám kem nhôm ấm (#ECEAE4 -> #F4F2ED -> #FFFFFF), không chói mắt
///   • Màn hình Monitor Preview 9:16 giữ nền tối matte (#14161B) để màu da &amp; sản phẩm trung thực
///   • Duy nhất 1 màu nhấn tín hiệu #EE4D2D (Braun/Shopee Vermilion) cho hành động Live/CTA chính
/// </summary>
public static class StudioTheme
{
    // Bề mặt Warm Stone / Anodized Aluminum (Tỉ lệ 60-30-10)
    public static readonly Color BgDeep = Color.FromRgb(229, 226, 219);           // #E5E2DB (top chrome rail / rãnh chìm)
    public static readonly Color BgShell = Color.FromRgb(239, 237, 232);          // #EFEDE8 (nền tổng thể app)
    public static readonly Color BgCard = Color.FromRgb(255, 255, 255);           // #FFFFFF (đảo nội dung chính)
    public static readonly Color BgCardHeader = Color.FromRgb(247, 245, 240);     // #F7F5F0 (nhấn nhẹ)
    public static readonly Color BgCardHover = Color.FromRgb(244, 241, 235);      // #F4F1EB
    public static readonly Color BgInput = Color.FromRgb(246, 244, 239);          // #F6F4EF (ô nhập lõm nhẹ)
    public static readonly Color BgControlSecondary = Color.FromRgb(242, 240, 235); // #F2F0EB
    public static readonly Color BgControlHover = Color.FromRgb(232, 229, 221);   // #E8E5DD
    public static readonly Color BgMonitor = Color.FromRgb(20, 22, 27);           // #14161B (khung monitor 9:16)
    public static readonly Color BorderSubtle = Color.FromRgb(219, 215, 206);     // #DBD7CE (hairline 1px)
    public static readonly Color BorderInput = Color.FromRgb(198, 193, 183);      // #C6C1B7
    public static readonly Color BorderFocus = Color.FromRgb(30, 30, 28);         // #1E1E1C
    public static readonly Color FocusRing = Color.FromRgb(238, 77, 45);          // #EE4D2D

    // Một màu tín hiệu chủ đạo + trạng thái phần cứng tiết chế
    public static readonly Color ShopeeOrange = Color.FromRgb(238, 77, 45);       // #EE4D2D (Braun/Shopee Vermilion)
    public static readonly Color ShopeeOrangeHover = Color.FromRgb(220, 62, 31);  // #DC3E1F
    public static readonly Color ShopeeOrangeDark = Color.FromRgb(191, 49, 22);   // #BF3116
    public static readonly Color TealGood = Color.FromRgb(22, 128, 86);           // #168056 (nút xác nhận dịu mắt)
    public static readonly Color EmeraldGood = Color.FromRgb(21, 128, 61);        // #15803D (LED & chữ đạt chuẩn 4.5:1 trên nền sáng)
    public static readonly Color SkyInfo = Color.FromRgb(37, 99, 235);            // #2563EB (biểu đồ/metric)
    public static readonly Color AmberWarn = Color.FromRgb(180, 83, 9);           // #B45309 (cảnh báo đọc rõ trên nền sáng)
    public static readonly Color CrimsonDanger = Color.FromRgb(220, 38, 38);      // #DC2626
    public static readonly Color SlateBadge = Color.FromRgb(100, 116, 139);       // #64748B

    // Hệ chữ Carbon Ink tương phản cao trên nền sáng (>= 7:1)
    public static readonly Color TextPrimary = Color.FromRgb(20, 20, 19);         // #141413
    public static readonly Color TextSecondary = Color.FromRgb(79, 77, 72);       // #4F4D48
    public static readonly Color TextDim = Color.FromRgb(125, 121, 114);          // #7D7972

    public static readonly IBrush BrushBgDeep = new SolidColorBrush(BgDeep);
    public static readonly IBrush BrushBgShell = new SolidColorBrush(BgShell);
    public static readonly IBrush BrushBgCard = new SolidColorBrush(BgCard);
    public static readonly IBrush BrushBgCardHeader = new SolidColorBrush(BgCardHeader);
    public static readonly IBrush BrushBgCardHover = new SolidColorBrush(BgCardHover);
    public static readonly IBrush BrushBgInput = new SolidColorBrush(BgInput);
    public static readonly IBrush BrushBgControlSecondary = new SolidColorBrush(BgControlSecondary);
    public static readonly IBrush BrushBgMonitor = new SolidColorBrush(BgMonitor);
    public static readonly IBrush BrushBorderSubtle = new SolidColorBrush(BorderSubtle);
    public static readonly IBrush BrushBorderInput = new SolidColorBrush(BorderInput);
    public static readonly IBrush BrushBorderFocus = new SolidColorBrush(BorderFocus);
    public static readonly IBrush BrushFocusRing = new SolidColorBrush(FocusRing);
    public static readonly IBrush BrushShopeeOrange = new SolidColorBrush(ShopeeOrange);
    public static readonly IBrush BrushShopeeOrangeDark = new SolidColorBrush(ShopeeOrangeDark);
    public static readonly IBrush BrushTealGood = new SolidColorBrush(TealGood);
    public static readonly IBrush BrushEmeraldGood = new SolidColorBrush(EmeraldGood);
    public static readonly IBrush BrushSkyInfo = new SolidColorBrush(SkyInfo);
    public static readonly IBrush BrushAmberWarn = new SolidColorBrush(AmberWarn);
    public static readonly IBrush BrushCrimsonDanger = new SolidColorBrush(CrimsonDanger);
    public static readonly IBrush BrushTextPrimary = new SolidColorBrush(TextPrimary);
    public static readonly IBrush BrushTextSecondary = new SolidColorBrush(TextSecondary);
    public static readonly IBrush BrushTextDim = new SolidColorBrush(TextDim);
    public static readonly IBrush BrushTextOnAccent = new SolidColorBrush(Colors.White);

    public static readonly FontFamily UiFont = OperatingSystem.IsMacOS()
        ? new FontFamily("SF Pro Text, Inter, Helvetica Neue, Arial, sans-serif")
        : new FontFamily("Segoe UI Variable Text, Segoe UI, Inter, sans-serif");

    public static readonly FontFamily MonoFont = OperatingSystem.IsMacOS()
        ? new FontFamily("SF Mono, Menlo, Monaco, monospace")
        : new FontFamily("Cascadia Mono, Consolas, monospace");

    public static StreamGeometry IconGeometry(StudioIcon icon) => icon switch
    {
        StudioIcon.Check => StreamGeometry.Parse("M4 12 L9 17 L20 6"),
        StudioIcon.Play => StreamGeometry.Parse("M6 4 L20 12 L6 20 Z"),
        StudioIcon.Pause => StreamGeometry.Parse("M5 4 H10 V20 H5 Z M14 4 H19 V20 H14 Z"),
        StudioIcon.Stop => StreamGeometry.Parse("M5 5 H19 V19 H5 Z"),
        StudioIcon.Broadcast => StreamGeometry.Parse("M12 10 A2 2 0 1 0 12 14 A2 2 0 1 0 12 10 M7.5 7.5 A6.5 6.5 0 0 0 7.5 16.5 M16.5 7.5 A6.5 6.5 0 0 1 16.5 16.5 M4.5 4.5 A10.5 10.5 0 0 0 4.5 19.5 M19.5 4.5 A10.5 10.5 0 0 1 19.5 19.5"),
        StudioIcon.Mic => StreamGeometry.Parse("M9 4 H15 V13 A3 3 0 0 1 9 13 Z M5 11 A7 7 0 0 0 19 11 M12 18 V22 M8 22 H16"),
        StudioIcon.Lock => StreamGeometry.Parse("M7 11 V7 A5 5 0 0 1 17 7 V11 M5 11 H19 V21 H5 Z"),
        StudioIcon.ShieldCheck => StreamGeometry.Parse("M12 2 L20 6 V13 C20 17.5 16.5 20.5 12 22 C7.5 20.5 4 17.5 4 13 V6 Z M8 12 L11 15 L16 9"),
        StudioIcon.Warning => StreamGeometry.Parse("M12 3 L22 20 H2 Z M12 9 V14 M12 17 V18"),
        StudioIcon.Plus => StreamGeometry.Parse("M12 4 V20 M4 12 H20"),
        StudioIcon.Refresh => StreamGeometry.Parse("M20 11 A8 8 0 1 0 18 17 M20 4 V11 H13"),
        StudioIcon.ArrowLeft => StreamGeometry.Parse("M19 12 H5 M11 6 L5 12 L11 18"),
        StudioIcon.ArrowRight => StreamGeometry.Parse("M5 12 H19 M13 6 L19 12 L13 18"),
        StudioIcon.Sliders => StreamGeometry.Parse("M4 6 H20 M8 3 V9 M4 12 H20 M15 9 V15 M4 18 H20 M10 15 V21"),
        StudioIcon.Store => StreamGeometry.Parse("M3 9 L5 4 H19 L21 9 V11 A2 2 0 0 1 17 11 A2 2 0 0 1 13 11 A2 2 0 0 1 9 11 A2 2 0 0 1 5 11 Z M5 13 V20 H19 V13"),
        StudioIcon.Chart => StreamGeometry.Parse("M4 20 H20 M6 20 V12 H9 V20 M11 20 V7 H14 V20 M16 20 V10 H19 V20"),
        StudioIcon.Edit => StreamGeometry.Parse("M4 20 H8 L18.5 9.5 A2 2 0 0 0 15.5 6.5 L5 17 V20 Z"),
        StudioIcon.Trash => StreamGeometry.Parse("M4 7 H20 M9 7 V4 H15 V7 M6 7 L7 20 H17 L18 7"),
        StudioIcon.Globe => StreamGeometry.Parse("M12 2 A10 10 0 1 0 12 22 A10 10 0 1 0 12 2 M2 12 H22 M12 2 A14 14 0 0 1 12 22 M12 2 A14 14 0 0 0 12 22"),
        _ => StreamGeometry.Parse("M12 12"),
    };

    public static void PostUi(Action action) => Dispatcher.UIThread.Post(action, DispatcherPriority.Background);

    public static async Task<string?> PickOpenFileAsync(Visual? anchor, string title, params string[] patterns)
    {
        var top = TopLevel.GetTopLevel(anchor);
        if (top is null) return null;
        var files = await top.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = title,
            AllowMultiple = false,
            FileTypeFilter = new[] { new FilePickerFileType(title) { Patterns = patterns } },
        });
        return files.FirstOrDefault()?.TryGetLocalPath();
    }
}
