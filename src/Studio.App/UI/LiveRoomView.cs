using System.Net.Http;
using System.Text.Json.Nodes;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Threading;
using Studio.App.Brain;
using Studio.App.Cdp;
using Studio.App.Infrastructure;
using Studio.App.Ipc;
using Studio.App.Persistence;
using Studio.App.Preview;
using Studio.App.Text;
using Studio.Contracts;
using Studio.Contracts.Database;
using Studio.Contracts.Ipc;

namespace Studio.App.UI;

/// <summary>
/// Không gian 2 (macOS + Windows) — Phòng Điều hành Live chuẩn Braun / Teenage Engineering:
///   • Cột Trái : Giỏ Hàng Live + Kịch bản Biến thể 0..4 trên nền đảo trắng #FFFFFF.
///   • Cột Giữa : Hero 9:16 Matte Dark Monitor tích hợp Telemetry HUD + Bảng điều khiển Phát sóng &amp; Âm thanh thống nhất.
///   • Cột Phải : Dải Chrome CDP cô lập + Luồng Bình luận Real-time + Nhắc bài thầm &amp; Nút Cướp Mic cơ khí (Tunnel Hold).
/// </summary>
public sealed class LiveRoomView : UserControl, IAsyncDisposable
{
    private readonly StudioRepository _repo;
    private readonly AppPaths _paths;

    // Cột Trái
    private readonly StudioStatusPill _shopPill = new("Chưa gắn shop");
    private readonly SkuProductListControl _skuList = new();
    private readonly ComboBox _variantBox = new() { MinWidth = 104 };
    private readonly StudioTextBox _scriptQuickBox = new("Chọn SKU để xem/sửa nhanh lời thoại biến thể...")
    {
        AcceptsReturn = true,
        TextWrapping = TextWrapping.Wrap,
        MinHeight = 82,
        VerticalContentAlignment = VerticalAlignment.Top,
    };

    // Cột Giữa (Hero Monitor + Console Dock)
    private readonly PreviewStageControl _stageCanvas = new();
    private readonly StudioPillToggle _togBroll = new("B-Roll", StudioTheme.ShopeeOrange, initialChecked: true);
    private readonly StudioPillToggle _togSize = new("Bảng Size", StudioTheme.ShopeeOrange, initialChecked: false);
    private readonly StudioPillToggle _togPrice = new("Thẻ Giá", StudioTheme.ShopeeOrange, initialChecked: true);
    private readonly StudioPillToggle _togAiBadge = new("AI Label", StudioTheme.EmeraldGood, initialChecked: true, locked: true);
    private readonly AudioVuMeterControl _vuMeter = new();
    private readonly Slider _bgmSlider = new() { Minimum = -60, Maximum = -20, Value = -26 };
    private readonly TextBlock _bgmDbLabel = new() { FontFamily = StudioTheme.MonoFont, FontSize = 11, Foreground = StudioTheme.BrushTextSecondary, Text = "-26 dB", VerticalAlignment = VerticalAlignment.Center };
    private readonly TextBlock _bgmTrackLabel = new() { FontSize = 11, Foreground = StudioTheme.BrushTextDim, Text = "Nhạc nền: Chưa chọn", TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center };
    private readonly StudioButton _liveButton = new("BẮT ĐẦU LIVE 1-CLICK", StudioButtonVariant.PrimaryOrange, StudioIcon.Broadcast);
    private readonly ComboBox _profileBox = new() { MinWidth = 76 };
    private readonly TextBlock _uptimeLbl = new() { FontFamily = StudioTheme.MonoFont, FontWeight = FontWeight.Bold, FontSize = 15, Foreground = StudioTheme.BrushTextPrimary, Text = "00:00:00", VerticalAlignment = VerticalAlignment.Center };

    // Cột Phải
    private readonly StudioStatusPill _cdpStatusPill = new("Chrome: Chưa mở");
    private readonly StudioStatusPill _keyStatusPill = new("Key: Chưa có");
    private readonly StudioButton _openBrowserBtn = new("Mở Chrome", StudioButtonVariant.SecondarySlate, StudioIcon.Globe);
    private readonly CheckBox _capInlineCheck = new() { Content = "Bắt BL", IsChecked = true, FontSize = 11.5 };
    private readonly CheckBox _pinInlineCheck = new() { Content = "Tự ghim", IsChecked = true, FontSize = 11.5 };
    private readonly CheckBox _chatInlineCheck = new() { Content = "Chat SP", IsChecked = true, FontSize = 11.5 };
    private readonly CommentStreamControl _commentStream = new();
    private readonly StudioTextBox _whisperInput = new("Nhắc bài thầm cho MC AI (Enter gửi)...");
    private readonly StudioButton _micHoldBtn = new("GIỮ NÓI (CƯỚP MIC)", StudioButtonVariant.SecondarySlate, StudioIcon.Mic);
    private readonly CheckBox _micLockCheck = new() { Content = "Khoá Mic", FontSize = 11.5, VerticalAlignment = VerticalAlignment.Center };

    private readonly DispatcherTimer _uiTimer = new() { Interval = TimeSpan.FromMilliseconds(40) };
    private static readonly HttpClient SharedHttp = new();

    private ShopProfileRow? _shop;
    private ShopUiSettings _shopSettings = new();
    private IReadOnlyList<ProductSkuRow> _activeSkus = Array.Empty<ProductSkuRow>();
    private SharedMemoryPreviewReader? _previewReader;
    private EngineProcessHost? _engineHost;
    private EngineWebSocketHub? _hub;
    private ChromiumCdpSession? _chromeSession;
    private ShopeeCdpBridge? _cdpBridge;
    private LiveRoomCoordinator? _coordinator;
    private SalesBrainService? _brain;
    private StreamCredentials? _lastCreds;
    private StreamCredentials? _manualCreds;
    private long _sessionId;
    private bool _isLive;
    private string _lastHostSignature = "";
    private bool _isAutoRotating;
    private bool _aiSpeaking;
    private bool _micActive;
    private string? _bgmPath;
    private int _activePinIndex = 1;
    private string _codecHud = "AUTO";
    private string _resHud = "1080p";
    private string? _lastShiftId;
    private DateTimeOffset? _liveStartedAt;
    private DateTimeOffset _lastVariantRotatedAt;
    private DateTimeOffset _lastBgmSentAt;
    private int _uptimeSecondTick;

    public ShopProfileRow? CurrentShop => _shop;
    public bool IsLive => _isLive;
    public event Action<bool, double, string, string>? GlobalStatusChanged;
    public event Action? NavigateToAvatarRequested;

    public LiveRoomView(StudioRepository repo, AppPaths paths)
    {
        _repo = repo;
        _paths = paths;
        Background = StudioTheme.BrushBgShell;
        BuildLayout();
        _uiTimer.Tick += (_, _) => OnUiTick();
        _uiTimer.Start();
    }

    private Window? OwnerWin => TopLevel.GetTopLevel(this) as Window;

    private void BuildLayout()
    {
        var main = new Grid
        {
            ColumnDefinitions = new ColumnDefinitions("1.0*,1.1*,1.02*"),
            Margin = new Thickness(12, 10, 12, 12),
            ColumnSpacing = 12,
        };
        var left = BuildLeftColumn();
        var center = BuildCenterColumn();
        var right = BuildRightColumn();
        Grid.SetColumn(left, 0); Grid.SetColumn(center, 1); Grid.SetColumn(right, 2);
        main.Children.Add(left); main.Children.Add(center); main.Children.Add(right);
        Content = main;
    }

    private Control BuildLeftColumn()
    {
        var col = new Grid { RowDefinitions = new RowDefinitions("2.25*,*"), RowSpacing = 12 };

        var cartCard = new StudioCard("Giỏ Hàng Live", StudioTheme.ShopeeOrange, StudioIcon.Store);
        var refreshBtn = new StudioButton("Làm mới", StudioButtonVariant.GhostDark, StudioIcon.Refresh) { Padding = new Thickness(9, 4), MinHeight = 26 };
        refreshBtn.Click += async (_, _) => await RefreshSkusAsync();
        cartCard.AddHeaderControl(_shopPill);
        cartCard.AddHeaderControl(refreshBtn);

        _skuList.SelectedSkuChanged += async sku => await LoadSelectedScriptPreviewAsync(sku);
        _skuList.ReadNowRequested += async sku => await ReadSkuNowAsync(sku);
        _skuList.EditSizeRequested += async sku => await OpenSizeEditorAsync(sku);
        _skuList.EditBrollRequested += async sku => await OpenBrollEditorAsync(sku);

        var cartBody = new Grid { RowDefinitions = new RowDefinitions("Auto,*"), RowSpacing = 8 };
        var cartBar = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6 };
        var addSkuBtn = new StudioButton("Thêm SP", StudioButtonVariant.SecondarySlate, StudioIcon.Plus);
        var editSkuBtn = new StudioButton("Sửa SP", StudioButtonVariant.GhostDark, StudioIcon.Edit);
        var delSkuBtn = new StudioButton("Xoá SP", StudioButtonVariant.GhostDark, StudioIcon.Trash);
        addSkuBtn.Click += async (_, _) => await AddOrEditSkuAsync(null);
        editSkuBtn.Click += async (_, _) => await EditSelectedSkuAsync();
        delSkuBtn.Click += async (_, _) => await DeleteSelectedSkuAsync();
        cartBar.Children.Add(addSkuBtn); cartBar.Children.Add(editSkuBtn); cartBar.Children.Add(delSkuBtn);
        Grid.SetRow(_skuList, 1);
        cartBody.Children.Add(cartBar); cartBody.Children.Add(_skuList);
        cartCard.BodyContent = cartBody;

        var scriptCard = new StudioCard("Kịch bản Nền (0..4)", StudioTheme.TextSecondary, StudioIcon.Sliders);
        var scriptBody = new Grid { RowDefinitions = new RowDefinitions("Auto,*"), RowSpacing = 8 };
        var sBar = new WrapPanel { Orientation = Orientation.Horizontal };
        for (var i = 0; i <= 4; i++) _variantBox.Items.Add($"Biến thể {i}");
        _variantBox.SelectedIndex = 0;
        _variantBox.Margin = new Thickness(0, 0, 6, 4);
        _variantBox.SelectionChanged += async (_, _) => { if (_skuList.SelectedSku is { } s) await LoadSelectedScriptPreviewAsync(s); };
        var genBtn = new StudioButton("Sinh 5 KB", StudioButtonVariant.SecondarySlate) { Margin = new Thickness(0, 0, 6, 4) };
        var cleanBtn = new StudioButton("Lọc cấm", StudioButtonVariant.GhostDark) { Margin = new Thickness(0, 0, 6, 4) };
        var saveBtn = new StudioButton("Lưu & Đọc", StudioButtonVariant.SuccessTeal, StudioIcon.Play) { Margin = new Thickness(0, 0, 0, 4) };
        genBtn.Click += async (_, _) => await GenerateScriptsForSelectedSkuAsync();
        cleanBtn.Click += async (_, _) => await SanitizeQuickScriptAsync();
        saveBtn.Click += async (_, _) => await SaveAndPushVariantAsync();
        sBar.Children.Add(_variantBox); sBar.Children.Add(genBtn); sBar.Children.Add(cleanBtn); sBar.Children.Add(saveBtn);
        Grid.SetRow(_scriptQuickBox, 1);
        scriptBody.Children.Add(sBar); scriptBody.Children.Add(_scriptQuickBox);
        scriptCard.BodyContent = scriptBody;

        Grid.SetRow(cartCard, 0); Grid.SetRow(scriptCard, 1);
        col.Children.Add(cartCard); col.Children.Add(scriptCard);
        return col;
    }

    private Control BuildCenterColumn()
    {
        var col = new Grid { RowDefinitions = new RowDefinitions("*,Auto"), RowSpacing = 12 };

        // Hero Monitor 9:16
        var monitorShell = new Border
        {
            Background = StudioTheme.BrushBgMonitor,
            BorderBrush = new SolidColorBrush(Color.FromRgb(42, 46, 56)),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(12),
            Padding = new Thickness(4),
            Child = _stageCanvas,
        };

        // Bảng Điều hành & Âm thanh thống nhất kiểu Braun Hardware Console
        var consoleCard = new Border
        {
            Background = StudioTheme.BrushBgCard,
            BorderBrush = StudioTheme.BrushBorderSubtle,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(11),
            Padding = new Thickness(12, 11),
        };
        var consoleStack = new StackPanel { Spacing = 10 };

        // 1. Live Trigger + Profile + Clock
        var liveRow = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto,Auto"), ColumnSpacing = 8 };
        _liveButton.MinHeight = 38;
        _liveButton.Click += async (_, _) => await ToggleBroadcastAsync();
        _profileBox.Items.Add("auto"); _profileBox.Items.Add("cpu"); _profileBox.SelectedIndex = 0;
        Grid.SetColumn(_profileBox, 1); Grid.SetColumn(_uptimeLbl, 2);
        liveRow.Children.Add(_liveButton); liveRow.Children.Add(_profileBox); liveRow.Children.Add(_uptimeLbl);

        // 2. Hairline divider
        var div1 = new Border { Height = 1, Background = StudioTheme.BrushBorderSubtle };

        // 3. Layer 2–5 compact row
        var layerRow = new Grid { ColumnDefinitions = new ColumnDefinitions("*,*,*,*"), ColumnSpacing = 6 };
        _togBroll.IsCheckedChanged += async (_, _) => await PushCurrentSceneOverlayAsync();
        _togSize.IsCheckedChanged += async (_, _) => await PushCurrentSceneOverlayAsync();
        _togPrice.IsCheckedChanged += async (_, _) => await PushCurrentSceneOverlayAsync();
        Grid.SetColumn(_togBroll, 0); Grid.SetColumn(_togSize, 1); Grid.SetColumn(_togPrice, 2); Grid.SetColumn(_togAiBadge, 3);
        layerRow.Children.Add(_togBroll); layerRow.Children.Add(_togSize); layerRow.Children.Add(_togPrice); layerRow.Children.Add(_togAiBadge);

        // 4. VU Meter + BGM fader
        var audioHdr = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), ColumnSpacing = 8 };
        audioHdr.Children.Add(_bgmTrackLabel);
        var bgmPick = new StudioButton("Chọn Nhạc -26dB", StudioButtonVariant.GhostDark) { Padding = new Thickness(9, 4), MinHeight = 26, FontSize = 11 };
        bgmPick.Click += async (_, _) => await PickBgmAsync();
        Grid.SetColumn(bgmPick, 1);
        audioHdr.Children.Add(bgmPick);

        var bgmBar = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*,Auto"), ColumnSpacing = 8 };
        bgmBar.Children.Add(new TextBlock { Text = "Mức BGM:", Foreground = StudioTheme.BrushTextSecondary, FontSize = 11, VerticalAlignment = VerticalAlignment.Center });
        Grid.SetColumn(_bgmSlider, 1); Grid.SetColumn(_bgmDbLabel, 2);
        bgmBar.Children.Add(_bgmSlider); bgmBar.Children.Add(_bgmDbLabel);
        _bgmSlider.PropertyChanged += (_, e) =>
        {
            if (e.Property != Slider.ValueProperty) return;
            _bgmDbLabel.Text = $"{(int)Math.Round(_bgmSlider.Value)} dB";
            if (_isLive && (DateTimeOffset.UtcNow - _lastBgmSentAt).TotalMilliseconds >= 160)
            {
                _lastBgmSentAt = DateTimeOffset.UtcNow;
                _ = ApplyBgmGainAsync();
            }
        };
        _bgmSlider.PointerReleased += async (_, _) => await ApplyBgmGainAsync();

        consoleStack.Children.Add(liveRow);
        consoleStack.Children.Add(div1);
        consoleStack.Children.Add(layerRow);
        consoleStack.Children.Add(_vuMeter);
        consoleStack.Children.Add(bgmBar);
        consoleStack.Children.Add(audioHdr);
        consoleCard.Child = consoleStack;

        Grid.SetRow(monitorShell, 0); Grid.SetRow(consoleCard, 1);
        col.Children.Add(monitorShell); col.Children.Add(consoleCard);
        return col;
    }

    private Control BuildRightColumn()
    {
        var col = new Grid { RowDefinitions = new RowDefinitions("Auto,*,Auto"), RowSpacing = 12 };

        // 1. Chrome CDP + Cài đặt RTMP / Field Toggles gọn gàng
        var cdpCard = new StudioCard("Shopee Live & Kết nối", StudioTheme.TextSecondary, StudioIcon.ShieldCheck);
        var cfgBtn = new StudioButton("RTMP & Q&A", StudioButtonVariant.SecondarySlate, StudioIcon.Sliders) { Padding = new Thickness(9, 4), MinHeight = 26 };
        cfgBtn.Click += async (_, _) => await OpenLiveConfigDialogAsync();
        cdpCard.AddHeaderControl(cfgBtn);
        _openBrowserBtn.Padding = new Thickness(9, 4);
        _openBrowserBtn.MinHeight = 26;
        _openBrowserBtn.Click += async (_, _) => await LaunchShopChromeAsync();
        cdpCard.AddHeaderControl(_openBrowserBtn);

        var cdpBody = new StackPanel { Spacing = 8 };
        var pills = new WrapPanel { Orientation = Orientation.Horizontal };
        _cdpStatusPill.Margin = new Thickness(0, 0, 6, 2);
        _keyStatusPill.Margin = new Thickness(0, 0, 0, 2);
        pills.Children.Add(_cdpStatusPill); pills.Children.Add(_keyStatusPill);

        var navRow = new WrapPanel { Orientation = Orientation.Horizontal };
        var setupBtn = new StudioButton("Setup SP", StudioButtonVariant.GhostDark) { Padding = new Thickness(8, 4), MinHeight = 26, FontSize = 11, Margin = new Thickness(0, 0, 5, 2) };
        var liveTabBtn = new StudioButton("Phòng Live", StudioButtonVariant.GhostDark) { Padding = new Thickness(8, 4), MinHeight = 26, FontSize = 11, Margin = new Thickness(0, 0, 5, 2) };
        var reloadBtn = new StudioButton("Tải lại", StudioButtonVariant.GhostDark) { Padding = new Thickness(8, 4), MinHeight = 26, FontSize = 11, Margin = new Thickness(0, 0, 5, 2) };
        var resetCookieBtn = new StudioButton("Đổi TK", StudioButtonVariant.GhostDark) { Padding = new Thickness(8, 4), MinHeight = 26, FontSize = 11, Margin = new Thickness(0, 0, 0, 2) };
        setupBtn.Click += async (_, _) => await NavigateShopeePageAsync("https://live.shopee.vn/pc/setup");
        liveTabBtn.Click += async (_, _) => await NavigateShopeePageAsync("https://live.shopee.vn/pc/live");
        reloadBtn.Click += async (_, _) => await ReloadShopeeAsync();
        resetCookieBtn.Click += async (_, _) => await ResetShopeeCookiesAsync();
        navRow.Children.Add(setupBtn); navRow.Children.Add(liveTabBtn); navRow.Children.Add(reloadBtn); navRow.Children.Add(resetCookieBtn);

        var togBar = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 14 };
        _capInlineCheck.IsCheckedChanged += (_, _) => SyncInlineToggles();
        _pinInlineCheck.IsCheckedChanged += (_, _) => SyncInlineToggles();
        _chatInlineCheck.IsCheckedChanged += (_, _) => SyncInlineToggles();
        togBar.Children.Add(_capInlineCheck); togBar.Children.Add(_pinInlineCheck); togBar.Children.Add(_chatInlineCheck);

        cdpBody.Children.Add(pills); cdpBody.Children.Add(navRow); cdpBody.Children.Add(togBar);
        cdpCard.BodyContent = cdpBody;

        // 2. Bình luận + Test BL
        var feedCard = new StudioCard("Bình luận & Guardrails", StudioTheme.TextSecondary, StudioIcon.ShieldCheck);
        var simBtn = new StudioButton("Test BL", StudioButtonVariant.SecondarySlate) { Padding = new Thickness(9, 4), MinHeight = 26 };
        var clrBtn = new StudioButton("Xoá dòng", StudioButtonVariant.GhostDark) { Padding = new Thickness(9, 4), MinHeight = 26 };
        simBtn.Click += async (_, _) => await SimulateCommentAsync();
        clrBtn.Click += (_, _) => _commentStream.Clear();
        feedCard.AddHeaderControl(simBtn); feedCard.AddHeaderControl(clrBtn);
        feedCard.SetBodyPadding(new Thickness(8, 6, 8, 8));
        feedCard.BodyContent = _commentStream;

        // 3. Whisper + Mic (Tunnel RoutingStrategies để Button không nuốt PointerPressed!)
        var dirCard = new StudioCard("Đạo diễn & Cướp Mic", StudioTheme.TextSecondary, StudioIcon.Mic);
        var dirGrid = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), RowDefinitions = new RowDefinitions("Auto,Auto"), ColumnSpacing = 8, RowSpacing = 8 };
        _whisperInput.KeyDown += async (_, e) => { if (e.Key == Key.Enter) { e.Handled = true; await SendWhisperAsync(); } };
        var whisperBtn = new StudioButton("Gửi Nhắc", StudioButtonVariant.SuccessTeal, StudioIcon.Check);
        whisperBtn.Click += async (_, _) => await SendWhisperAsync();
        Grid.SetColumn(whisperBtn, 1);

        _micHoldBtn.AddHandler(InputElement.PointerPressedEvent, async (_, e) =>
        {
            if (e.GetCurrentPoint(_micHoldBtn).Properties.IsLeftButtonPressed && _micLockCheck.IsChecked != true)
                await SetMicAsync(true);
        }, RoutingStrategies.Tunnel);
        _micHoldBtn.AddHandler(InputElement.PointerReleasedEvent, async (_, _) =>
        {
            if (_micLockCheck.IsChecked != true)
                await SetMicAsync(false);
        }, RoutingStrategies.Tunnel);
        _micHoldBtn.PointerCaptureLost += async (_, _) =>
        {
            if (_micLockCheck.IsChecked != true && _micActive)
                await SetMicAsync(false);
        };
        _micLockCheck.IsCheckedChanged += async (_, _) => await SetMicAsync(_micLockCheck.IsChecked == true);
        Grid.SetRow(_micHoldBtn, 1); Grid.SetColumn(_micHoldBtn, 0);
        Grid.SetRow(_micLockCheck, 1); Grid.SetColumn(_micLockCheck, 1);
        dirGrid.Children.Add(_whisperInput); dirGrid.Children.Add(whisperBtn);
        dirGrid.Children.Add(_micHoldBtn); dirGrid.Children.Add(_micLockCheck);
        dirCard.BodyContent = dirGrid;

        Grid.SetRow(cdpCard, 0); Grid.SetRow(feedCard, 1); Grid.SetRow(dirCard, 2);
        col.Children.Add(cdpCard); col.Children.Add(feedCard); col.Children.Add(dirCard);
        return col;
    }

    public async Task AttachShopAsync(ShopProfileRow shop)
    {
        _shop = shop;
        _shopPill.SetState(shop.ShopName, StudioTheme.EmeraldGood);
        var sp = _paths.ForShop(shop.ShopeeUid);
        sp.EnsureCreated();
        _shopSettings = ShopUiSettingsStore.Load(sp);
        ApplyShopSettingsToUi();
        await RefreshSkusAsync();
    }

    private async Task EnsureShopOrWarnAsync(Func<Task> action)
    {
        if (_shop is null)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn Shop", "Hãy chọn hoặc tạo gian hàng ở tab Đa Gian hàng trước.");
            return;
        }
        await action();
    }

    private async Task LaunchShopChromeAsync()
    {
        if (_shop is null)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn Shop", "Hãy chọn hoặc tạo gian hàng ở tab Đa Gian hàng trước.");
            return;
        }
        _cdpStatusPill.SetState("Chrome: Đang mở...", StudioTheme.AmberWarn);
        try
        {
            if (_cdpBridge is not null) { await _cdpBridge.DisposeAsync(); _cdpBridge = null; }
            if (_chromeSession is not null) { await _chromeSession.DisposeAsync(); _chromeSession = null; }
            _chromeSession = await ChromiumCdpSession.LaunchAsync(_shop.WebviewDataDir, "https://live.shopee.vn/pc/setup", _shop.ProxyUri);
            _cdpBridge = new ShopeeCdpBridge(_chromeSession);
            _cdpBridge.CartSynced += cart => { StudioTheme.PostUi(() => { _ = RefreshSkusAsync(); }); };
            _cdpBridge.CommentReceived += c =>
            {
                if (_isLive) return;
                StudioTheme.PostUi(() => _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P2, c.ViewerName, c.Text, GuardrailVerdict.NotEvaluated, null, null)));
            };
            _cdpBridge.StreamCredentialsFound += creds =>
            {
                _lastCreds = creds;
                var host = Uri.TryCreate(creds.RtmpUrl, UriKind.Absolute, out var u) ? u.Host : "rtmp";
                StudioTheme.PostUi(() => _keyStatusPill.SetState($"Key OK ({host})", StudioTheme.EmeraldGood));
            };
            await _cdpBridge.StartAsync();
            _cdpStatusPill.SetState($"CDP: Cổng {_chromeSession.DebugPort}", StudioTheme.EmeraldGood);
        }
        catch (Exception ex)
        {
            _cdpStatusPill.SetState("CDP: Lỗi Chrome", StudioTheme.CrimsonDanger);
            _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.Ignore, "chrome", ex.Message, GuardrailVerdict.NotEvaluated, null, null));
        }
    }

    private async Task NavigateShopeePageAsync(string url)
    {
        if (_chromeSession is null)
        {
            await LaunchShopChromeAsync();
            if (_chromeSession is null) return;
        }
        try
        {
            await _chromeSession.NavigateAsync(url);
            _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P2, "cdp", $"Chuyển trang: {url}", GuardrailVerdict.NotEvaluated, null, null));
        }
        catch (Exception ex)
        {
            _cdpStatusPill.SetState("CDP: Mất kết nối Chrome", StudioTheme.CrimsonDanger);
            _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.Ignore, "cdp", ex.Message, GuardrailVerdict.NotEvaluated, null, null));
        }
    }

    private async Task ReloadShopeeAsync()
    {
        if (_chromeSession is null)
        {
            await LaunchShopChromeAsync();
            return;
        }
        await _chromeSession.ReloadAsync();
    }

    private async Task ResetShopeeCookiesAsync()
    {
        if (_chromeSession is null)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chrome chưa mở", "Hãy bấm 'Mở Chrome' trước, sau đó bấm 'Đổi TK' để xoá Cookie phiên Shopee hiện tại.");
            return;
        }
        await _chromeSession.ClearCookiesAsync();
        _lastCreds = null;
        _keyStatusPill.SetState("Đã xoá Cookie — Đăng nhập lại", StudioTheme.AmberWarn);
        await _chromeSession.NavigateAsync("https://live.shopee.vn/pc/setup");
    }

    private void ApplyShopSettingsToUi()
    {
        _capInlineCheck.IsChecked = _shopSettings.EnableCommentCapture;
        _pinInlineCheck.IsChecked = _shopSettings.EnableAutoPin;
        _chatInlineCheck.IsChecked = _shopSettings.EnableAutoChatReply;
        _resHud = string.Equals(_shopSettings.OutputResolution, "720p", StringComparison.OrdinalIgnoreCase) ? "720p" : "1080p";
        _stageCanvas.SetHudText($"IDLE • {_resHud} • {_codecHud}");
        if (!string.IsNullOrWhiteSpace(_shopSettings.ManualRtmpUrl) && _lastCreds is null && _manualCreds is null)
            _keyStatusPill.SetState("Đã có URL RTMP (chờ Key)", StudioTheme.AmberWarn);
    }

    private void SyncInlineToggles()
    {
        if (_shop is null) return;
        _shopSettings = _shopSettings with
        {
            EnableCommentCapture = _capInlineCheck.IsChecked == true,
            EnableAutoPin = _pinInlineCheck.IsChecked == true,
            EnableAutoChatReply = _chatInlineCheck.IsChecked == true,
        };
        ShopUiSettingsStore.Save(_paths.ForShop(_shop.ShopeeUid), _shopSettings);
        if (_coordinator is not null)
        {
            _coordinator.CaptureCommentsEnabled = _shopSettings.EnableCommentCapture;
            _coordinator.AutoPinEnabled = _shopSettings.EnableAutoPin;
        }
        if (_brain is not null)
        {
            _brain.AutoChatReplyEnabled = _shopSettings.EnableAutoChatReply;
            _brain.HostPersona = _shopSettings.HostPersona;
            _brain.KeywordQaRules = _shopSettings.QaRules;
        }
    }

    public async Task RefreshSkusAsync()
    {
        if (_shop is null) return;
        _activeSkus = await _repo.GetActiveSkusAsync(_shop.Id);
        _skuList.SetItems(_activeSkus, _activePinIndex);
        if (_skuList.SelectedSku is { } sel) await LoadSelectedScriptPreviewAsync(sel);
        else _scriptQuickBox.Text = "";
    }

    private async Task LoadSelectedScriptPreviewAsync(ProductSkuRow sku)
    {
        var scripts = await _repo.GetScriptsForSkuAsync(sku.Id);
        var chosen = scripts.FirstOrDefault(s => s.VariantNo == _variantBox.SelectedIndex) ?? scripts.FirstOrDefault();
        _scriptQuickBox.Text = chosen?.ScriptText ?? chosen?.TtsTextNormalized ?? "";
    }

    private async Task SaveAndPushVariantAsync()
    {
        if (_skuList.SelectedSku is not { } sku)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn sản phẩm", "Hãy thêm hoặc bấm chọn 1 sản phẩm trong Giỏ Hàng Live trước.");
            return;
        }
        var rawText = (_scriptQuickBox.Text ?? "").Trim();
        if (string.IsNullOrEmpty(rawText))
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Kịch bản trống", "Hãy nhập nội dung hoặc bấm 'Sinh 5 KB' trước khi lưu.");
            return;
        }
        var normalized = VietnameseSpeechNormalizer.NormalizeForTts(rawText);
        var variant = Math.Max(0, _variantBox.SelectedIndex);
        await _repo.UpsertProductScriptAsync(sku.Id, variant, rawText, normalized);
        if (_coordinator is not null)
        {
            await _coordinator.RotateBaseScriptVariantAsync(sku.Id, sku.PinIndex, variant);
            _activePinIndex = sku.PinIndex;
            _skuList.SetLivePin(sku.PinIndex);
        }
        _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P1, "script", $"Đã lưu Biến thể {variant} cho MÃ {sku.PinIndex:00}: {normalized}", GuardrailVerdict.Pass, null, null));
    }

    private Task EditSelectedSkuAsync() => EnsureShopOrWarnAsync(async () =>
    {
        if (_skuList.SelectedSku is not { } sel)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn sản phẩm", "Hãy bấm chọn 1 sản phẩm trong Giỏ Hàng Live hoặc bấm 'Thêm SP'.");
            return;
        }
        await AddOrEditSkuAsync(sel);
    });

    private async Task AddOrEditSkuAsync(ProductSkuRow? existing)
    {
        if (_shop is null || OwnerWin is null)
        {
            await EnsureShopOrWarnAsync(() => Task.CompletedTask);
            return;
        }
        var suggestedPin = _activeSkus.Count == 0 ? 1 : _activeSkus.Max(s => s.PinIndex) + 1;
        var dlg = new AddEditSkuDialog(suggestedPin, existing);
        if (!await dlg.ShowDialog<bool>(OwnerWin)) return;
        if (dlg.RequestSeedSamples) { await SeedSampleCatalogAsync(); return; }

        var skuId = await _repo.UpsertManualSkuAsync(_shop.Id, dlg.PinIndex, dlg.SkuProductName, dlg.PriceVnd, dlg.ResultVariants,
            DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(), existing?.Id, dlg.AliasesJson);
        await RefreshSkusAsync();
        if ((await _repo.GetScriptsForSkuAsync(skuId)).Count == 0)
        {
            var created = _activeSkus.FirstOrDefault(s => s.Id == skuId);
            if (created is not null) await PopulateVariantsAsync(created);
        }
    }

    private async Task SeedSampleCatalogAsync()
    {
        if (_shop is null) return;
        var now = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
        var pin1Id = await _repo.UpsertManualSkuAsync(_shop.Id, 1, "Quần Tây Nam Co Giãn Slimfit", 349000, new VariantsStock
        {
            SyncedAtMs = now, Variants = new() { new() { ModelId = 101, Color = "Đen", Size = "M", Stock = 15 }, new() { ModelId = 102, Color = "Xám", Size = "L", Stock = 9 } },
        }, now, aliasesJson: """["quan tay","quan au"]""");
        var pin3Id = await _repo.UpsertManualSkuAsync(_shop.Id, 3, "Áo Polo Basic Cotton Pique", 599000, new VariantsStock
        {
            SyncedAtMs = now, Variants = new() { new() { ModelId = 301, Color = "Đen", Size = "XL", Stock = 0 }, new() { ModelId = 302, Color = "Ghi tàn", Size = "XL", Stock = 5 }, new() { ModelId = 303, Color = "Ghi tàn", Size = "L", Stock = 12 } },
        }, now, aliasesJson: """["ao polo","polo basic","ma 3"]""");
        var rules = new SizeRules
        {
            SizeOrder = new() { "M", "L", "XL", "2XL" }, TieBreak = SizeTieBreak.LargerSize,
            Rules = new()
            {
                new() { Size = "M", HeightCm = new() { Min = 158, Max = 166 }, WeightKg = new() { Min = 48, Max = 59 } },
                new() { Size = "L", HeightCm = new() { Min = 165, Max = 174 }, WeightKg = new() { Min = 60, Max = 67 } },
                new() { Size = "XL", HeightCm = new() { Min = 170, Max = 178 }, WeightKg = new() { Min = 68, Max = 76 } },
                new() { Size = "2XL", HeightCm = new() { Min = 175, Max = 186 }, WeightKg = new() { Min = 77, Max = 90 } },
            },
            Chart = new()
            {
                Title = "Bảng Size — Áo Polo Basic", Headers = new() { "Size", "Chiều cao", "Cân nặng" },
                Rows = new() { new() { "M", "158-166cm", "48-59kg" }, new() { "L", "165-174cm", "60-67kg" }, new() { "XL", "170-178cm", "68-76kg" }, new() { "2XL", "175-186cm", "77-90kg" } },
            },
        };
        await _repo.SetSkuConfigAsync(pin3Id, null, rules.ToJson(), null);
        await RefreshSkusAsync();
        foreach (var s in _activeSkus.Where(s => s.Id == pin1Id || s.Id == pin3Id)) await PopulateVariantsAsync(s);
        if (_skuList.SelectedSku is { } sel) await LoadSelectedScriptPreviewAsync(sel);
    }

    private async Task DeleteSelectedSkuAsync()
    {
        if (OwnerWin is null) return;
        if (_skuList.SelectedSku is not { } sku)
        {
            await StudioDialogHelper.ConfirmAsync(OwnerWin, "Chưa chọn sản phẩm", "Hãy bấm chọn sản phẩm muốn xoá trong Giỏ Hàng Live.");
            return;
        }
        if (!await StudioDialogHelper.ConfirmAsync(OwnerWin, "Xoá sản phẩm", $"Xoá MÃ {sku.PinIndex:00}: {sku.ProductName}?", yesNo: true)) return;
        await _repo.DeleteSkuAsync(sku.Id);
        await RefreshSkusAsync();
    }

    private async Task GenerateScriptsForSelectedSkuAsync()
    {
        if (_skuList.SelectedSku is not { } sku)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn sản phẩm", "Hãy bấm chọn 1 sản phẩm trong Giỏ Hàng Live để sinh 5 biến thể kịch bản.");
            return;
        }
        await PopulateVariantsAsync(sku);
        await LoadSelectedScriptPreviewAsync(sku);
        _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P1, "script", $"Đã sinh 5 biến thể sạch từ cấm cho MÃ {sku.PinIndex:00}.", GuardrailVerdict.Pass, null, null));
    }

    private async Task PopulateVariantsAsync(ProductSkuRow sku)
    {
        var kw = await _repo.GetGuardrailKeywordsAsync();
        var variants = VietnameseSpeechNormalizer.BuildDeterministicVariants(sku, _shopSettings.HostPersona);
        for (var i = 0; i < variants.Count; i++)
        {
            var clean = VietnameseSpeechNormalizer.SanitizeBannedWords(variants[i], kw);
            await _repo.UpsertProductScriptAsync(sku.Id, i, clean, VietnameseSpeechNormalizer.NormalizeForTts(clean));
        }
    }

    private async Task SanitizeQuickScriptAsync()
    {
        var orig = _scriptQuickBox.Text ?? "";
        var kw = await _repo.GetGuardrailKeywordsAsync();
        var cleaned = VietnameseSpeechNormalizer.SanitizeBannedWords(orig, kw);
        _scriptQuickBox.Text = cleaned;
        var msg = string.Equals(orig, cleaned, StringComparison.Ordinal)
            ? "Kịch bản hiện tại không chứa từ cấm Shopee."
            : "Đã lọc bỏ từ cấm/lách luật khỏi lời thoại.";
        _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P2, "guardrails", msg, GuardrailVerdict.Pass, null, null));
    }

    private async Task ReadSkuNowAsync(ProductSkuRow sku)
    {
        _activePinIndex = sku.PinIndex;
        _skuList.SetLivePin(sku.PinIndex);
        if (_coordinator is null)
        {
            _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P0, "studio", $"Đã chọn MÃ {sku.PinIndex:00}: {sku.ProductName} (sẽ phát ngay khi bấm BẮT ĐẦU LIVE).", GuardrailVerdict.NotEvaluated, null, null));
            return;
        }
        await _coordinator.RotateBaseScriptVariantAsync(sku.Id, sku.PinIndex, Math.Max(0, _variantBox.SelectedIndex));
        await PushCurrentSceneOverlayAsync(sku);
    }

    private async Task OpenSizeEditorAsync(ProductSkuRow sku)
    {
        if (OwnerWin is null) return;
        var dlg = new SizeChartEditorDialog(sku);
        if (!await dlg.ShowDialog<bool>(OwnerWin) || dlg.ResultJson is null) return;
        await _repo.SetSkuConfigAsync(sku.Id, null, dlg.ResultJson, null);
        await RefreshSkusAsync();
    }

    private async Task OpenBrollEditorAsync(ProductSkuRow sku)
    {
        if (OwnerWin is null) return;
        var dir = _shop is null ? null : _paths.ForShop(_shop.ShopeeUid).AssetsDir;
        var dlg = new BrollEditorDialog(sku, dir);
        if (!await dlg.ShowDialog<bool>(OwnerWin) || dlg.ResultJson is null) return;
        await _repo.SetSkuConfigAsync(sku.Id, null, null, dlg.ResultJson);
        await RefreshSkusAsync();
    }

    private async Task PushCurrentSceneOverlayAsync(ProductSkuRow? explicitSku = null)
    {
        if (_coordinator is null) return;
        var sku = explicitSku ?? _skuList.SelectedSku ?? _activeSkus.FirstOrDefault(s => s.PinIndex == _activePinIndex);
        var broll = _togBroll.IsChecked == true ? sku?.BrollMap.Entries.FirstOrDefault()?.MediaPath : null;
        var sizeChart = _togSize.IsChecked == true && sku?.SizeRules?.Chart is { } ch
            ? new SizeChartTable { Title = ch.Title, Headers = ch.Headers, Rows = ch.Rows } : null;
        var badge = _togPrice.IsChecked == true && sku is not null ? VietnameseText.FormatVnd(sku.LivePrice) : null;
        await _coordinator.UpdateSceneAsync(new SceneOverlay
        {
            ActivePinIndex = sku?.PinIndex ?? _activePinIndex, BrollMediaPath = broll,
            ShowSizeChart = _togSize.IsChecked == true && sizeChart is not null, SizeChart = sizeChart, PriceBadgeText = badge,
        });
    }

    private async Task OpenLiveConfigDialogAsync()
    {
        if (_shop is null || OwnerWin is null)
        {
            await EnsureShopOrWarnAsync(() => Task.CompletedTask);
            return;
        }
        var creds = _lastCreds ?? _manualCreds;
        var dlg = new LiveConfigAndInteractionDialog(_shopSettings, creds?.RtmpUrl, creds?.StreamKey);
        if (!await dlg.ShowDialog<bool>(OwnerWin)) return;
        _shopSettings = dlg.UpdatedSettings;
        ShopUiSettingsStore.Save(_paths.ForShop(_shop.ShopeeUid), _shopSettings);
        if (!string.IsNullOrWhiteSpace(dlg.ManualRtmpUrl) && !string.IsNullOrWhiteSpace(dlg.ManualStreamKey))
        {
            _manualCreds = new StreamCredentials(dlg.ManualRtmpUrl, dlg.ManualStreamKey);
            var host = Uri.TryCreate(_manualCreds.RtmpUrl, UriKind.Absolute, out var u) ? u.Host : "rtmp";
            _keyStatusPill.SetState($"Key nhập tay ({host})", StudioTheme.EmeraldGood);
        }
        else _manualCreds = null;
        ApplyShopSettingsToUi();
        SyncInlineToggles();
    }

    private async Task SimulateCommentAsync()
    {
        if (_shop is null || !_isLive || _coordinator is null || OwnerWin is null)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa lên Live", "Hãy bấm 'BẮT ĐẦU LIVE 1-CLICK' (thật hoặc Dry-Run) trước khi test bình luận.");
            return;
        }
        var dlg = new SimulateCommentDialog();
        if (!await dlg.ShowDialog<bool>(OwnerWin) || string.IsNullOrWhiteSpace(dlg.CommentText)) return;
        _coordinator.SubmitComment(dlg.ViewerName, dlg.CommentText);
    }

    private async Task ToggleBroadcastAsync()
    {
        if (_shop is null)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn Shop", "Hãy chọn gian hàng ở tab Đa Gian hàng trước.");
            return;
        }
        if (_isLive && _coordinator is not null)
        {
            await _coordinator.StopBroadcastAsync();
            if (_sessionId > 0) { await _repo.EndSessionAsync(_sessionId, SessionStatus.Ended, "user_requested", DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()); _sessionId = 0; }
            _isLive = false; _liveStartedAt = null; _brain = null;
            await _coordinator.DisposeAsync(); _coordinator = null;
            _liveButton.Text = "BẮT ĐẦU LIVE 1-CLICK"; _liveButton.Variant = StudioButtonVariant.PrimaryOrange;
            _uptimeLbl.Text = "00:00:00";
            _stageCanvas.SetHudText($"IDLE • {_resHud} • {_codecHud}");
            GlobalStatusChanged?.Invoke(false, 0, "IDLE", _shop.ShopName);
            return;
        }

        var avatar = await _repo.GetAvatarForShopAsync(_shop.Id);
        if (avatar is null)
        {
            if (OwnerWin is { } w)
            {
                var go = await StudioDialogHelper.ConfirmAsync(w, "Thiếu Avatar .avpkg",
                    $"Gian hàng '{_shop.ShopName}' chưa gắn gói Avatar.\nBạn có muốn chuyển sang tab '1. Avatar Studio' để xuất và khoá gói .avpkg ngay không?", yesNo: true);
                if (go) NavigateToAvatarRequested?.Invoke();
            }
            return;
        }

        var dryRunMode = false;
        var effectiveCreds = _lastCreds ?? _manualCreds;
        if (effectiveCreds is null && OwnerWin is { } win)
        {
            var yes = await StudioDialogHelper.ConfirmAsync(win, "Chưa có Stream Key Shopee",
                "Chưa bắt được RTMP URL/Key từ Chrome CDP hoặc trong 'RTMP & Q&A'.\nChạy CHẾ ĐỘ TEST CỤC BỘ (Dry-Run Preview 25 FPS + FLV cục bộ)?", yesNo: true);
            if (!yes) return;
            dryRunMode = true;
            effectiveCreds = new StreamCredentials("rtmp://dry.run/live", "dry_run_preview_key");
            _keyStatusPill.SetState("Dry-Run Cục bộ", StudioTheme.AmberWarn);
        }
        if (effectiveCreds is null) return;

        _liveButton.IsEnabled = false;
        _liveButton.Text = "ĐANG KHỞI ĐỘNG ENGINE...";
        try
        {
            var shopPaths = _paths.ForShop(_shop.ShopeeUid); shopPaths.EnsureCreated();
            _shopSettings = ShopUiSettingsStore.Load(shopPaths);

            var root = AppPaths.FindRepoRoot();
            var py = AppPaths.ResolveVenvPython(root);
            var engineDir = Path.Combine(root, "src", "Broadcast.Engine");
            var prof = _profileBox.SelectedItem?.ToString() ?? "auto";
            var is720 = string.Equals(_shopSettings.OutputResolution, "720p", StringComparison.OrdinalIgnoreCase);
            var bgPath = !string.IsNullOrWhiteSpace(_shopSettings.LiveBackgroundPath) && File.Exists(_shopSettings.LiveBackgroundPath) ? _shopSettings.LiveBackgroundPath : null;
            var hostSig = $"{dryRunMode}|{prof}|{_shopSettings.OutputResolution}|{bgPath}|{shopPaths.DataRoot}";

            if (_engineHost is not null && !string.Equals(_lastHostSignature, hostSig, StringComparison.Ordinal))
            {
                _previewReader?.Dispose(); _previewReader = null;
                if (_hub is not null) { await _hub.DisposeAsync(); _hub = null; }
                await _engineHost.DisposeAsync(); _engineHost = null;
            }
            if (_coordinator is not null) { await _coordinator.DisposeAsync(); _coordinator = null; }

            var drySink = dryRunMode ? Path.Combine(shopPaths.DataRoot, "dry_run_preview.flv") : null;
            _engineHost ??= await EngineProcessHost.StartAsync(new EngineLaunchOptions(py, engineDir, prof, drySink, shopPaths.DataRoot, is720 ? "--cpu-scale 0.6667" : null, null, bgPath));
            _lastHostSignature = hostSig;

            _hub ??= new EngineWebSocketHub(_engineHost.Uri, _engineHost.AuthToken, new EngineHandshakeInfo((int)_shop.Id, _shop.ShopeeUid, shopPaths.DataRoot));
            if (!_hub.IsConnected)
            {
                var ok = await _hub.ConnectAsync();
                _codecHud = OperatingSystem.IsMacOS() && _engineHost.Profile == "gpu" ? "VideoToolbox" : ok.NvencAvailable ? "NVENC" : "CPU x264";
                _stageCanvas.SetHudText($"LIVE • {_resHud} • {_codecHud}");
                _hub.StatsReceived += s => StudioTheme.PostUi(() => ApplyEngineStats(s, _codecHud));
                _hub.SpeechProgress += e => StudioTheme.PostUi(() =>
                {
                    if (e.Phase == SpeechPhase.Started)
                    {
                        _aiSpeaking = e.Source != SpeechSource.MicTakeover;
                        if (e.PinIndex is { } p) { _activePinIndex = p; _skuList.SetLivePin(p); }
                    }
                    else _aiSpeaking = false;
                });
                _previewReader = new SharedMemoryPreviewReader(ok.PreviewShmName, shopPaths.DataRoot);
            }

            _sessionId = await _repo.StartSessionAsync(_shop.Id, dryRunMode ? "dry-run.local" : new Uri(effectiveCreds.RtmpUrl).Host, DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
            ILlmClient? envLlm = GeminiLlmClient.FromEnvironment(SharedHttp);
            ILlmClient llm = envLlm ?? (dryRunMode || _shopSettings.QaRules.Any(q => q.Enabled)
                ? new DryRunLocalLlmClient()
                : throw new InvalidOperationException("Thiếu GEMINI_API_KEY (nhập trong 'RTMP & Q&A' hoặc dùng Dry-Run)."));
            if (envLlm is null)
                _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P2, "studio", "Dùng Q&A từ khoá + tra cứu Size/Tồn kho cục bộ (chưa gắn GEMINI_API_KEY).", GuardrailVerdict.NotEvaluated, null, null));

            var guard = new SafetyGuardrailValidator(await _repo.GetGuardrailKeywordsAsync());
            if (_cdpBridge is null)
            {
                if (!dryRunMode) throw new InvalidOperationException("Cần nhấn 'Mở Chrome' hoặc chạy Dry-Run.");
                _cdpBridge = new ShopeeCdpBridge(new DryRunCdpSession());
                await _cdpBridge.StartAsync();
            }

            var brain = new SalesBrainService(_repo, llm, guard, _hub, _cdpBridge, _shop.Id, _sessionId)
            {
                HostPersona = _shopSettings.HostPersona, KeywordQaRules = _shopSettings.QaRules, AutoChatReplyEnabled = _shopSettings.EnableAutoChatReply,
            };
            _brain = brain;
            brain.ChatSendFailed += ex => StudioTheme.PostUi(() => _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.Ignore, "shopee-dom", ex.Message, GuardrailVerdict.NotEvaluated, null, null)));
            brain.Outcome += o => StudioTheme.PostUi(() => _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, o.Decision.Reply.Priority, o.Decision.Reply.ShopeeChatReply.Split(' ').FirstOrDefault() ?? "viewer", o.Decision.Reply.SpokenTtsNormalized, GuardrailMapping.ToVerdict(o.Decision.PrimaryKind), o.Decision.Reply.ShopeeChatReply, o.LatencyMs)));

            var batcher = new CommentTriageBatcher(guard, b => brain.HandleBatchAsync(b));
            _coordinator = new LiveRoomCoordinator(_repo, _hub, _cdpBridge, brain, batcher, _shop.Id)
            {
                CaptureCommentsEnabled = _shopSettings.EnableCommentCapture, AutoPinEnabled = _shopSettings.EnableAutoPin,
            };
            _coordinator.CommentClassified += (c, r) =>
            {
                if (r.Priority is PriorityTier.P2 or PriorityTier.Ignore)
                {
                    var v = r.Priority == PriorityTier.Ignore ? (r.IgnoreReason == IgnoreReason.PromptInjection ? GuardrailVerdict.BlockedInjection : GuardrailVerdict.BlockedBannedKeyword) : GuardrailVerdict.NotEvaluated;
                    StudioTheme.PostUi(() => _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, r.Priority, c.ViewerName, c.Text, v, null, null)));
                }
            };
            _coordinator.Error += ex => StudioTheme.PostUi(() => _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.Ignore, "bridge", ex.Message, GuardrailVerdict.NotEvaluated, null, null)));
            _coordinator.Wire();
            await _coordinator.LoadAvatarAsync(avatar, _shop.ShopeeUid);
            var fillersLoaded = await _coordinator.PrecacheFillersAsync();
            await _coordinator.StartBroadcastAsync(effectiveCreds, _bgmPath);
            await PushInitialBaseScriptAndOverlayAsync();

            _isLive = true; _liveStartedAt = DateTimeOffset.UtcNow; _lastVariantRotatedAt = DateTimeOffset.UtcNow;
            _lastShiftId = ResolveCurrentShiftId();
            _liveButton.Text = "DỪNG PHÁT SÓNG"; _liveButton.Variant = StudioButtonVariant.DangerRed;
            GlobalStatusChanged?.Invoke(true, 25.0, _codecHud, _shop.ShopName);
            _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P1, "studio", $"Đã lên sóng ({(dryRunMode ? "Dry-Run" : "RTMP")}) • Nạp {fillersLoaded} câu đệm Filler.", GuardrailVerdict.Pass, null, null));
        }
        catch (Exception ex)
        {
            _liveButton.Text = "BẮT ĐẦU LIVE 1-CLICK"; _liveButton.Variant = StudioButtonVariant.PrimaryOrange;
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Không thể lên Live", ex.Message);
        }
        finally { _liveButton.IsEnabled = true; }
    }

    private void ApplyEngineStats(EngineStatsEvent s, string codecLabel)
    {
        var vram = s.VramUsedMb is { } v ? $" • {v}MB" : "";
        _stageCanvas.SetHudText($"{s.FpsActual:F1} FPS • {s.FrameDriftMsP99:F1}ms • {s.NvencBitrateKbps:F0}k • D:{s.FramesDropped} • {codecLabel}{vram}");
        GlobalStatusChanged?.Invoke(_isLive, s.FpsActual, codecLabel, _shop?.ShopName ?? "");
    }

    private async Task PickBgmAsync()
    {
        var path = await StudioTheme.PickOpenFileAsync(this, "Chọn Nhạc nền không lời", "*.mp3", "*.wav", "*.m4a");
        if (path is null) return;
        _bgmPath = path;
        _bgmTrackLabel.Text = $"Nhạc nền: {Path.GetFileName(path)} ({(int)Math.Round(_bgmSlider.Value)} dB)";
        await ApplyBgmGainAsync();
    }

    private async Task ApplyBgmGainAsync()
    {
        var db = (int)Math.Round(_bgmSlider.Value);
        if (_bgmPath is not null) _bgmTrackLabel.Text = $"Nhạc nền: {Path.GetFileName(_bgmPath)} ({db} dB)";
        if (_coordinator is not null) await _coordinator.SetBgmAsync(_bgmPath, db);
    }

    private async Task SendWhisperAsync()
    {
        if (_coordinator is null)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa lên Live", "Hãy bấm 'BẮT ĐẦU LIVE 1-CLICK' trước khi gửi nhắc bài thầm cho MC AI.");
            return;
        }
        var text = (_whisperInput.Text ?? "").Trim();
        if (string.IsNullOrEmpty(text))
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Nội dung trống", "Hãy nhập câu nhắc bài vào ô 'Nhắc bài thầm' trước khi bấm Gửi.");
            return;
        }
        _whisperInput.Text = "";
        _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P0, "DIRECTOR", $"[Nhắc thầm] {text}", GuardrailVerdict.Pass, text, 0));
        await _coordinator.DirectorWhisperAsync(text);
    }

    private async Task SetMicAsync(bool enable)
    {
        if (_micActive == enable) return;
        if (_coordinator is null)
        {
            if (enable) { _micLockCheck.IsChecked = false; if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa phát sóng", "Cần bấm 'BẮT ĐẦU LIVE 1-CLICK' trước khi dùng Cướp Mic."); }
            return;
        }
        try
        {
            await _coordinator.SetMicTakeoverAsync(enable);
            _micActive = enable;
            _micHoldBtn.Variant = enable ? StudioButtonVariant.PrimaryOrange : StudioButtonVariant.SecondarySlate;
            _micHoldBtn.Text = enable ? "ĐANG GIỮ MIC NGƯỜI THẬT" : "GIỮ NÓI (CƯỚP MIC)";
        }
        catch (EngineRejectedException ex)
        {
            _micActive = false; _micLockCheck.IsChecked = false;
            _micHoldBtn.Variant = StudioButtonVariant.SecondarySlate; _micHoldBtn.Text = "GIỮ NÓI (CƯỚP MIC)";
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Cướp Mic Người thật", ex.Message);
        }
    }

    private void OnUiTick()
    {
        if (_previewReader is not null) _stageCanvas.PollReader(_previewReader);
        _vuMeter.UpdateActivity(_aiSpeaking, !string.IsNullOrWhiteSpace(_bgmPath), (int)Math.Round(_bgmSlider.Value), _micActive);
        _vuMeter.Step();

        if (_isLive && _liveStartedAt is { } st && (++_uptimeSecondTick % 12 == 0))
        {
            var span = DateTimeOffset.UtcNow - st;
            _uptimeLbl.Text = $"{(int)span.TotalHours:00}:{span.Minutes:00}:{span.Seconds:00}";
            if (_coordinator is not null && !_isAutoRotating && _shopSettings.AutoRotateVariantMinutes > 0 &&
                (DateTimeOffset.UtcNow - _lastVariantRotatedAt).TotalMinutes >= _shopSettings.AutoRotateVariantMinutes)
                _ = AutoRotateScriptAsync();

            if (_shopSettings.AutoScheduleEnabled && (_uptimeSecondTick % 600 == 0))
            {
                var shift = ResolveCurrentShiftId();
                if (shift is not null && shift != _lastShiftId) { _lastShiftId = shift; _ = AutoRotateScriptAsync(); }
            }
        }
    }

    private string? ResolveCurrentShiftId()
    {
        var nowHm = DateTime.Now.ToString("HH:mm");
        return _shopSettings.Shifts.FirstOrDefault(s => s.Enabled && string.CompareOrdinal(nowHm, s.StartHm) >= 0 && string.CompareOrdinal(nowHm, s.EndHm) <= 0)?.Id;
    }

    private async Task PushInitialBaseScriptAndOverlayAsync()
    {
        if (_coordinator is null || _activeSkus.Count == 0) return;
        var sku = _skuList.SelectedSku ?? _activeSkus[0];
        var v = await _coordinator.RotateBaseScriptVariantAsync(sku.Id, sku.PinIndex, Math.Max(0, _variantBox.SelectedIndex));
        if (v is not null) { _activePinIndex = sku.PinIndex; _skuList.SetLivePin(sku.PinIndex); }
        await PushCurrentSceneOverlayAsync(sku);
    }

    private async Task AutoRotateScriptAsync()
    {
        if (_coordinator is null || _activeSkus.Count == 0) return;
        _isAutoRotating = true; _lastVariantRotatedAt = DateTimeOffset.UtcNow;
        try
        {
            var sku = _skuList.SelectedSku ?? _activeSkus.FirstOrDefault(s => s.PinIndex == _activePinIndex) ?? _activeSkus[0];
            var nextVar = (Math.Max(0, _variantBox.SelectedIndex) + 1) % 5;
            _variantBox.SelectedIndex = nextVar;
            var actual = await _coordinator.RotateBaseScriptVariantAsync(sku.Id, sku.PinIndex, nextVar);
            if (actual is not null)
                _commentStream.AddItem(new CommentFeedItem(DateTimeOffset.Now, PriorityTier.P1, "scheduler", $"Tự động xoay MÃ {sku.PinIndex:00} sang Biến thể {actual}.", GuardrailVerdict.Pass, null, null));
        }
        catch (Exception ex) when (ex is EngineRejectedException or IOException or InvalidOperationException) { }
        finally { _isAutoRotating = false; }
    }

    public async ValueTask DisposeAsync()
    {
        _uiTimer.Stop();
        if (_isLive && _sessionId > 0)
        {
            try
            {
                if (_coordinator is not null) await _coordinator.StopBroadcastAsync("app_closing").ConfigureAwait(false);
                await _repo.EndSessionAsync(_sessionId, SessionStatus.Ended, "app_closing", DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()).ConfigureAwait(false);
            }
            catch { /* tắt ứng dụng */ }
            _isLive = false; _sessionId = 0;
        }
        _previewReader?.Dispose();
        if (_coordinator is not null) await _coordinator.DisposeAsync().ConfigureAwait(false);
        if (_cdpBridge is not null) await _cdpBridge.DisposeAsync().ConfigureAwait(false);
        if (_hub is not null) await _hub.DisposeAsync().ConfigureAwait(false);
        if (_engineHost is not null) await _engineHost.DisposeAsync().ConfigureAwait(false);
    }

    private sealed class DryRunCdpSession : ICdpSession
    {
#pragma warning disable CS0067
        public event Action<string, string>? EventReceived;
#pragma warning restore CS0067
        public Task<string> SendAsync(string method, string paramsJson = "{}", CancellationToken ct = default) =>
            Task.FromResult(method == "Runtime.evaluate" ? """{"result":{"value":"OK"}}""" : "{}");
        public ValueTask DisposeAsync() => ValueTask.CompletedTask;
    }

    private sealed class DryRunLocalLlmClient : ILlmClient
    {
        public Task<string> GenerateJsonAsync(LlmRequest request, CancellationToken ct)
        {
            var ctxStart = request.UserContent.IndexOf("<VERIFIED_SKU_CONTEXT>", StringComparison.Ordinal);
            var ctxEnd = request.UserContent.IndexOf("</VERIFIED_SKU_CONTEXT>", StringComparison.Ordinal);
            string priority = "P0"; int? pin = null; string product = "sản phẩm trong giỏ";
            string? matchedSize = null, reqColor = null, altColor = null; bool? reqInStock = null;
            if (ctxStart >= 0 && ctxEnd > ctxStart)
            {
                var raw = request.UserContent[(ctxStart + "<VERIFIED_SKU_CONTEXT>".Length)..ctxEnd].Trim();
                var root = JsonNode.Parse(raw);
                priority = root?["batch"]?["priority"]?.GetValue<string>() ?? "P0";
                pin = root?["product"]?["pin_index"]?.GetValue<int?>();
                product = root?["product"]?["name"]?.GetValue<string>() ?? product;
                matchedSize = root?["size_lookup"]?["matched_size"]?.GetValue<string>();
                reqColor = root?["size_lookup"]?["requested_color"]?.GetValue<string>();
                reqInStock = root?["size_lookup"]?["requested_color_in_stock"]?.GetValue<bool?>();
                altColor = root?["size_lookup"]?["suggested_alternative_colors"]?.AsArray().FirstOrDefault()?.GetValue<string>();
            }
            string spoken = matchedSize is not null
                ? (reqInStock == false && reqColor is not null && altColor is not null
                    ? $"Dạ mẫu {product} mình lấy sai {VietnameseSpeechNormalizer.SizeCodeToWords(matchedSize)} nhé! Màu {reqColor} hiện đã hết hàng, em gợi ý sang màu {altColor} đang còn sẵn, anh chị bấm giỏ hàng chốt đơn giúp em ạ."
                    : reqInStock == false && reqColor is not null
                        ? $"Dạ mẫu {product} mình lấy sai {VietnameseSpeechNormalizer.SizeCodeToWords(matchedSize)} nhé! Màu {reqColor} hiện tạm hết hàng rồi, anh chị chọn màu khác trong giỏ giúp em nha."
                        : $"Dạ mẫu {product} mình lấy sai {VietnameseSpeechNormalizer.SizeCodeToWords(matchedSize)} là vừa đẹp luôn nhé, anh chị bấm vào giỏ hàng áp voucher giúp em ạ.")
                : $"Dạ anh chị bấm vào giỏ hàng xem chi tiết {product} và áp voucher Shopee ngay giúp em nha.";
            var chat = matchedSize is not null ? $"Mời anh/chị xem mã {pin ?? 1} size {matchedSize} trong giỏ ạ!" : $"Mời anh/chị xem mã {pin ?? 1} trong giỏ hàng ạ!";
            var payload = new JsonObject
            {
                ["priority"] = priority is "P1" ? "P1" : "P0",
                ["filler_wav_id"] = matchedSize is not null ? "filler_check_size_01" : "filler_check_price_01",
                ["shopee_chat_reply"] = chat.Length > 140 ? chat[..140] : chat,
                ["pin_product_index"] = pin, ["broll_asset_key"] = null, ["show_size_chart"] = matchedSize is not null, ["spoken_tts_normalized"] = spoken,
            };
            return Task.FromResult(payload.ToJsonString());
        }
    }
}
