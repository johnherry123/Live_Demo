using System.Globalization;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Controls.Shapes;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Platform;
using Avalonia.VisualTree;
using Studio.App.Persistence;
using Studio.App.Preview;
using Studio.App.Text;
using Studio.Contracts;
using Studio.Contracts.Database;

namespace Studio.App.UI;

public enum StudioButtonVariant
{
    PrimaryOrange,
    SecondarySlate,
    SuccessTeal,
    DangerRed,
    GhostDark,
}

public sealed class StudioButton : Button
{
    private StudioButtonVariant _variant;
    private readonly TextBlock _label;
    private readonly Avalonia.Controls.Shapes.Path? _iconPath;

    protected override Type StyleKeyOverride => typeof(Button);

    public StudioButton(string text, StudioButtonVariant variant = StudioButtonVariant.SecondarySlate, StudioIcon icon = StudioIcon.None)
    {
        _variant = variant;
        Classes.Add("studioBtn");
        CornerRadius = new CornerRadius(7);
        Padding = new Thickness(11, 5);
        MinHeight = 30;
        BorderThickness = new Thickness(1);
        HorizontalContentAlignment = HorizontalAlignment.Center;
        VerticalContentAlignment = VerticalAlignment.Center;

        var panel = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6, VerticalAlignment = VerticalAlignment.Center };
        if (icon != StudioIcon.None)
        {
            _iconPath = new Avalonia.Controls.Shapes.Path
            {
                Data = StudioTheme.IconGeometry(icon),
                Width = 12.5,
                Height = 12.5,
                Stretch = Stretch.Uniform,
                StrokeThickness = 1.65,
                VerticalAlignment = VerticalAlignment.Center,
            };
            panel.Children.Add(_iconPath);
        }
        _label = new TextBlock
        {
            Text = text,
            FontWeight = FontWeight.SemiBold,
            FontSize = 12,
            VerticalAlignment = VerticalAlignment.Center,
        };
        panel.Children.Add(_label);
        Content = panel;
        ApplyStyle();
    }

    public StudioButtonVariant Variant
    {
        get => _variant;
        set { _variant = value; ApplyStyle(); }
    }

    public string Text
    {
        get => _label.Text ?? string.Empty;
        set => _label.Text = value;
    }

    private void ApplyStyle()
    {
        foreach (var c in new[] { "btn-primary", "btn-success", "btn-danger", "btn-ghost", "btn-secondary" })
            Classes.Remove(c);
        var cls = _variant switch
        {
            StudioButtonVariant.PrimaryOrange => "btn-primary",
            StudioButtonVariant.SuccessTeal => "btn-success",
            StudioButtonVariant.DangerRed => "btn-danger",
            StudioButtonVariant.GhostDark => "btn-ghost",
            _ => "btn-secondary",
        };
        Classes.Add(cls);
        var (bg, border, fg) = _variant switch
        {
            StudioButtonVariant.PrimaryOrange => (StudioTheme.ShopeeOrange, StudioTheme.ShopeeOrangeDark, Colors.White),
            StudioButtonVariant.SuccessTeal => (Color.FromRgb(236, 250, 243), Color.FromRgb(134, 212, 174), StudioTheme.TealGood),
            StudioButtonVariant.DangerRed => (Color.FromRgb(254, 242, 242), Color.FromRgb(248, 165, 165), StudioTheme.CrimsonDanger),
            StudioButtonVariant.GhostDark => (Color.FromRgb(242, 240, 235), StudioTheme.BorderSubtle, StudioTheme.TextSecondary),
            _ => (Colors.White, StudioTheme.BorderInput, StudioTheme.TextPrimary),
        };
        Background = new SolidColorBrush(bg);
        BorderBrush = new SolidColorBrush(border);
        var fgBrush = new SolidColorBrush(fg);
        Foreground = fgBrush;
        _label.Foreground = fgBrush;
        if (_iconPath is not null) _iconPath.Stroke = fgBrush;
    }
}

public sealed class StudioStatusPill : Border
{
    private readonly Ellipse _dot = new() { Width = 6, Height = 6, VerticalAlignment = VerticalAlignment.Center };
    private readonly TextBlock _text = new()
    {
        FontFamily = StudioTheme.MonoFont,
        FontWeight = FontWeight.SemiBold,
        FontSize = 10.5,
        VerticalAlignment = VerticalAlignment.Center,
    };

    public StudioStatusPill(string initialText)
    {
        CornerRadius = new CornerRadius(12);
        BorderThickness = new Thickness(1);
        Padding = new Thickness(9, 4);
        var sp = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6, VerticalAlignment = VerticalAlignment.Center };
        sp.Children.Add(_dot);
        sp.Children.Add(_text);
        Child = sp;
        SetState(initialText, StudioTheme.TextSecondary);
    }

    public string PillText => _text.Text ?? string.Empty;

    public void SetState(string text, Color accent)
    {
        _text.Text = text;
        _text.Foreground = new SolidColorBrush(accent);
        _dot.Fill = new SolidColorBrush(accent);
        Background = new SolidColorBrush(Color.FromArgb(20, accent.R, accent.G, accent.B));
        BorderBrush = new SolidColorBrush(Color.FromArgb(65, accent.R, accent.G, accent.B));
    }
}

/// <summary>
/// Đảo nội dung kiểu Braun / Things 3: không kẻ thanh xám cắt hộp trên cùng —
/// tiêu đề chữ in hoa giãn ký tự gọn nhẹ đặt ngay trong khoảng trắng trên cùng của đảo trắng #FFFFFF.
/// </summary>
public sealed class StudioCard : Border
{
    private readonly StackPanel _rightSlot = new() { Orientation = Orientation.Horizontal, Spacing = 6, VerticalAlignment = VerticalAlignment.Center };
    private readonly Border _bodyHost = new() { Padding = new Thickness(12, 8, 12, 12) };
    private readonly TextBlock _titleBlock;

    public StudioCard(string title, Color? accent = null, StudioIcon icon = StudioIcon.None)
    {
        Background = StudioTheme.BrushBgCard;
        BorderBrush = StudioTheme.BrushBorderSubtle;
        BorderThickness = new Thickness(1);
        CornerRadius = new CornerRadius(11);
        ClipToBounds = true;

        var grid = new Grid { RowDefinitions = new RowDefinitions("Auto,*") };
        var header = new Border
        {
            Background = Brushes.Transparent,
            Padding = new Thickness(12, 10, 12, 4),
        };
        var hGrid = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), ColumnSpacing = 8 };

        var titleRow = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6, VerticalAlignment = VerticalAlignment.Center };
        if (icon != StudioIcon.None)
        {
            titleRow.Children.Add(new Avalonia.Controls.Shapes.Path
            {
                Data = StudioTheme.IconGeometry(icon),
                Width = 12.5, Height = 12.5, Stretch = Stretch.Uniform,
                Stroke = new SolidColorBrush(accent ?? StudioTheme.TextSecondary),
                StrokeThickness = 1.65, VerticalAlignment = VerticalAlignment.Center,
            });
        }
        _titleBlock = new TextBlock
        {
            Text = title.ToUpperInvariant(),
            FontWeight = FontWeight.SemiBold,
            FontSize = 11,
            LetterSpacing = 0.6,
            Foreground = StudioTheme.BrushTextSecondary,
            VerticalAlignment = VerticalAlignment.Center,
            TextTrimming = TextTrimming.CharacterEllipsis,
        };
        titleRow.Children.Add(_titleBlock);
        Grid.SetColumn(titleRow, 0);
        Grid.SetColumn(_rightSlot, 1);
        hGrid.Children.Add(titleRow);
        hGrid.Children.Add(_rightSlot);
        header.Child = hGrid;

        Grid.SetRow(header, 0);
        Grid.SetRow(_bodyHost, 1);
        grid.Children.Add(header);
        grid.Children.Add(_bodyHost);
        Child = grid;
    }

    public Control? BodyContent
    {
        get => _bodyHost.Child;
        set => _bodyHost.Child = value;
    }

    public void SetBodyPadding(Thickness padding) => _bodyHost.Padding = padding;

    public void AddHeaderControl(Control control) => _rightSlot.Children.Add(control);
}

public sealed class StudioTextBox : TextBox
{
    protected override Type StyleKeyOverride => typeof(TextBox);

    public StudioTextBox(string? placeholder = null)
    {
        Watermark = placeholder;
        Classes.Add("studioInput");
        Background = StudioTheme.BrushBgInput;
        Foreground = StudioTheme.BrushTextPrimary;
        BorderBrush = StudioTheme.BrushBorderInput;
        BorderThickness = new Thickness(1);
        CornerRadius = new CornerRadius(7);
        FontSize = 12.5;
        MinHeight = 32;
        Padding = new Thickness(10, 6);
        VerticalContentAlignment = VerticalAlignment.Center;
    }
}

public sealed class StudioPillToggle : ToggleButton
{
    private readonly Color _accent;
    private readonly bool _locked;

    protected override Type StyleKeyOverride => typeof(ToggleButton);

    public StudioPillToggle(string text, Color accent, bool initialChecked = false, bool locked = false)
    {
        _accent = accent;
        _locked = locked;
        Classes.Add("studioToggle");
        Content = text;
        IsChecked = initialChecked;
        IsEnabled = !locked || initialChecked;
        CornerRadius = new CornerRadius(7);
        BorderThickness = new Thickness(1);
        FontSize = 11.5;
        FontWeight = FontWeight.SemiBold;
        Padding = new Thickness(10, 5);
        MinHeight = 29;
        HorizontalAlignment = HorizontalAlignment.Stretch;
        HorizontalContentAlignment = HorizontalAlignment.Center;
        VerticalContentAlignment = VerticalAlignment.Center;
        IsCheckedChanged += (_, _) => { if (_locked && IsChecked != true) IsChecked = true; };
    }
}

public sealed class AudioVuMeterControl : Control
{
    private readonly string[] _labels = { "AI", "BGM", "MIC" };
    private readonly double[] _levels = new double[3];
    private readonly double[] _peaks = new double[3];
    private double _targetAi, _targetBgm, _targetMic;
    private double _phase;

    public AudioVuMeterControl() { MinHeight = 58; }

    public void UpdateActivity(bool aiSpeaking, bool bgmActive, int bgmGainDb, bool micActive)
    {
        _phase += 0.35;
        _targetAi = aiSpeaking ? 0.52 + 0.34 * Math.Abs(Math.Sin(_phase * 1.4)) : 0.02;
        var normBgm = bgmActive ? Math.Clamp((bgmGainDb + 60.0) / 40.0 * 0.45, 0.08, 0.42) : 0.02;
        _targetBgm = normBgm + (bgmActive ? 0.04 * Math.Sin(_phase) : 0);
        _targetMic = micActive ? 0.64 + 0.25 * Math.Abs(Math.Cos(_phase * 1.7)) : 0.01;
    }

    public void Step()
    {
        double[] t = { _targetAi, _targetBgm, _targetMic };
        for (var i = 0; i < 3; i++)
        {
            _levels[i] = _levels[i] * 0.55 + t[i] * 0.45;
            if (_levels[i] >= _peaks[i]) _peaks[i] = _levels[i];
            else _peaks[i] = Math.Max(0, _peaks[i] - 0.025);
        }
        InvalidateVisual();
    }

    public override void Render(DrawingContext ctx)
    {
        ctx.FillRectangle(StudioTheme.BrushBgInput, new Rect(Bounds.Size), 7);
        var w = Math.Max(100, Bounds.Width);
        var h = Math.Max(54, Bounds.Height);
        var rowH = (h - 8) / 3.0;
        const double labelW = 40;
        var barW = Math.Max(40, w - labelW - 12);

        for (var i = 0; i < 3; i++)
        {
            var y = 4 + i * rowH + (rowH - 9) / 2.0;
            var ft = new FormattedText(_labels[i], CultureInfo.InvariantCulture, FlowDirection.LeftToRight,
                new Typeface(StudioTheme.MonoFont, FontStyle.Normal, FontWeight.SemiBold), 10, StudioTheme.BrushTextSecondary);
            ctx.DrawText(ft, new Point(8, y - 1));

            var track = new Rect(labelW, y, barW, 8);
            ctx.FillRectangle(StudioTheme.BrushBgDeep, track, 3);
            var segCount = 24;
            var lit = (int)Math.Round(_levels[i] * segCount);
            var segW = Math.Max(2, (barW - (segCount - 1) * 2) / segCount);
            for (var s = 0; s < segCount; s++)
            {
                var col = s >= 20 ? StudioTheme.CrimsonDanger : s >= 15 ? StudioTheme.AmberWarn : StudioTheme.TealGood;
                var brush = s < lit ? new SolidColorBrush(col) : new SolidColorBrush(Color.FromArgb(36, col.R, col.G, col.B));
                ctx.FillRectangle(brush, new Rect(labelW + s * (segW + 2), y + 1, segW, 6), 2);
            }
            var px = labelW + Math.Clamp(_peaks[i], 0, 1) * (barW - 2);
            ctx.FillRectangle(StudioTheme.BrushTextPrimary, new Rect(px, y, 2, 8));
        }
    }
}

public sealed class SkuAnalyticsChartControl : Control
{
    private IReadOnlyList<SkuAnalyticsRow> _rows = Array.Empty<SkuAnalyticsRow>();

    public SkuAnalyticsChartControl() { MinHeight = 160; }

    public void SetData(IReadOnlyList<SkuAnalyticsRow> rows)
    {
        _rows = rows;
        InvalidateVisual();
    }

    public override void Render(DrawingContext ctx)
    {
        ctx.FillRectangle(StudioTheme.BrushBgInput, new Rect(Bounds.Size), 8);
        if (_rows.Count == 0)
        {
            var empty = new FormattedText("Chưa có dữ liệu bình luận theo SKU trong phiên này.",
                CultureInfo.InvariantCulture, FlowDirection.LeftToRight,
                new Typeface(StudioTheme.UiFont), 12, StudioTheme.BrushTextDim);
            ctx.DrawText(empty, new Point(18, Math.Max(20, Bounds.Height / 2 - 8)));
            return;
        }
        var items = _rows.Take(6).ToList();
        var max = Math.Max(1, items.Max(r => r.TotalComments));
        const double padL = 36, padB = 28, padT = 16;
        var chartW = Math.Max(60, Bounds.Width - padL - 16);
        var chartH = Math.Max(40, Bounds.Height - padT - padB);
        var gridPen = new Pen(StudioTheme.BrushBorderSubtle, 1);

        for (var i = 0; i <= 4; i++)
        {
            var y = padT + chartH - (chartH * i / 4.0);
            ctx.DrawLine(gridPen, new Point(padL, y), new Point(Bounds.Width - 12, y));
            var lbl = new FormattedText((max * i / 4).ToString(), CultureInfo.InvariantCulture, FlowDirection.LeftToRight,
                new Typeface(StudioTheme.MonoFont), 10, StudioTheme.BrushTextDim);
            ctx.DrawText(lbl, new Point(6, y - 6));
        }

        var slotW = chartW / items.Count;
        var barW = Math.Min(26.0, Math.Max(8.0, (slotW - 14) / 2.2));
        for (var i = 0; i < items.Count; i++)
        {
            var r = items[i];
            var gx = padL + i * slotW + 8;
            var totalH = chartH * (r.TotalComments / (double)max);
            var p0H = chartH * (r.P0Count / (double)max);
            ctx.FillRectangle(StudioTheme.BrushTextPrimary, new Rect(gx, padT + chartH - totalH, barW, Math.Max(2, totalH)), 3);
            ctx.FillRectangle(StudioTheme.BrushShopeeOrange, new Rect(gx + barW + 3, padT + chartH - p0H, barW, Math.Max(2, p0H)), 3);
            var tag = r.PinIndex is { } p ? $"MÃ {p:00}" : "#?";
            var xLbl = new FormattedText(tag, CultureInfo.InvariantCulture, FlowDirection.LeftToRight,
                new Typeface(StudioTheme.MonoFont, FontStyle.Normal, FontWeight.SemiBold), 10.5, StudioTheme.BrushTextSecondary);
            ctx.DrawText(xLbl, new Point(gx, padT + chartH + 6));
        }
    }
}

/// <summary>
/// Sân khấu Monitor 9:16 25 FPS (nền monitor tối matte #14161B đặt trong không gian Daylight Light Studio)
/// tích hợp Telemetry HUD nổi trực tiếp lên góc trên màn hình kiểu Sony/RED Studio Monitor.
/// </summary>
public sealed class PreviewStageControl : Control
{
    private WriteableBitmap? _wb;
    private byte[]? _scratch;
    private string _hudLine = "IDLE • 1080×1920 • 25 FPS";

    public void SetHudText(string hud) { _hudLine = hud; InvalidateVisual(); }

    public unsafe void SetFrame(PreviewFrame frame)
    {
        if (_wb is null || _wb.PixelSize.Width != frame.Width || _wb.PixelSize.Height != frame.Height)
        {
            _wb?.Dispose();
            _wb = new WriteableBitmap(new PixelSize(frame.Width, frame.Height), new Vector(96, 96),
                PixelFormat.Bgra8888, AlphaFormat.Unpremul);
        }
        using var fb = _wb.Lock();
        fixed (byte* src = frame.BgraPixels)
        {
            var rows = frame.Height;
            var copyBytes = Math.Min(frame.Stride, fb.RowBytes);
            for (var y = 0; y < rows; y++)
                Buffer.MemoryCopy(src + y * frame.Stride, (byte*)fb.Address + (long)y * fb.RowBytes, fb.RowBytes, copyBytes);
        }
        InvalidateVisual();
    }

    public bool PollReader(SharedMemoryPreviewReader reader)
    {
        var f = reader.TryReadNextFrame(ref _scratch);
        if (f is null) return false;
        SetFrame(f);
        return true;
    }

    public void Clear()
    {
        _wb?.Dispose();
        _wb = null;
        InvalidateVisual();
    }

    public override void Render(DrawingContext ctx)
    {
        ctx.FillRectangle(StudioTheme.BrushBgMonitor, new Rect(Bounds.Size), 10);
        var availW = Math.Max(40, Bounds.Width - 16);
        var availH = Math.Max(40, Bounds.Height - 16);
        const double ratio = 9.0 / 16.0;
        double w, h;
        if (availW / availH > ratio) { h = availH; w = h * ratio; }
        else { w = availW; h = w / ratio; }
        var rect = new Rect((Bounds.Width - w) / 2, (Bounds.Height - h) / 2, w, h);

        ctx.FillRectangle(new SolidColorBrush(Color.FromRgb(14, 15, 19)), rect, 8);
        if (_wb is not null)
        {
            ctx.DrawImage(_wb, new Rect(_wb.Size), rect);
        }
        else
        {
            var msg = new FormattedText("9:16 MONITOR\n1080 × 1920 • 25 FPS\n\nChọn Shop & nhấn\nBẮT ĐẦU LIVE 1-CLICK",
                CultureInfo.InvariantCulture, FlowDirection.LeftToRight,
                new Typeface(StudioTheme.MonoFont), 11, new SolidColorBrush(Color.FromRgb(148, 156, 172)))
            {
                TextAlignment = TextAlignment.Center,
            };
            ctx.DrawText(msg, new Point(rect.X + Math.Max(6, (rect.Width - msg.Width) / 2), rect.Y + rect.Height / 2 - 36));
        }
        ctx.DrawRectangle(new Pen(new SolidColorBrush(Color.FromRgb(46, 50, 62)), 1.2), rect, 8);

        // Floating matte telemetry pill inside monitor
        var hudFt = new FormattedText(_hudLine, CultureInfo.InvariantCulture, FlowDirection.LeftToRight,
            new Typeface(StudioTheme.MonoFont, FontStyle.Normal, FontWeight.SemiBold), 10, new SolidColorBrush(Color.FromRgb(236, 239, 245)));
        var pillW = Math.Min(Math.Max(80, Bounds.Width - 20), hudFt.Width + 18);
        var pill = new Rect(10, 10, pillW, 22);
        ctx.FillRectangle(new SolidColorBrush(Color.FromArgb(200, 12, 13, 18)), pill, 11);
        ctx.DrawRectangle(new Pen(new SolidColorBrush(Color.FromRgb(56, 61, 74)), 1), pill, 11);
        ctx.DrawText(hudFt, new Point(19, 14));
    }
}

public sealed class SkuProductListControl : UserControl
{
    private readonly StackPanel _stack = new() { Spacing = 7 };
    private IReadOnlyList<ProductSkuRow> _items = Array.Empty<ProductSkuRow>();
    private int? _livePin;

    public ProductSkuRow? SelectedSku { get; private set; }
    public event Action<ProductSkuRow>? SelectedSkuChanged;
    public event Action<ProductSkuRow>? ReadNowRequested;
    public event Action<ProductSkuRow>? EditSizeRequested;
    public event Action<ProductSkuRow>? EditBrollRequested;

    public SkuProductListControl()
    {
        Background = StudioTheme.BrushBgInput;
        Content = new ScrollViewer { Content = _stack, Padding = new Thickness(6) };
    }

    public void SetItems(IReadOnlyList<ProductSkuRow> items, int? livePin)
    {
        _items = items;
        _livePin = livePin;
        SelectedSku = SelectedSku is not null
            ? items.FirstOrDefault(s => s.Id == SelectedSku.Id) ?? items.FirstOrDefault()
            : items.FirstOrDefault();
        Rebuild();
    }

    public void SetLivePin(int? pin)
    {
        if (_livePin == pin) return;
        _livePin = pin;
        Rebuild();
    }

    private void Rebuild()
    {
        _stack.Children.Clear();
        if (_items.Count == 0)
        {
            _stack.Children.Add(new TextBlock
            {
                Text = "Chưa có sản phẩm trong giỏ.\nBấm '+ Thêm SP' hoặc mở Chrome Shopee để đồng bộ.",
                Foreground = StudioTheme.BrushTextDim, TextAlignment = TextAlignment.Center,
                TextWrapping = TextWrapping.Wrap, Margin = new Thickness(12, 26),
            });
            return;
        }
        foreach (var sku in _items)
        {
            var isLive = _livePin == sku.PinIndex;
            var isSel = SelectedSku?.Id == sku.Id;
            var stockSum = sku.VariantsStock.Variants.Sum(v => v.Stock);
            var stockCol = stockSum == 0 ? StudioTheme.CrimsonDanger : stockSum <= 10 ? StudioTheme.AmberWarn : StudioTheme.EmeraldGood;
            var stockTxt = stockSum == 0 ? "HẾT HÀNG" : stockSum <= 10 ? $"SẮP HẾT ({stockSum})" : $"CÒN {stockSum}";

            var card = new Border
            {
                Background = isLive ? new SolidColorBrush(Color.FromRgb(255, 248, 245)) : Colors.White is var c ? new SolidColorBrush(c) : StudioTheme.BrushBgCard,
                BorderBrush = new SolidColorBrush(isLive ? StudioTheme.ShopeeOrange : isSel ? StudioTheme.TextPrimary : StudioTheme.BorderSubtle),
                BorderThickness = new Thickness(isLive || isSel ? 1.5 : 1),
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(10, 8),
                Cursor = new Cursor(StandardCursorType.Hand),
            };
            card.PointerPressed += (_, e) =>
            {
                for (var v = e.Source as Visual; v is not null && !ReferenceEquals(v, card); v = v.GetVisualParent())
                    if (v is Button) return;
                SelectedSku = sku;
                SelectedSkuChanged?.Invoke(sku);
                Rebuild();
            };

            var outer = new Grid { RowDefinitions = new RowDefinitions("Auto,Auto,Auto"), RowSpacing = 5 };
            var top = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*"), ColumnSpacing = 7 };
            top.Children.Add(new Border
            {
                Background = new SolidColorBrush(isLive ? StudioTheme.ShopeeOrange : StudioTheme.BgDeep),
                CornerRadius = new CornerRadius(4), Padding = new Thickness(6, 2),
                Child = new TextBlock
                {
                    Text = $"MÃ {sku.PinIndex:00}", FontFamily = StudioTheme.MonoFont, FontSize = 10.5, FontWeight = FontWeight.Bold,
                    Foreground = isLive ? StudioTheme.BrushTextOnAccent : StudioTheme.BrushTextPrimary,
                },
            });
            var title = new TextBlock
            {
                Text = sku.ProductName, FontWeight = FontWeight.SemiBold, FontSize = 12.5,
                Foreground = StudioTheme.BrushTextPrimary, TextTrimming = TextTrimming.CharacterEllipsis,
                VerticalAlignment = VerticalAlignment.Center,
            };
            Grid.SetColumn(title, 1);
            top.Children.Add(title);

            var mid = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 10 };
            mid.Children.Add(new TextBlock { Text = VietnameseText.FormatVnd(sku.LivePrice), FontFamily = StudioTheme.MonoFont, FontWeight = FontWeight.Bold, Foreground = StudioTheme.BrushTextPrimary, FontSize = 12 });
            mid.Children.Add(new Border
            {
                Background = new SolidColorBrush(Color.FromArgb(20, stockCol.R, stockCol.G, stockCol.B)),
                CornerRadius = new CornerRadius(4), Padding = new Thickness(5, 1),
                Child = new TextBlock { Text = $"● {stockTxt}", FontFamily = StudioTheme.MonoFont, FontWeight = FontWeight.SemiBold, Foreground = new SolidColorBrush(stockCol), FontSize = 10.5 },
            });
            Grid.SetRow(mid, 1);

            var bot = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), Margin = new Thickness(0, 1, 0, 0) };
            bot.Children.Add(new TextBlock
            {
                Text = $"{(sku.SizeRules is null ? "Size: Chưa cài" : $"Size: {sku.SizeRules.Rules.Count}")} • B-Roll: {sku.BrollMap.Entries.Count}",
                FontSize = 11, Foreground = StudioTheme.BrushTextDim, VerticalAlignment = VerticalAlignment.Center,
            });
            var btns = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 4 };
            var sizeBtn = new StudioButton("Size", StudioButtonVariant.GhostDark) { Padding = new Thickness(8, 3), MinHeight = 25, FontSize = 11 };
            var brollBtn = new StudioButton("B-Roll", StudioButtonVariant.GhostDark) { Padding = new Thickness(8, 3), MinHeight = 25, FontSize = 11 };
            var readBtn = new StudioButton("Đọc ngay", StudioButtonVariant.PrimaryOrange) { Padding = new Thickness(9, 3), MinHeight = 25, FontSize = 11 };
            sizeBtn.Click += (_, _) => EditSizeRequested?.Invoke(sku);
            brollBtn.Click += (_, _) => EditBrollRequested?.Invoke(sku);
            readBtn.Click += (_, _) => ReadNowRequested?.Invoke(sku);
            btns.Children.Add(sizeBtn); btns.Children.Add(brollBtn); btns.Children.Add(readBtn);
            Grid.SetColumn(btns, 1);
            bot.Children.Add(btns);
            Grid.SetRow(bot, 2);

            outer.Children.Add(top); outer.Children.Add(mid); outer.Children.Add(bot);
            card.Child = outer;
            _stack.Children.Add(card);
        }
    }
}

public sealed record CommentFeedItem(
    DateTimeOffset At, PriorityTier Priority, string Viewer, string Text, GuardrailVerdict Verdict, string? ChatReply, int? LatencyMs);

public sealed class CommentStreamControl : UserControl
{
    public const int MaxItems = 300;
    private readonly StackPanel _stack = new() { Spacing = 6 };
    private readonly ScrollViewer _scroll;
    public int Count => _stack.Children.Count;

    public CommentStreamControl()
    {
        Background = StudioTheme.BrushBgInput;
        _scroll = new ScrollViewer { Content = _stack, Padding = new Thickness(6) };
        Content = _scroll;
    }

    public void AddItem(CommentFeedItem item)
    {
        var accent = item.Priority switch
        {
            PriorityTier.P0 => StudioTheme.ShopeeOrange,
            PriorityTier.P1 => StudioTheme.AmberWarn,
            PriorityTier.P2 => StudioTheme.TextSecondary,
            _ => StudioTheme.CrimsonDanger,
        };
        var shieldTxt = item.Verdict == GuardrailVerdict.Pass ? " • Shield OK"
            : item.Verdict == GuardrailVerdict.NotEvaluated ? ""
            : $" • CHẶN ({item.Verdict})";
        var card = new Border
        {
            Background = StudioTheme.BrushBgCard,
            BorderBrush = new SolidColorBrush(Color.FromArgb(65, accent.R, accent.G, accent.B)),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(9, 6),
        };
        var sp = new StackPanel { Spacing = 3 };
        sp.Children.Add(new TextBlock
        {
            Text = $"[{item.Priority}] @{item.Viewer.TrimStart('@')} • {item.At:HH:mm:ss}{(item.LatencyMs is { } ms ? $" • {ms}ms" : "")}{shieldTxt}",
            FontFamily = StudioTheme.MonoFont, FontSize = 10.5, FontWeight = FontWeight.SemiBold,
            Foreground = new SolidColorBrush(accent),
        });
        sp.Children.Add(new TextBlock
        {
            Text = item.Text, FontSize = 12, Foreground = StudioTheme.BrushTextPrimary, TextWrapping = TextWrapping.Wrap,
        });
        if (!string.IsNullOrWhiteSpace(item.ChatReply))
        {
            sp.Children.Add(new TextBlock
            {
                Text = "→ Chat: " + item.ChatReply, FontSize = 11, Foreground = StudioTheme.BrushEmeraldGood, TextWrapping = TextWrapping.Wrap,
            });
        }
        card.Child = sp;
        _stack.Children.Add(card);
        while (_stack.Children.Count > MaxItems) _stack.Children.RemoveAt(0);
        _scroll.ScrollToEnd();
    }

    public void Clear() => _stack.Children.Clear();
}
