using System.Diagnostics;
using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Platform.Storage;
using Avalonia.Threading;
using Studio.App.Infrastructure;
using Studio.App.Persistence;
using Studio.Contracts;
using Studio.Contracts.Database;

namespace Studio.App.UI;

/// <summary>
/// Không gian 1 (macOS + Windows) — Offline Avatar Studio Wizard 4 bước:
///   1. Chân dung 9:16 &amp; đặt Packshot thật lên bàn (kéo thả hoặc slider, khoá 100% pixel bao bì)
///   2. Cấu hình Prompt &amp; xử lý Video I2V Static Mask Ping-Pong
///   3. Quét FaceMeshGateChecker, tách nền RGBA &amp; xem thử Ping-Pong 25 FPS
///   4. Xuất gói .avpkg &amp; khoá 1-Shop-1-Unique-Avatar vào SQLite
/// </summary>
public sealed class AvatarStudioView : UserControl, IDisposable
{
    private readonly StudioRepository _repo;
    private readonly AppPaths _paths;

    private readonly StudioButton[] _stepTabs = new StudioButton[4];
    private readonly Control[] _stepPages = new Control[4];
    private readonly AvatarStageControl _stage = new();
    private readonly TextBox _logBox = new()
    {
        IsReadOnly = true, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap,
        Background = StudioTheme.BrushBgInput, Foreground = StudioTheme.BrushTextSecondary,
        BorderBrush = StudioTheme.BrushBorderInput, BorderThickness = new Thickness(1),
        CornerRadius = new CornerRadius(7), Padding = new Thickness(10, 8),
        FontFamily = StudioTheme.MonoFont, FontSize = 11.5,
        Watermark = "Nhật ký xử lý offline (compose_packshot, postprocess_idle, FaceMesh Gate, .avpkg)...",
    };
    private readonly StudioStatusPill _shopPill = new("Chưa chọn shop");

    // Step 1
    private readonly StudioTextBox _keyframeBox = new("Kéo-thả hoặc chọn ảnh chân dung 9:16 (PNG/JPG)...");
    private readonly StudioTextBox _packshotBox = new("Kéo-thả hoặc chọn ảnh sản phẩm thật...");
    private readonly Slider _cxTrack = new() { Minimum = 120, Maximum = 960, Value = 880 };
    private readonly Slider _byTrack = new() { Minimum = 900, Maximum = 1900, Value = 1815 };
    private readonly Slider _hTrack = new() { Minimum = 160, Maximum = 620, Value = 340 };
    private readonly TextBlock _packCoordLbl = new() { FontFamily = StudioTheme.MonoFont, FontSize = 11.5, Foreground = StudioTheme.BrushTextSecondary, VerticalAlignment = VerticalAlignment.Center };
    private readonly StudioStatusPill _packVerifyPill = new("Chưa ghép bao bì");

    // Step 2
    private readonly StudioTextBox _posPromptBox = new("Positive Prompt...") { AcceptsReturn = true, Height = 82, TextWrapping = TextWrapping.Wrap };
    private readonly StudioTextBox _negPromptBox = new("Negative Prompt...") { AcceptsReturn = true, Height = 64, TextWrapping = TextWrapping.Wrap };
    private readonly StudioTextBox _videoBox = new("Video cử động nền 25 FPS (.mp4)...");
    private readonly NumericUpDown _framesSpin = new() { Minimum = 50, Maximum = 250, Increment = 5, Value = 60, Width = 120 };

    // Step 3
    private readonly StudioStatusPill _gateVerdictPill = new("Chưa quét kiểm định");
    private readonly TextBlock _gateMetricsLabel = new()
    {
        FontFamily = StudioTheme.MonoFont, FontSize = 12, Foreground = StudioTheme.BrushTextSecondary,
        TextWrapping = TextWrapping.Wrap,
    };
    private readonly StudioButton _playLoopBtn = new("Xem thử Ping-Pong", StudioButtonVariant.SuccessTeal, StudioIcon.Play) { IsEnabled = false };
    private readonly StudioPillToggle _rgbaToggle = new("Xem lớp RGBA Tách nền", StudioTheme.SkyInfo);

    // Step 4
    private readonly TextBlock _targetShopLabel = new() { FontWeight = FontWeight.Bold, Foreground = StudioTheme.BrushTextPrimary, Text = "Chưa gắn gian hàng đích" };
    private readonly StudioTextBox _avatarIdBox = new("vd: av_shop01_studio_v3");
    private readonly ComboBox _engineCombo = new() { HorizontalAlignment = HorizontalAlignment.Stretch };
    private readonly StudioTextBox _voiceWavBox = new("Tuỳ chọn WAV giọng mẫu 15-30s (VieNeu-TTS)...");
    private readonly StudioStatusPill _bindStatusPill = new("Chưa xuất .avpkg");

    private readonly DispatcherTimer _pingPongTimer = new() { Interval = TimeSpan.FromMilliseconds(40) };
    private readonly List<Bitmap> _loopRgbFrames = new();
    private readonly List<Bitmap> _loopRgbaFrames = new();
    private int _loopIdx;
    private int _loopDir = 1;
    private bool _loopPlaying;
    private int _currentStep;
    private string? _lastCompositePath;
    private string? _lastMaskPath;
    private ShopProfileRow? _shop;
    private ShopUiSettings _uiSettings = new();

    public AvatarStudioView(StudioRepository repo, AppPaths paths)
    {
        _repo = repo;
        _paths = paths;
        Background = StudioTheme.BrushBgShell;
        BuildLayout();
        _pingPongTimer.Tick += (_, _) => StepPingPong();
        ShowStep(0);
    }

    private Window? OwnerWin => TopLevel.GetTopLevel(this) as Window;

    public void AttachShop(ShopProfileRow shop)
    {
        _shop = shop;
        _shopPill.SetState($"{shop.ShopName} ({shop.ShopeeUid})", StudioTheme.TealGood);
        _targetShopLabel.Text = $"Hồ sơ khoá đích (1-Shop-1-Unique): {shop.ShopName}  [{shop.ShopeeUid}]";
        if (string.IsNullOrWhiteSpace(_avatarIdBox.Text))
            _avatarIdBox.Text = $"av_{shop.ShopeeUid.Replace("shopee_vn_", "s")}_v1";

        var sp = _paths.ForShop(shop.ShopeeUid);
        _uiSettings = ShopUiSettingsStore.Load(sp);
        _cxTrack.Value = Math.Clamp(_uiSettings.PackshotCenterX, _cxTrack.Minimum, _cxTrack.Maximum);
        _byTrack.Value = Math.Clamp(_uiSettings.PackshotBaseY, _byTrack.Minimum, _byTrack.Maximum);
        _hTrack.Value = Math.Clamp(_uiSettings.PackshotHeightPx, _hTrack.Minimum, _hTrack.Maximum);
        _posPromptBox.Text = _uiSettings.MotionPositivePrompt;
        _negPromptBox.Text = _uiSettings.MotionNegativePrompt;
        UpdatePackshotTransform();
    }

    private void BuildLayout()
    {
        var root = new Grid { ColumnDefinitions = new ColumnDefinitions("1.28*,*"), RowDefinitions = new RowDefinitions("Auto,*"), Margin = new Thickness(12, 10, 12, 12), ColumnSpacing = 12, RowSpacing = 10 };

        // Stepper bar
        var topGrid = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), ColumnSpacing = 10 };
        var stepRail = new Border
        {
            Background = new SolidColorBrush(Color.FromRgb(220, 217, 209)),
            BorderBrush = StudioTheme.BrushBorderSubtle,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(9),
            Padding = new Thickness(3),
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        var stepFlow = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 3 };
        string[] labels = { "01 Chân dung & Packshot", "02 Video Cử động Nền", "03 FaceMesh & Ping-Pong", "04 Xuất & Khoá .avpkg" };
        for (var i = 0; i < 4; i++)
        {
            var idx = i;
            var btn = new StudioButton(labels[i], StudioButtonVariant.GhostDark) { Padding = new Thickness(11, 5), MinHeight = 28 };
            btn.Click += (_, _) => ShowStep(idx);
            _stepTabs[i] = btn;
            stepFlow.Children.Add(btn);
        }
        stepRail.Child = stepFlow;
        Grid.SetColumn(stepRail, 0);
        Grid.SetColumn(_shopPill, 1);
        topGrid.Children.Add(stepRail);
        topGrid.Children.Add(_shopPill);
        Grid.SetColumnSpan(topGrid, 2);
        root.Children.Add(topGrid);

        // Left: Step body + Next/Prev + Log
        var leftGrid = new Grid { RowDefinitions = new RowDefinitions("2.25*,Auto,*"), RowSpacing = 10 };
        var stepHost = new Grid();
        _stepPages[0] = BuildStep1Card();
        _stepPages[1] = BuildStep2Card();
        _stepPages[2] = BuildStep3Card();
        _stepPages[3] = BuildStep4Card();
        foreach (var p in _stepPages) { p.IsVisible = false; stepHost.Children.Add(p); }

        var nav = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*,Auto") };
        var prevBtn = new StudioButton("Bước trước", StudioButtonVariant.SecondarySlate, StudioIcon.ArrowLeft);
        var nextBtn = new StudioButton("Bước tiếp theo", StudioButtonVariant.PrimaryOrange, StudioIcon.ArrowRight);
        prevBtn.Click += (_, _) => ShowStep(Math.Max(0, _currentStep - 1));
        nextBtn.Click += (_, _) => ShowStep(Math.Min(3, _currentStep + 1));
        Grid.SetColumn(prevBtn, 0); Grid.SetColumn(nextBtn, 2);
        nav.Children.Add(prevBtn); nav.Children.Add(nextBtn);

        var logCard = new StudioCard("Nhật ký Đóng gói & Kiểm định", StudioTheme.TextSecondary, StudioIcon.Sliders) { BodyContent = _logBox };
        logCard.SetBodyPadding(new Thickness(10));
        Grid.SetRow(stepHost, 0); Grid.SetRow(nav, 1); Grid.SetRow(logCard, 2);
        leftGrid.Children.Add(stepHost); leftGrid.Children.Add(nav); leftGrid.Children.Add(logCard);

        // Right: Interactive 9:16 Matte Dark Monitor inside Light Studio
        var stageCard = new StudioCard("Sân khấu Monitor 9:16", StudioTheme.ShopeeOrange, StudioIcon.Broadcast);
        _stage.FilesDropped += OnStageFilesDropped;
        _stage.PackshotDragged += (cx, by) =>
        {
            _cxTrack.Value = Math.Clamp(cx, _cxTrack.Minimum, _cxTrack.Maximum);
            _byTrack.Value = Math.Clamp(by, _byTrack.Minimum, _byTrack.Maximum);
            UpdatePackshotTransform();
        };
        var stageWrap = new Grid { RowDefinitions = new RowDefinitions("*,Auto"), RowSpacing = 8 };
        stageWrap.Children.Add(new Border
        {
            Background = StudioTheme.BrushBgMonitor, CornerRadius = new CornerRadius(10), Padding = new Thickness(4), Child = _stage,
        });
        var hint = new TextBlock
        {
            Text = "Kéo-thả PNG/JPG/MP4 vào sân khấu • Kéo chuột trên bàn để đặt vị trí vùng bảo toàn bao bì",
            FontSize = 11, Foreground = StudioTheme.BrushTextDim, TextAlignment = TextAlignment.Center, TextWrapping = TextWrapping.Wrap,
        };
        Grid.SetRow(hint, 1);
        stageWrap.Children.Add(hint);
        stageCard.BodyContent = stageWrap;

        Grid.SetRow(leftGrid, 1); Grid.SetColumn(leftGrid, 0);
        Grid.SetRow(stageCard, 1); Grid.SetColumn(stageCard, 1);
        root.Children.Add(leftGrid); root.Children.Add(stageCard);
        Content = root;
    }

    private Control BuildStep1Card()
    {
        var card = new StudioCard("Bước 1 — Chân dung MC 9:16 & Đặt Packshot (Khoá pixel bao bì)", StudioTheme.ShopeeOrange, StudioIcon.Sliders);
        card.AddHeaderControl(_packVerifyPill);

        var grid = new Grid { ColumnDefinitions = new ColumnDefinitions("128,*,Auto"), RowDefinitions = new RowDefinitions("Auto,Auto,Auto,Auto,Auto,Auto,*"), RowSpacing = 8, ColumnSpacing = 8 };
        AddFieldRow(grid, 0, "Chân dung 9:16:", _keyframeBox, MakeBrowseBtn(_keyframeBox, "Chọn chân dung 9:16", p => _stage.LoadBaseImage(p), "*.png", "*.jpg", "*.jpeg", "*.webp"));
        AddFieldRow(grid, 1, "Packshot thật:", _packshotBox, MakeBrowseBtn(_packshotBox, "Chọn ảnh Packshot", p => { _stage.LoadPackshotImage(p); UpdatePackshotTransform(); }, "*.png", "*.jpg", "*.jpeg", "*.webp"));

        _cxTrack.PropertyChanged += (_, e) => { if (e.Property == Slider.ValueProperty) UpdatePackshotTransform(); };
        _byTrack.PropertyChanged += (_, e) => { if (e.Property == Slider.ValueProperty) UpdatePackshotTransform(); };
        _hTrack.PropertyChanged += (_, e) => { if (e.Property == Slider.ValueProperty) UpdatePackshotTransform(); };
        AddFieldRow(grid, 2, "Vị trí ngang X:", _cxTrack, _packCoordLbl);
        AddFieldRow(grid, 3, "Chân đế bàn Y:", _byTrack, null);
        AddFieldRow(grid, 4, "Chiều cao hộp:", _hTrack, null);

        var actFlow = new WrapPanel { Orientation = Orientation.Horizontal };
        var sampleBtn = new StudioButton("Nạp bộ mẫu", StudioButtonVariant.SecondarySlate, StudioIcon.Refresh) { Margin = new Thickness(0, 0, 8, 4) };
        sampleBtn.Click += (_, _) => { LoadSampleStageAssets(); UseSampleIdleVideo(); };
        var composeBtn = new StudioButton("Ghép Packshot & Khoá Bao bì", StudioButtonVariant.PrimaryOrange, StudioIcon.Lock) { Margin = new Thickness(0, 0, 0, 4) };
        composeBtn.Click += async (_, _) => await RunWithButtonBusyAsync(composeBtn, "Đang ghép Packshot...", ComposePackshotAsync);
        actFlow.Children.Add(sampleBtn); actFlow.Children.Add(composeBtn);
        Grid.SetRow(actFlow, 5); Grid.SetColumn(actFlow, 1); Grid.SetColumnSpan(actFlow, 2);
        grid.Children.Add(actFlow);

        var guide = new TextBlock
        {
            Text = "Chân dung nhìn thẳng 0° Yaw/Pitch, môi khép kín, cằm sáng đều. Bao bì ghép qua compose_packshot.py được khoá 100% pixel gốc.",
            Foreground = StudioTheme.BrushTextSecondary, FontSize = 11.5, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 0),
        };
        Grid.SetRow(guide, 6); Grid.SetColumnSpan(guide, 3);
        grid.Children.Add(guide);
        card.BodyContent = new ScrollViewer { Content = grid };
        UpdatePackshotTransform();
        return card;
    }

    private Control BuildStep2Card()
    {
        var card = new StudioCard("Bước 2 — Cấu hình Sinh Video Cử động Nền (Môi khép)", StudioTheme.TextSecondary, StudioIcon.Broadcast);
        _posPromptBox.Text = _uiSettings.MotionPositivePrompt;
        _negPromptBox.Text = _uiSettings.MotionNegativePrompt;

        var grid = new Grid { ColumnDefinitions = new ColumnDefinitions("132,*,Auto"), RowDefinitions = new RowDefinitions("Auto,Auto,Auto,Auto,Auto"), RowSpacing = 8, ColumnSpacing = 8 };
        AddFieldRow(grid, 0, "Positive Prompt:", _posPromptBox, null, spanInput: 2);
        AddFieldRow(grid, 1, "Negative Prompt:", _negPromptBox, null, spanInput: 2);
        AddFieldRow(grid, 2, "Video I2V 25 FPS:", _videoBox, MakeBrowseBtn(_videoBox, "Chọn Video MP4", null, "*.mp4", "*.mov"));

        var optFlow = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 10 };
        optFlow.Children.Add(new TextBlock { Text = "Số khung/vòng:", Foreground = StudioTheme.BrushTextSecondary, VerticalAlignment = VerticalAlignment.Center });
        optFlow.Children.Add(_framesSpin);
        var sampleVid = new StudioButton("Nạp video mẫu hệ thống", StudioButtonVariant.SecondarySlate, StudioIcon.Refresh);
        sampleVid.Click += (_, _) => UseSampleIdleVideo();
        optFlow.Children.Add(sampleVid);
        Grid.SetRow(optFlow, 3); Grid.SetColumn(optFlow, 1); Grid.SetColumnSpan(optFlow, 2);
        grid.Children.Add(optFlow);

        var actFlow = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        var savePromptBtn = new StudioButton("Lưu cấu hình Prompt", StudioButtonVariant.SecondarySlate, StudioIcon.Check);
        savePromptBtn.Click += async (_, _) => await SaveUiSettingsWithNoticeAsync();
        var postBtn = new StudioButton("Áp Static Mask & Nối Ping-Pong", StudioButtonVariant.PrimaryOrange, StudioIcon.Sliders);
        postBtn.Click += async (_, _) => await RunWithButtonBusyAsync(postBtn, "Đang xử lý Ping-Pong...", PostprocessIdleVideoAsync);
        actFlow.Children.Add(savePromptBtn); actFlow.Children.Add(postBtn);
        Grid.SetRow(actFlow, 4); Grid.SetColumn(actFlow, 1); Grid.SetColumnSpan(actFlow, 2);
        grid.Children.Add(actFlow);

        card.BodyContent = new ScrollViewer { Content = grid };
        return card;
    }

    private Control BuildStep3Card()
    {
        var card = new StudioCard("Bước 3 — Kiểm định FaceMesh, Tách nền RGBA & Xem thử", StudioTheme.TextSecondary, StudioIcon.ShieldCheck);
        card.AddHeaderControl(_gateVerdictPill);

        var grid = new Grid { RowDefinitions = new RowDefinitions("Auto,*,Auto"), RowSpacing = 10 };
        var topFlow = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 10 };
        var scanBtn = new StudioButton("Quét FaceMesh & Tách nền RGBA", StudioButtonVariant.PrimaryOrange, StudioIcon.ShieldCheck);
        scanBtn.Click += async (_, _) => await RunWithButtonBusyAsync(scanBtn, "Đang quét FaceMesh...", RunStage1AuditAsync);
        _rgbaToggle.IsCheckedChanged += (_, _) => RenderCurrentLoopFrame();
        topFlow.Children.Add(scanBtn); topFlow.Children.Add(_rgbaToggle);

        _gateMetricsLabel.Text = "Chưa chạy quét FaceMeshGateChecker.\nBấm \"Quét FaceMesh & Tách nền RGBA\" để kiểm tra góc quay (|Yaw|, |Pitch| <= 15°) và xem thử vòng lặp Ping-Pong.";
        var box = new Border
        {
            Background = StudioTheme.BrushBgInput, BorderBrush = StudioTheme.BrushBorderSubtle, BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(7), Padding = new Thickness(12), Child = _gateMetricsLabel,
        };

        _playLoopBtn.Click += (_, _) => TogglePingPongPlayback();
        Grid.SetRow(topFlow, 0); Grid.SetRow(box, 1); Grid.SetRow(_playLoopBtn, 2);
        grid.Children.Add(topFlow); grid.Children.Add(box); grid.Children.Add(_playLoopBtn);
        card.BodyContent = grid;
        return card;
    }

    private Control BuildStep4Card()
    {
        var card = new StudioCard("Bước 4 — Xuất & Khoá Gói .avpkg vào Hồ sơ Shop", StudioTheme.EmeraldGood, StudioIcon.Lock);
        card.AddHeaderControl(_bindStatusPill);

        foreach (var e in new[] { EngineType.UltralightOnnx, EngineType.MuseTalkV15Fp16, EngineType.DittoTrt })
            _engineCombo.Items.Add(e);
        _engineCombo.SelectedIndex = 0;

        var grid = new Grid { ColumnDefinitions = new ColumnDefinitions("132,*,Auto"), RowDefinitions = new RowDefinitions("Auto,Auto,Auto,Auto,Auto,*"), RowSpacing = 8, ColumnSpacing = 8 };
        Grid.SetColumnSpan(_targetShopLabel, 3);
        grid.Children.Add(_targetShopLabel);
        AddFieldRow(grid, 1, "Avatar ID:", _avatarIdBox, null, spanInput: 2);
        AddFieldRow(grid, 2, "Engine Lip-Sync:", _engineCombo, null, spanInput: 2);
        AddFieldRow(grid, 3, "Giọng mẫu WAV:", _voiceWavBox, MakeBrowseBtn(_voiceWavBox, "Chọn WAV", null, "*.wav"));

        var bakeBtn = new StudioButton("Xuất .avpkg & Khoá cứng 1-Shop-1-Unique-Avatar", StudioButtonVariant.PrimaryOrange, StudioIcon.Lock);
        bakeBtn.Click += async (_, _) => await RunWithButtonBusyAsync(bakeBtn, "Đang đóng gói .avpkg...", BakeAndBindAsync);
        Grid.SetRow(bakeBtn, 4); Grid.SetColumn(bakeBtn, 1); Grid.SetColumnSpan(bakeBtn, 2);
        grid.Children.Add(bakeBtn);

        var note = new TextBlock
        {
            Text = $"Nền tảng hiện tại: {(OperatingSystem.IsMacOS() ? "macOS (VideoToolbox / CPU / CoreML)" : "Windows (NVENC / CPU)")}. Hệ thống khoá face_hash SHA-256 + bound_shop_id chống dùng chung Avatar giữa các Shop.",
            Foreground = StudioTheme.BrushTextSecondary, FontSize = 11.5, TextWrapping = TextWrapping.Wrap,
        };
        Grid.SetRow(note, 5); Grid.SetColumnSpan(note, 3);
        grid.Children.Add(note);
        card.BodyContent = grid;
        return card;
    }

    private static void AddFieldRow(Grid g, int row, string label, Control input, Control? rightCtrl, int spanInput = 1)
    {
        var lbl = new TextBlock { Text = label, Foreground = StudioTheme.BrushTextSecondary, FontWeight = FontWeight.SemiBold, FontSize = 12, VerticalAlignment = VerticalAlignment.Center };
        Grid.SetRow(lbl, row); Grid.SetColumn(lbl, 0);
        Grid.SetRow(input, row); Grid.SetColumn(input, 1);
        if (spanInput > 1) Grid.SetColumnSpan(input, spanInput);
        g.Children.Add(lbl); g.Children.Add(input);
        if (rightCtrl is not null)
        {
            Grid.SetRow(rightCtrl, row); Grid.SetColumn(rightCtrl, 2);
            g.Children.Add(rightCtrl);
        }
    }

    private StudioButton MakeBrowseBtn(StudioTextBox target, string title, Action<string>? onPicked, params string[] patterns)
    {
        var b = new StudioButton("Chọn tệp", StudioButtonVariant.SecondarySlate);
        b.Click += async (_, _) =>
        {
            var path = await StudioTheme.PickOpenFileAsync(this, title, patterns);
            if (path is null) return;
            target.Text = path;
            onPicked?.Invoke(path);
        };
        return b;
    }

    private void ShowStep(int step)
    {
        _currentStep = Math.Clamp(step, 0, 3);
        for (var i = 0; i < 4; i++)
        {
            _stepPages[i].IsVisible = i == _currentStep;
            _stepTabs[i].Variant = i == _currentStep ? StudioButtonVariant.SecondarySlate : StudioButtonVariant.GhostDark;
            _stepTabs[i].BorderThickness = new Thickness(i == _currentStep ? 1 : 0);
        }
        _stage.ShowPackshotGuide = _currentStep == 0;
        if (_currentStep != 2 && _loopPlaying) TogglePingPongPlayback();
    }

    private void OnStageFilesDropped(string[] files)
    {
        foreach (var f in files)
        {
            var ext = Path.GetExtension(f).ToLowerInvariant();
            if (ext is ".mp4" or ".mov" or ".webm") { _videoBox.Text = f; AppendLog($"Đã nhận video I2V: {Path.GetFileName(f)}"); }
            else if (ext is ".png" or ".jpg" or ".jpeg" or ".webp")
            {
                if (string.IsNullOrWhiteSpace(_keyframeBox.Text) || Path.GetFileName(f).Contains("host", StringComparison.OrdinalIgnoreCase))
                {
                    _keyframeBox.Text = f; _stage.LoadBaseImage(f); AppendLog($"Đã nạp chân dung: {Path.GetFileName(f)}");
                }
                else
                {
                    _packshotBox.Text = f; _stage.LoadPackshotImage(f); UpdatePackshotTransform(); AppendLog($"Đã đặt packshot: {Path.GetFileName(f)}");
                }
            }
        }
    }

    private void UpdatePackshotTransform()
    {
        int cx = (int)Math.Round(_cxTrack.Value), by = (int)Math.Round(_byTrack.Value), h = (int)Math.Round(_hTrack.Value);
        _packCoordLbl.Text = $"X={cx} Y={by} H={h}";
        _stage.SetPackshotGeometry(cx, by, h);
    }

    private void SaveUiSettings()
    {
        if (_shop is null) return;
        _uiSettings = _uiSettings with
        {
            PackshotCenterX = (int)Math.Round(_cxTrack.Value),
            PackshotBaseY = (int)Math.Round(_byTrack.Value),
            PackshotHeightPx = (int)Math.Round(_hTrack.Value),
            MotionPositivePrompt = (_posPromptBox.Text ?? "").Trim(),
            MotionNegativePrompt = (_negPromptBox.Text ?? "").Trim(),
        };
        ShopUiSettingsStore.Save(_paths.ForShop(_shop.ShopeeUid), _uiSettings);
        AppendLog("Đã lưu tọa độ Packshot & Prompt cử động nền.");
    }

    private void LoadSampleStageAssets()
    {
        var root = AppPaths.FindRepoRoot();
        var kfDir = Path.Combine(root, "assets", "avatar_keyframes");
        var kf = Directory.Exists(kfDir)
            ? Directory.EnumerateFiles(kfDir, "*1080x1920*.png").OrderBy(x => x, StringComparer.Ordinal).FirstOrDefault()
              ?? Directory.EnumerateFiles(kfDir, "*.jpg").OrderBy(x => x, StringComparer.Ordinal).FirstOrDefault()
            : null;
        if (kf is not null) { _keyframeBox.Text = kf; _stage.LoadBaseImage(kf); AppendLog($"Đã nạp chân dung mẫu: {Path.GetFileName(kf)}"); }
        var comp = Path.Combine(root, "assets", "composites", "host_with_product_1080x1920.png");
        var mask = Path.Combine(root, "assets", "composites", "host_with_product_1080x1920_product_mask.png");
        if (File.Exists(comp) && File.Exists(mask))
        {
            _lastCompositePath = comp; _lastMaskPath = mask;
            _stage.LoadCompositeResult(comp);
            _packVerifyPill.SetState("Đã nạp mẫu composite", StudioTheme.EmeraldGood);
            AppendLog($"Đã nạp composite & mask mẫu: {Path.GetFileName(comp)}");
        }
    }

    private void UseSampleIdleVideo()
    {
        var sample = Path.Combine(AppPaths.FindRepoRoot(), "assets", "video", "_synthetic_test", "idle", "idle_listening_pingpong_25fps.mp4");
        _videoBox.Text = File.Exists(sample) ? sample : _videoBox.Text;
        AppendLog(File.Exists(sample) ? $"Đã chọn video mẫu: {sample}" : $"Không tìm thấy {sample}");
    }

    private static async Task RunWithButtonBusyAsync(StudioButton btn, string busyText, Func<Task> work)
    {
        var orig = btn.Text;
        btn.IsEnabled = false;
        btn.Text = busyText;
        try { await work(); }
        finally { btn.Text = orig; btn.IsEnabled = true; }
    }

    private async Task SaveUiSettingsWithNoticeAsync()
    {
        if (_shop is null)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn Shop", "Hãy chọn gian hàng ở tab Đa Gian hàng trước.");
            return;
        }
        SaveUiSettings();
        if (OwnerWin is { } win) await StudioDialogHelper.ConfirmAsync(win, "Đã lưu", $"Đã lưu cấu hình Prompt & Tọa độ Packshot cho {_shop.ShopName}.");
    }

    private async Task ComposePackshotAsync()
    {
        if (!File.Exists(_keyframeBox.Text) || !File.Exists(_packshotBox.Text))
        {
            AppendLog("Thiếu ảnh chân dung 9:16 hoặc ảnh packshot.");
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Thiếu ảnh đầu vào", "Hãy chọn đủ 'Chân dung 9:16' và 'Packshot thật' (hoặc bấm 'Nạp ảnh mẫu').");
            return;
        }
        var outDir = Path.Combine(Path.GetTempPath(), "avlive_studio_ui"); Directory.CreateDirectory(outDir);
        var outPath = Path.Combine(outDir, $"composite_{Guid.NewGuid():N}.png");
        var args = $"--base \"{_keyframeBox.Text}\" --product \"{_packshotBox.Text}\" --out \"{outPath}\" --cx {(int)_cxTrack.Value} --base-y {(int)_byTrack.Value} --height {(int)_hTrack.Value}";
        var code = await RunPythonToolAsync("tools/compose_packshot.py", args);
        if (code == 0 && File.Exists(outPath))
        {
            _lastCompositePath = outPath;
            _lastMaskPath = Path.Combine(outDir, Path.GetFileNameWithoutExtension(outPath) + "_product_mask.png");
            _stage.LoadCompositeResult(outPath);
            _packVerifyPill.SetState("Bao bì khoá SHA-256", StudioTheme.EmeraldGood);
            SaveUiSettings();
        }
        else _packVerifyPill.SetState("Ghép lỗi", StudioTheme.CrimsonDanger);
    }

    private async Task PostprocessIdleVideoAsync()
    {
        if (!File.Exists(_videoBox.Text))
        {
            AppendLog("Vui lòng chọn video I2V (.mp4) trước.");
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa có Video I2V", "Hãy chọn tệp Video MP4 hoặc bấm 'Nạp video mẫu hệ thống'.");
            return;
        }
        var refImg = _lastCompositePath; var maskImg = _lastMaskPath;
        if (string.IsNullOrEmpty(refImg) || !File.Exists(refImg) || string.IsNullOrEmpty(maskImg) || !File.Exists(maskImg))
        {
            var root = AppPaths.FindRepoRoot();
            var fbRef = Path.Combine(root, "assets", "composites", "host_with_product_1080x1920.png");
            var fbMask = Path.Combine(root, "assets", "composites", "host_with_product_1080x1920_product_mask.png");
            if (File.Exists(fbRef) && File.Exists(fbMask)) { refImg = fbRef; maskImg = fbMask; AppendLog("Dùng reference + mask mẫu hệ thống."); }
            else { AppendLog("Cần hoàn thành Bước 1 trước khi áp Static Mask."); return; }
        }
        var outDir = Path.Combine(Path.GetTempPath(), $"avlive_idle_{Guid.NewGuid():N}");
        var code = await RunPythonToolAsync("tools/postprocess_idle_loop.py", $"--video \"{_videoBox.Text}\" --reference \"{refImg}\" --mask \"{maskImg}\" --out-dir \"{outDir}\"");
        var loopMp4 = Path.Combine(outDir, "idle_listening_pingpong_25fps.mp4");
        if (code == 0 && File.Exists(loopMp4)) { _videoBox.Text = loopMp4; AppendLog($"Đã xuất Static Mask Ping-Pong: {loopMp4}"); }
    }

    private async Task RunStage1AuditAsync()
    {
        if (!File.Exists(_videoBox.Text)) { AppendLog("Chưa có video đầu vào để quét FaceMesh."); return; }
        StopAndClearLoopFrames();
        var tmpDir = Path.Combine(Path.GetTempPath(), $"avlive_gate_{Guid.NewGuid():N}");
        Directory.CreateDirectory(tmpDir);
        var scriptPath = Path.Combine(tmpDir, "run_gate.py");
        var pyCode = """
import json, pathlib, sys, av
from PIL import Image
from broadcast_engine.avpkg.facemesh_gate import FaceMeshGateChecker
from broadcast_engine.avpkg.matting import BorderFloodMatting

video_path = sys.argv[1]
out_dir = pathlib.Path(sys.argv[2])
c = av.open(video_path)
mat = BorderFloodMatting(tolerance=14, feather_px=3)
rgba_frames = []
cnt = 0
for i, fr in enumerate(c.decode(video=0)):
    if i >= 16: break
    rgba = mat.extract_rgba(fr.to_ndarray(format="bgr24"))
    rgba_frames.append(rgba)
    Image.fromarray(fr.to_ndarray(format="rgb24")).resize((360, 640)).save(out_dir / f"rgb_{i:02d}.png")
    Image.fromarray(rgba).resize((360, 640)).save(out_dir / f"rgba_{i:02d}.png")
    cnt += 1
rep, _ = FaceMeshGateChecker().check_frames(rgba_frames)
res = {"passed": rep.passed, "checked": rep.frames_checked, "rejected": rep.frames_rejected,
       "yaw": rep.max_abs_yaw_deg, "pitch": rep.max_abs_pitch_deg, "detector": rep.detector, "count": cnt}
(out_dir / "report.json").write_text(json.dumps(res), encoding="utf-8")
""";
        File.WriteAllText(scriptPath, pyCode);
        var code = await RunPythonProcessAsync(AppPaths.FindRepoRoot(), $"\"{scriptPath}\" \"{_videoBox.Text}\" \"{tmpDir}\"");
        var reportPath = Path.Combine(tmpDir, "report.json");
        if (code == 0 && File.Exists(reportPath))
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(reportPath));
            var r = doc.RootElement;
            var passed = r.GetProperty("passed").GetBoolean();
            _gateVerdictPill.SetState(passed ? "GATE ĐẠT" : "BỊ LOẠI", passed ? StudioTheme.EmeraldGood : StudioTheme.CrimsonDanger);
            _gateMetricsLabel.Text = $"Bộ kiểm định: {r.GetProperty("detector").GetString()}\nKhung quét: {r.GetProperty("checked").GetInt32()} | Loại: {r.GetProperty("rejected").GetInt32()}\nYaw Max: {r.GetProperty("yaw").GetDouble():F2}° | Pitch Max: {r.GetProperty("pitch").GetDouble():F2}°";
            var cnt = r.GetProperty("count").GetInt32();
            for (var i = 0; i < cnt; i++)
            {
                var pRgb = Path.Combine(tmpDir, $"rgb_{i:02d}.png");
                var pRgba = Path.Combine(tmpDir, $"rgba_{i:02d}.png");
                if (File.Exists(pRgb)) _loopRgbFrames.Add(new Bitmap(pRgb));
                if (File.Exists(pRgba)) _loopRgbaFrames.Add(new Bitmap(pRgba));
            }
            _playLoopBtn.IsEnabled = _loopRgbFrames.Count > 0;
            _loopIdx = 0; _loopDir = 1;
            RenderCurrentLoopFrame();
        }
        try { Directory.Delete(tmpDir, true); } catch (IOException) { }
    }

    private void TogglePingPongPlayback()
    {
        if (_loopRgbFrames.Count == 0) return;
        _loopPlaying = !_loopPlaying;
        if (_loopPlaying) { _playLoopBtn.Text = "Tạm dừng Ping-Pong"; _pingPongTimer.Start(); }
        else { _pingPongTimer.Stop(); _playLoopBtn.Text = "Xem thử Ping-Pong"; }
    }

    private void StepPingPong()
    {
        var list = _rgbaToggle.IsChecked == true ? _loopRgbaFrames : _loopRgbFrames;
        if (list.Count > 1)
        {
            _loopIdx += _loopDir;
            if (_loopIdx >= list.Count - 1) { _loopIdx = list.Count - 1; _loopDir = -1; }
            else if (_loopIdx <= 0) { _loopIdx = 0; _loopDir = 1; }
        }
        RenderCurrentLoopFrame();
    }

    private void RenderCurrentLoopFrame()
    {
        var list = _rgbaToggle.IsChecked == true ? _loopRgbaFrames : _loopRgbFrames;
        if (list.Count == 0) return;
        _stage.ShowLoopBitmap(list[Math.Clamp(_loopIdx, 0, list.Count - 1)], _rgbaToggle.IsChecked == true);
    }

    private async Task BakeAndBindAsync()
    {
        if (_shop is null)
        {
            AppendLog("Chưa chọn gian hàng đích.");
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn Shop", "Hãy chọn gian hàng ở tab Đa Gian hàng trước khi xuất .avpkg.");
            return;
        }
        var avatarId = (_avatarIdBox.Text ?? "").Trim();
        if (!File.Exists(_videoBox.Text) || !Patterns.AvatarId.IsMatch(avatarId))
        {
            AppendLog("Cần video I2V hợp lệ và avatar_id khớp ^[a-z][a-z0-9_]{2,63}$.");
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Thiếu thông tin", "Hãy nạp Video I2V ở Bước 2 và nhập Avatar ID hợp lệ (chữ thường, số, gạch dưới, ví dụ: av_shop01_v1).");
            return;
        }
        var sp = _paths.ForShop(_shop.ShopeeUid); sp.EnsureCreated();
        var pkgDir = Path.Combine(sp.AvatarsDir, avatarId + ".avpkg");
        var frames = (int)Math.Round(_framesSpin.Value ?? 60m);
        var voicePath = string.IsNullOrWhiteSpace(_voiceWavBox.Text) ? null : _voiceWavBox.Text.Trim();
        var voiceArg = voicePath is not null && File.Exists(voicePath) ? $" --voice-wav \"{voicePath}\"" : "";
        var code = await RunPythonToolAsync("tools/engine_make_avpkg.py",
            $"--video \"{_videoBox.Text}\" --out \"{pkgDir}\" --shop {_shop.ShopeeUid} --frames {frames} --avatar-id \"{avatarId}\" --facemesh-gate{voiceArg}");
        if (code != 0) { _bindStatusPill.SetState("Đóng gói lỗi", StudioTheme.CrimsonDanger); return; }

        var manifestBytes = File.ReadAllBytes(Path.Combine(pkgDir, "manifest.json"));
        using var mdoc = JsonDocument.Parse(manifestBytes);
        var faceHash = mdoc.RootElement.TryGetProperty("face_hash", out var fh) && fh.GetString() is { Length: 64 } s
            ? s : Convert.ToHexString(SHA256.HashData(manifestBytes)).ToLowerInvariant();
        var engine = _engineCombo.SelectedItem is EngineType et ? et : EngineType.UltralightOnnx;
        try
        {
            await _repo.BindUniqueAvatarAsync(_shop.Id, avatarId, pkgDir, engine, voicePath, faceHash, allowReplace: true);
            _bindStatusPill.SetState("Đã khoá .avpkg", StudioTheme.EmeraldGood);
            AppendLog($"ĐÃ KHOÁ THÀNH CÔNG: {pkgDir}\nface_hash={faceHash[..16]}... -> {_shop.ShopeeUid}");
        }
        catch (AvatarBindingException ex)
        {
            _bindStatusPill.SetState("Trùng Avatar", StudioTheme.CrimsonDanger);
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "1-Shop-1-Unique-Avatar", ex.Message);
        }
    }

    private async Task<int> RunPythonToolAsync(string scriptRel, string args)
    {
        var root = AppPaths.FindRepoRoot();
        return await RunPythonProcessAsync(root, $"\"{Path.Combine(root, scriptRel)}\" {args}");
    }

    private async Task<int> RunPythonProcessAsync(string root, string arguments)
    {
        var py = AppPaths.ResolveVenvPython(root);
        var psi = new ProcessStartInfo(py, arguments)
        {
            WorkingDirectory = root, RedirectStandardOutput = true, RedirectStandardError = true,
            UseShellExecute = false, CreateNoWindow = true,
        };
        psi.Environment["PYTHONPATH"] = string.Join(Path.PathSeparator,
            new[] { Path.Combine(root, "shared", "contracts", "python"), Path.Combine(root, "src", "Broadcast.Engine") });
        using var p = Process.Start(psi) ?? throw new InvalidOperationException("Không khởi chạy được Python.");
        var stdout = await p.StandardOutput.ReadToEndAsync();
        var stderr = await p.StandardError.ReadToEndAsync();
        await p.WaitForExitAsync();
        if (!string.IsNullOrWhiteSpace(stdout)) AppendLog(stdout.TrimEnd());
        if (!string.IsNullOrWhiteSpace(stderr)) AppendLog(stderr.TrimEnd());
        AppendLog($"[exit={p.ExitCode}]");
        return p.ExitCode;
    }

    private void AppendLog(string msg) => _logBox.Text = (_logBox.Text ?? "") + msg + Environment.NewLine;

    private void StopAndClearLoopFrames()
    {
        _pingPongTimer.Stop(); _loopPlaying = false; _playLoopBtn.Text = "Xem thử Ping-Pong";
        _stage.ClearLoopImage();
        foreach (var b in _loopRgbFrames) b.Dispose();
        foreach (var b in _loopRgbaFrames) b.Dispose();
        _loopRgbFrames.Clear(); _loopRgbaFrames.Clear();
    }

    public void Dispose()
    {
        StopAndClearLoopFrames();
        _stage.Dispose();
    }

    private sealed class AvatarStageControl : Control, IDisposable
    {
        private Bitmap? _baseImg;
        private Bitmap? _packshotImg;
        private Bitmap? _compositeImg;
        private Bitmap? _externalLoopRef;
        private bool _checkerboard;
        private int _cx = 880, _by = 1815, _h = 340;
        private bool _dragging;

        public bool ShowPackshotGuide { get; set; } = true;
        public event Action<string[]>? FilesDropped;
        public event Action<int, int>? PackshotDragged;

        public AvatarStageControl()
        {
            DragDrop.SetAllowDrop(this, true);
            AddHandler(DragDrop.DragOverEvent, (_, e) =>
            {
                e.DragEffects = e.DataTransfer.Contains(DataFormat.File) ? DragDropEffects.Copy : DragDropEffects.None;
            });
            AddHandler(DragDrop.DropEvent, (_, e) =>
            {
                var files = e.DataTransfer.TryGetFiles()?.Select(f => f.TryGetLocalPath()).Where(p => !string.IsNullOrWhiteSpace(p)).Cast<string>().ToArray();
                if (files is { Length: > 0 }) FilesDropped?.Invoke(files);
            });
        }

        public void LoadBaseImage(string path) { if (!File.Exists(path)) return; _baseImg?.Dispose(); _baseImg = new Bitmap(path); _compositeImg?.Dispose(); _compositeImg = null; _externalLoopRef = null; InvalidateVisual(); }
        public void LoadPackshotImage(string path) { if (!File.Exists(path)) return; _packshotImg?.Dispose(); _packshotImg = new Bitmap(path); _compositeImg?.Dispose(); _compositeImg = null; InvalidateVisual(); }
        public void LoadCompositeResult(string path) { if (!File.Exists(path)) return; _compositeImg?.Dispose(); _compositeImg = new Bitmap(path); _externalLoopRef = null; InvalidateVisual(); }
        public void ShowLoopBitmap(Bitmap bmp, bool checkerboard) { _externalLoopRef = bmp; _checkerboard = checkerboard; InvalidateVisual(); }
        public void ClearLoopImage() { _externalLoopRef = null; _checkerboard = false; InvalidateVisual(); }
        public void SetPackshotGeometry(int cx, int baseY, int h) { _cx = cx; _by = baseY; _h = h; InvalidateVisual(); }

        private Rect StageRect()
        {
            double aw = Math.Max(40, Bounds.Width - 20), ah = Math.Max(40, Bounds.Height - 20);
            const double r = 9.0 / 16.0;
            double w, h;
            if (aw / ah > r) { h = ah; w = h * r; } else { w = aw; h = w / r; }
            return new Rect((Bounds.Width - w) / 2, (Bounds.Height - h) / 2, w, h);
        }

        protected override void OnPointerPressed(PointerPressedEventArgs e)
        {
            var pt = e.GetPosition(this);
            if (ShowPackshotGuide && StageRect().Contains(pt)) { _dragging = true; EmitDrag(pt); }
            base.OnPointerPressed(e);
        }
        protected override void OnPointerMoved(PointerEventArgs e) { if (_dragging) EmitDrag(e.GetPosition(this)); base.OnPointerMoved(e); }
        protected override void OnPointerReleased(PointerReleasedEventArgs e) { _dragging = false; base.OnPointerReleased(e); }

        private void EmitDrag(Point p)
        {
            var sr = StageRect();
            int cx = (int)Math.Round((p.X - sr.X) * 1080.0 / Math.Max(1, sr.Width));
            int by = (int)Math.Round((p.Y - sr.Y) * 1920.0 / Math.Max(1, sr.Height));
            PackshotDragged?.Invoke(Math.Clamp(cx, 120, 960), Math.Clamp(by, 900, 1900));
        }

        public override void Render(DrawingContext ctx)
        {
            ctx.FillRectangle(StudioTheme.BrushBgMonitor, new Rect(Bounds.Size), 8);
            var sr = StageRect();
            ctx.FillRectangle(new SolidColorBrush(Color.FromRgb(14, 15, 19)), sr, 6);
            if (_checkerboard)
            {
                const int cell = 14;
                for (var y = (int)sr.Y; y < sr.Bottom; y += cell)
                for (var x = (int)sr.X; x < sr.Right; x += cell)
                {
                    var light = ((x / cell) + (y / cell)) % 2 == 0;
                    var b = new SolidColorBrush(light ? Color.FromRgb(38, 41, 48) : Color.FromRgb(26, 28, 34));
                    ctx.FillRectangle(b, new Rect(x, y, Math.Min(cell, sr.Right - x), Math.Min(cell, sr.Bottom - y)));
                }
            }

            var img = _externalLoopRef ?? _compositeImg ?? _baseImg;
            if (img is not null) ctx.DrawImage(img, new Rect(img.Size), sr);
            else
            {
                var ft = new FormattedText("SÂN KHẤU ĐỊNH HÌNH 9:16\n1080 × 1920\n\nKéo-thả ảnh hoặc video I2V vào đây",
                    CultureInfo.InvariantCulture, FlowDirection.LeftToRight, new Typeface(StudioTheme.UiFont), 12, new SolidColorBrush(Color.FromRgb(152, 160, 174)))
                { TextAlignment = TextAlignment.Center };
                ctx.DrawText(ft, new Point(sr.X + Math.Max(8, (sr.Width - ft.Width) / 2), sr.Y + sr.Height / 2 - 30));
            }

            if (ShowPackshotGuide && _compositeImg is null && _externalLoopRef is null)
            {
                double sx = sr.Width / 1080.0, sy = sr.Height / 1920.0;
                double pw = _packshotImg is not null ? _packshotImg.Size.Width * (_h / Math.Max(1.0, _packshotImg.Size.Height)) : _h * 0.72;
                var box = new Rect(sr.X + (_cx - pw / 2.0) * sx, sr.Y + (_by - _h) * sy, Math.Max(20, pw * sx), Math.Max(20, _h * sy));
                if (_packshotImg is not null) ctx.DrawImage(_packshotImg, new Rect(_packshotImg.Size), box);
                ctx.DrawRectangle(new Pen(StudioTheme.BrushShopeeOrange, 1.8, DashStyle.Dash), box);
            }
            ctx.DrawRectangle(new Pen(new SolidColorBrush(Color.FromRgb(50, 54, 66)), 1.2), sr, 6);
        }

        public void Dispose()
        {
            _baseImg?.Dispose(); _packshotImg?.Dispose(); _compositeImg?.Dispose();
        }
    }
}
