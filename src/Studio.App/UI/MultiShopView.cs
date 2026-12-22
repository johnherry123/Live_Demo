using Avalonia;
using Avalonia.Controls;
using Avalonia.Data;
using Avalonia.Layout;
using Avalonia.Media;
using Studio.App.Infrastructure;
using Studio.App.Network;
using Studio.App.Persistence;
using Studio.Contracts;
using Studio.Contracts.Database;

namespace Studio.App.UI;

public sealed record ShopTableRow(long Id, string GianHang, string ShopeeUID, string Proxy, string KetNoiProxy, string Avatar, string TrangThai);

/// <summary>
/// Không gian 3 (macOS + Windows) — Quản lý Đa Gian hàng, Kiểm tra Proxy TCP, Nhân bản Giọng, Lịch 24/7 &amp; Biểu đồ SKU.
/// </summary>
public sealed class MultiShopView : UserControl
{
    private readonly StudioRepository _repo;
    private readonly AppPaths _paths;

    private readonly DataGrid _shopGrid = new()
    {
        IsReadOnly = true, Background = StudioTheme.BrushBgInput, GridLinesVisibility = DataGridGridLinesVisibility.All,
        HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Auto,
    };
    private readonly StackPanel _analyticsRowsPanel = new() { Spacing = 4 };
    private readonly SkuAnalyticsChartControl _analyticsChart = new();

    private readonly StudioTextBox _nameBox = new("Tên Shop (VD: Maison Studio)");
    private readonly StudioTextBox _uidBox = new("UID (vd: shopee_vn_882910)");
    private readonly StudioTextBox _proxyBox = new("Proxy URI (tuỳ chọn)");
    private readonly StudioStatusPill _proxyProbePill = new("Proxy: Chưa kiểm tra");

    private readonly StudioTextBox _voiceWavBox = new("WAV giọng chủ shop 15–30s...");
    private readonly TextBlock _voiceMetaLbl = new() { FontFamily = StudioTheme.MonoFont, FontSize = 11.5, Foreground = StudioTheme.BrushTextSecondary, Text = "Chưa nạp mẫu WAV" };
    private readonly Slider _speedTrack = new() { Minimum = 85, Maximum = 115, Value = 100 };
    private readonly TextBlock _speedLbl = new() { FontFamily = StudioTheme.MonoFont, FontSize = 11.5, Foreground = StudioTheme.BrushTextPrimary, Text = "100%", VerticalAlignment = VerticalAlignment.Center };

    private readonly CheckBox _autoScheduleCheck = new() { Content = "Tự động chuyển ca phát sóng 24/7", FontWeight = FontWeight.Bold };
    private readonly NumericUpDown _rotateSpin = new() { Minimum = 5, Maximum = 120, Increment = 5, Value = 15, Width = 110 };
    private readonly CheckBox[] _shiftChecks = new CheckBox[4];
    private readonly TextBlock _nextShiftLbl = new() { FontFamily = StudioTheme.MonoFont, FontSize = 11.5, Foreground = StudioTheme.BrushTealGood, VerticalAlignment = VerticalAlignment.Center };

    private readonly Dictionary<long, string> _proxyStatuses = new();
    private IReadOnlyList<ShopProfileRow> _shops = Array.Empty<ShopProfileRow>();
    private ShopUiSettings _selectedSettings = new();
    private bool _suppressSelection;

    public IReadOnlyList<ShopProfileRow> LoadedShops => _shops;
    public event Action<ShopProfileRow>? ShopSelectedForLive;
    public event Action<ShopProfileRow>? ShopSelectedForAvatar;

    public MultiShopView(StudioRepository repo, AppPaths paths)
    {
        _repo = repo;
        _paths = paths;
        Background = StudioTheme.BrushBgShell;
        BuildLayout();
    }

    private Window? OwnerWin => TopLevel.GetTopLevel(this) as Window;

    private void BuildLayout()
    {
        var root = new Grid { ColumnDefinitions = new ColumnDefinitions("1.28*,*"), Margin = new Thickness(12, 10, 12, 12), ColumnSpacing = 12 };
        var left = new Grid { RowDefinitions = new RowDefinitions("1.15*,*"), RowSpacing = 12 };

        var shopCard = new StudioCard("Hồ sơ Đa Gian hàng (Cô lập Profile & Proxy)", StudioTheme.ShopeeOrange, StudioIcon.Store);
        shopCard.AddHeaderControl(_proxyProbePill);

        var shopBody = new Grid { RowDefinitions = new RowDefinitions("Auto,*,Auto"), RowSpacing = 10 };
        var addBar = new Grid { ColumnDefinitions = new ColumnDefinitions("1.1*,1*,1.2*,Auto"), ColumnSpacing = 8 };
        var addBtn = new StudioButton("Thêm Shop", StudioButtonVariant.SecondarySlate, StudioIcon.Plus);
        addBtn.Click += async (_, _) => await CreateShopAsync();
        Grid.SetColumn(_uidBox, 1); Grid.SetColumn(_proxyBox, 2); Grid.SetColumn(addBtn, 3);
        addBar.Children.Add(_nameBox); addBar.Children.Add(_uidBox); addBar.Children.Add(_proxyBox); addBar.Children.Add(addBtn);

        _shopGrid.Columns.Add(new DataGridTextColumn { Header = "Gian hàng", Binding = new Binding(nameof(ShopTableRow.GianHang)), MinWidth = 145, Width = new DataGridLength(1.3, DataGridLengthUnitType.Star) });
        _shopGrid.Columns.Add(new DataGridTextColumn { Header = "Shopee UID", Binding = new Binding(nameof(ShopTableRow.ShopeeUID)), MinWidth = 125, Width = new DataGridLength(1.1, DataGridLengthUnitType.Star) });
        _shopGrid.Columns.Add(new DataGridTextColumn { Header = "Proxy", Binding = new Binding(nameof(ShopTableRow.Proxy)), MinWidth = 90, Width = new DataGridLength(0.9, DataGridLengthUnitType.Star) });
        _shopGrid.Columns.Add(new DataGridTextColumn { Header = "Kết nối", Binding = new Binding(nameof(ShopTableRow.KetNoiProxy)), MinWidth = 90, Width = new DataGridLength(0.85, DataGridLengthUnitType.Star) });
        _shopGrid.Columns.Add(new DataGridTextColumn { Header = "Avatar", Binding = new Binding(nameof(ShopTableRow.Avatar)), MinWidth = 85, Width = new DataGridLength(0.85, DataGridLengthUnitType.Star) });
        _shopGrid.Columns.Add(new DataGridTextColumn { Header = "Trạng thái", Binding = new Binding(nameof(ShopTableRow.TrangThai)), MinWidth = 95, Width = new DataGridLength(0.9, DataGridLengthUnitType.Star) });
        _shopGrid.SelectionChanged += async (_, _) => { if (!_suppressSelection && CurrentShop() is { } s) await LoadShopDetailsAsync(s); };

        var gridFrame = new Border
        {
            BorderBrush = StudioTheme.BrushBorderSubtle, BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8), ClipToBounds = true, Child = _shopGrid,
        };

        var actBar = new WrapPanel { Orientation = Orientation.Horizontal };
        var openLiveBtn = new StudioButton("Mở Phòng Live", StudioButtonVariant.PrimaryOrange, StudioIcon.Broadcast) { Margin = new Thickness(0, 0, 8, 2) };
        var openAvatarBtn = new StudioButton("Cài Avatar .avpkg", StudioButtonVariant.SecondarySlate, StudioIcon.Sliders) { Margin = new Thickness(0, 0, 8, 2) };
        var testProxyBtn = new StudioButton("Kiểm tra Proxy", StudioButtonVariant.GhostDark, StudioIcon.Refresh) { Margin = new Thickness(0, 0, 8, 2) };
        var delShopBtn = new StudioButton("Xoá Shop", StudioButtonVariant.DangerRed, StudioIcon.Trash) { Margin = new Thickness(0, 0, 0, 2) };
        openLiveBtn.Click += async (_, _) => await EmitShopSelectionAsync(true);
        openAvatarBtn.Click += async (_, _) => await EmitShopSelectionAsync(false);
        testProxyBtn.Click += async (_, _) => await CheckSelectedProxyAsync();
        delShopBtn.Click += async (_, _) => await DeleteSelectedShopAsync();
        actBar.Children.Add(openLiveBtn); actBar.Children.Add(openAvatarBtn); actBar.Children.Add(testProxyBtn); actBar.Children.Add(delShopBtn);

        Grid.SetRow(gridFrame, 1); Grid.SetRow(actBar, 2);
        shopBody.Children.Add(addBar); shopBody.Children.Add(gridFrame); shopBody.Children.Add(actBar);
        shopCard.BodyContent = shopBody;

        var botSplit = new Grid { ColumnDefinitions = new ColumnDefinitions("*,*"), ColumnSpacing = 12 };
        var voiceCard = BuildVoiceCloneCard();
        var schedCard = BuildScheduleCard();
        Grid.SetColumn(schedCard, 1);
        botSplit.Children.Add(voiceCard); botSplit.Children.Add(schedCard);

        Grid.SetRow(botSplit, 1);
        left.Children.Add(shopCard); left.Children.Add(botSplit);

        var rightCard = new StudioCard("Thống kê Bình luận theo Mã SKU", StudioTheme.TextSecondary, StudioIcon.Chart);
        var rightSplit = new Grid { RowDefinitions = new RowDefinitions("1.1*,*"), RowSpacing = 12 };

        var tableBox = new Border
        {
            Background = StudioTheme.BrushBgInput,
            BorderBrush = StudioTheme.BrushBorderSubtle,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(7),
            ClipToBounds = true,
        };
        var tableGrid = new Grid { RowDefinitions = new RowDefinitions("Auto,*") };
        var hdrRow = new Grid { ColumnDefinitions = new ColumnDefinitions("54,*,50,42,42,50,58"), ColumnSpacing = 6 };
        string[] hdrs = { "Mã", "Sản phẩm", "Tổng", "P0", "P1", "Chặn", "Trễ" };
        for (var i = 0; i < hdrs.Length; i++)
        {
            var tb = new TextBlock
            {
                Text = hdrs[i], FontSize = 11, FontWeight = FontWeight.SemiBold, Foreground = StudioTheme.BrushTextSecondary,
                HorizontalAlignment = i >= 2 ? HorizontalAlignment.Right : HorizontalAlignment.Left,
            };
            Grid.SetColumn(tb, i);
            hdrRow.Children.Add(tb);
        }
        var hdrWrap = new Border
        {
            Background = StudioTheme.BrushBgCardHeader,
            BorderBrush = StudioTheme.BrushBorderSubtle,
            BorderThickness = new Thickness(0, 0, 0, 1),
            Padding = new Thickness(10, 7),
            Child = hdrRow,
        };
        var rowsScroll = new ScrollViewer { Content = _analyticsRowsPanel, Padding = new Thickness(8, 6) };
        Grid.SetRow(rowsScroll, 1);
        tableGrid.Children.Add(hdrWrap); tableGrid.Children.Add(rowsScroll);
        tableBox.Child = tableGrid;

        Grid.SetRow(tableBox, 1);
        rightSplit.Children.Add(_analyticsChart); rightSplit.Children.Add(tableBox);
        rightCard.BodyContent = rightSplit;

        Grid.SetColumn(rightCard, 1);
        root.Children.Add(left); root.Children.Add(rightCard);
        Content = root;
    }

    private Control BuildVoiceCloneCard()
    {
        var card = new StudioCard("Nhân bản Giọng Chủ shop (VieNeu-TTS)", StudioTheme.TealGood, StudioIcon.Mic);
        var sp = new StackPanel { Spacing = 8 };
        var wavRow = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), ColumnSpacing = 6 };
        var pickBtn = new StudioButton("Chọn WAV", StudioButtonVariant.SecondarySlate);
        pickBtn.Click += async (_, _) => await BrowseVoiceWavAsync();
        Grid.SetColumn(pickBtn, 1);
        wavRow.Children.Add(_voiceWavBox); wavRow.Children.Add(pickBtn);

        var spdRow = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*,Auto"), ColumnSpacing = 8 };
        spdRow.Children.Add(new TextBlock { Text = "Tốc độ:", Foreground = StudioTheme.BrushTextSecondary, VerticalAlignment = VerticalAlignment.Center });
        Grid.SetColumn(_speedTrack, 1); Grid.SetColumn(_speedLbl, 2);
        spdRow.Children.Add(_speedTrack); spdRow.Children.Add(_speedLbl);
        _speedTrack.PropertyChanged += (_, e) => { if (e.Property == Slider.ValueProperty) _speedLbl.Text = $"{(int)Math.Round(_speedTrack.Value)}%"; };

        var saveBtn = new StudioButton("Lưu Cấu hình Giọng", StudioButtonVariant.SuccessTeal, StudioIcon.Check);
        saveBtn.Click += async (_, _) => await SaveSelectedShopSettingsAsync();
        sp.Children.Add(wavRow); sp.Children.Add(_voiceMetaLbl); sp.Children.Add(spdRow); sp.Children.Add(saveBtn);
        card.BodyContent = sp;
        return card;
    }

    private Control BuildScheduleCard()
    {
        var card = new StudioCard("Lịch Phát Sóng 24/7 & Xoay Biến thể", StudioTheme.AmberWarn, StudioIcon.Sliders);
        var sp = new StackPanel { Spacing = 6 };
        var rot = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        rot.Children.Add(new TextBlock { Text = "Xoay biến thể mỗi (phút):", Foreground = StudioTheme.BrushTextSecondary, VerticalAlignment = VerticalAlignment.Center });
        rot.Children.Add(_rotateSpin);
        sp.Children.Add(_autoScheduleCheck);
        sp.Children.Add(rot);

        var defaults = ShopUiSettings.DefaultShifts();
        for (var i = 0; i < 4; i++)
        {
            var sh = defaults[i];
            var cb = new CheckBox { Content = $"{sh.Label} ({sh.StartHm} – {sh.EndHm})", IsChecked = sh.Enabled, FontSize = 11.5 };
            _shiftChecks[i] = cb;
            sp.Children.Add(cb);
        }
        var bot = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto") };
        var saveBtn = new StudioButton("Lưu Lịch", StudioButtonVariant.PrimaryOrange, StudioIcon.Check);
        saveBtn.Click += async (_, _) => await SaveSelectedShopSettingsAsync();
        Grid.SetColumn(saveBtn, 1);
        bot.Children.Add(_nextShiftLbl); bot.Children.Add(saveBtn);
        sp.Children.Add(bot);
        card.BodyContent = sp;
        return card;
    }

    public async Task ReloadAsync()
    {
        _shops = await _repo.ListShopsAsync();
        var rows = new List<ShopTableRow>();
        foreach (var s in _shops)
        {
            var av = await _repo.GetAvatarForShopAsync(s.Id);
            var pState = _proxyStatuses.TryGetValue(s.Id, out var st) ? st : (string.IsNullOrWhiteSpace(s.ProxyUri) ? "Trực tiếp" : "Chưa kiểm tra");
            rows.Add(new ShopTableRow(s.Id, s.ShopName, s.ShopeeUid, string.IsNullOrWhiteSpace(s.ProxyUri) ? "(Trực tiếp)" : s.ProxyUri, pState, av is null ? "Chưa gắn" : $"{av.Id} (OK)", s.Status.ToString()));
        }
        _suppressSelection = true;
        try
        {
            _shopGrid.ItemsSource = rows;
            if (_shops.Count > 0) _shopGrid.SelectedIndex = 0;
        }
        finally { _suppressSelection = false; }
        if (_shops.Count > 0) await LoadShopDetailsAsync(_shops[0]);
    }

    private ShopProfileRow? CurrentShop()
    {
        var idx = _shopGrid.SelectedIndex;
        return idx >= 0 && idx < _shops.Count ? _shops[idx] : null;
    }

    private async Task LoadShopDetailsAsync(ShopProfileRow shop)
    {
        var analytics = await _repo.GetSkuAnalyticsAsync(shop.Id);
        _analyticsChart.SetData(analytics);
        RenderAnalyticsRows(analytics);

        var av = await _repo.GetAvatarForShopAsync(shop.Id);
        _voiceWavBox.Text = av?.VoiceRefWav ?? "";
        InspectWavHeader(_voiceWavBox.Text);

        _selectedSettings = ShopUiSettingsStore.Load(_paths.ForShop(shop.ShopeeUid));
        _speedTrack.Value = Math.Clamp(_selectedSettings.VoiceCloneSpeedPct, 85, 115);
        _autoScheduleCheck.IsChecked = _selectedSettings.AutoScheduleEnabled;
        _rotateSpin.Value = Math.Clamp(_selectedSettings.AutoRotateVariantMinutes, 5, 120);
        for (var i = 0; i < Math.Min(_shiftChecks.Length, _selectedSettings.Shifts.Count); i++)
        {
            var sh = _selectedSettings.Shifts[i];
            _shiftChecks[i].Content = $"{sh.Label} ({sh.StartHm} – {sh.EndHm})";
            _shiftChecks[i].IsChecked = sh.Enabled;
        }
        UpdateNextShiftLabel();
    }

    private void RenderAnalyticsRows(IReadOnlyList<SkuAnalyticsRow> analytics)
    {
        _analyticsRowsPanel.Children.Clear();
        if (analytics.Count == 0)
        {
            _analyticsRowsPanel.Children.Add(new TextBlock
            {
                Text = "Chưa có dữ liệu bình luận theo SKU trong phiên này.",
                Foreground = StudioTheme.BrushTextDim, FontSize = 11.5,
                HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 18),
            });
            return;
        }
        foreach (var r in analytics)
        {
            var g = new Grid { ColumnDefinitions = new ColumnDefinitions("54,*,50,42,42,50,58"), ColumnSpacing = 6 };
            void Cell(int col, string text, IBrush fg, bool right = false, bool mono = true)
            {
                var t = new TextBlock
                {
                    Text = text, FontSize = 11.5, Foreground = fg,
                    FontFamily = mono ? StudioTheme.MonoFont : StudioTheme.UiFont,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                    HorizontalAlignment = right ? HorizontalAlignment.Right : HorizontalAlignment.Left,
                    VerticalAlignment = VerticalAlignment.Center,
                };
                Grid.SetColumn(t, col);
                g.Children.Add(t);
            }
            Cell(0, r.PinIndex is { } p ? $"MÃ {p:00}" : "--", StudioTheme.BrushTextSecondary);
            Cell(1, r.ProductName, StudioTheme.BrushTextPrimary, mono: false);
            Cell(2, r.TotalComments.ToString(), StudioTheme.BrushSkyInfo, right: true);
            Cell(3, r.P0Count.ToString(), StudioTheme.BrushShopeeOrange, right: true);
            Cell(4, r.P1Count.ToString(), StudioTheme.BrushAmberWarn, right: true);
            Cell(5, r.BlockedCount.ToString(), StudioTheme.BrushCrimsonDanger, right: true);
            Cell(6, r.AvgLatencyMs is { } ms ? $"{Math.Round(ms, 0)}ms" : "-", StudioTheme.BrushTextSecondary, right: true);
            _analyticsRowsPanel.Children.Add(new Border
            {
                Background = StudioTheme.BrushBgCard, CornerRadius = new CornerRadius(5),
                Padding = new Thickness(6, 5), Child = g,
            });
        }
    }

    private void UpdateNextShiftLabel()
    {
        var nowHm = DateTime.Now.ToString("HH:mm");
        var active = _selectedSettings.Shifts.FirstOrDefault(s => s.Enabled && string.CompareOrdinal(nowHm, s.StartHm) >= 0 && string.CompareOrdinal(nowHm, s.EndHm) <= 0);
        _nextShiftLbl.Text = _autoScheduleCheck.IsChecked != true ? "Lịch tự động: TẮT" : active is not null ? $"Đang ca: {active.Label}" : "Chờ ca kế tiếp";
    }

    private async Task BrowseVoiceWavAsync()
    {
        var path = await StudioTheme.PickOpenFileAsync(this, "Chọn WAV giọng mẫu", "*.wav");
        if (path is null) return;
        _voiceWavBox.Text = path;
        InspectWavHeader(path);
    }

    private void InspectWavHeader(string? path)
    {
        if (string.IsNullOrWhiteSpace(path) || !File.Exists(path)) { _voiceMetaLbl.Text = "Chưa nạp mẫu WAV"; return; }
        try
        {
            using var fs = File.OpenRead(path);
            if (fs.Length < 44) { _voiceMetaLbl.Text = "WAV quá nhỏ"; return; }
            using var br = new BinaryReader(fs);
            var riff = new string(br.ReadChars(4)); br.ReadInt32(); var wave = new string(br.ReadChars(4));
            if (riff != "RIFF" || wave != "WAVE") { _voiceMetaLbl.Text = "Sai định dạng WAV"; return; }
            fs.Position = 22;
            var ch = br.ReadInt16(); var hz = br.ReadInt32(); var byteRate = br.ReadInt32();
            var sec = byteRate > 0 ? (fs.Length - 44) / (double)byteRate : 0;
            _voiceMetaLbl.Text = $"WAV {hz}Hz • {ch}ch • {sec:F1}s";
        }
        catch (IOException) { _voiceMetaLbl.Text = "Không đọc được WAV"; }
    }

    private async Task SaveSelectedShopSettingsAsync()
    {
        if (CurrentShop() is not { } s)
        {
            if (OwnerWin is { } win) await StudioDialogHelper.ConfirmAsync(win, "Chưa chọn Shop", "Hãy bấm chọn một gian hàng trong bảng trên trước.");
            return;
        }
        var sp = _paths.ForShop(s.ShopeeUid);
        var shifts = _selectedSettings.Shifts.Select((sh, i) => sh with { Enabled = i < _shiftChecks.Length && _shiftChecks[i].IsChecked == true }).ToList();
        _selectedSettings = _selectedSettings with
        {
            VoiceCloneSpeedPct = (int)Math.Round(_speedTrack.Value),
            AutoScheduleEnabled = _autoScheduleCheck.IsChecked == true,
            AutoRotateVariantMinutes = (int)Math.Round(_rotateSpin.Value ?? 15m),
            Shifts = shifts,
        };
        ShopUiSettingsStore.Save(sp, _selectedSettings);
        UpdateNextShiftLabel();
        if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Đã lưu", $"Đã lưu Giọng & Lịch 24/7 cho {s.ShopName}.");
    }

    private async Task CreateShopAsync()
    {
        var uid = (_uidBox.Text ?? "").Trim();
        var name = (_nameBox.Text ?? "").Trim();
        var proxy = string.IsNullOrWhiteSpace(_proxyBox.Text) ? null : _proxyBox.Text.Trim();
        try
        {
            var sp = _paths.ForShop(uid); sp.EnsureCreated();
            await _repo.CreateShopAsync(string.IsNullOrWhiteSpace(name) ? uid : name, uid, sp.WebViewDataDir, proxy);
            _nameBox.Text = ""; _uidBox.Text = ""; _proxyBox.Text = "";
            await ReloadAsync();
        }
        catch (Exception ex)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Không thêm được Shop", ex.Message);
        }
    }

    private async Task CheckSelectedProxyAsync()
    {
        if (CurrentShop() is not { } shop)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn Shop", "Hãy chọn một gian hàng trong bảng để kiểm tra Proxy.");
            return;
        }
        _proxyProbePill.SetState("Đang kiểm tra Proxy...", StudioTheme.AmberWarn);
        var res = await ProxyProber.ProbeAsync(shop.ProxyUri);
        _proxyStatuses[shop.Id] = res.Summary;
        var col = res.Status switch
        {
            ProxyProbeStatus.Ok or ProxyProbeStatus.Direct => StudioTheme.EmeraldGood,
            ProxyProbeStatus.Warn => StudioTheme.AmberWarn,
            _ => StudioTheme.CrimsonDanger,
        };
        _proxyProbePill.SetState(res.Summary, col);
        await ReloadAsync();
    }

    private async Task EmitShopSelectionAsync(bool forLive)
    {
        if (CurrentShop() is not { } shop)
        {
            if (OwnerWin is { } w) await StudioDialogHelper.ConfirmAsync(w, "Chưa chọn Shop", "Hãy chọn hoặc thêm mới một gian hàng trước.");
            return;
        }
        await LoadShopDetailsAsync(shop);
        if (forLive) ShopSelectedForLive?.Invoke(shop); else ShopSelectedForAvatar?.Invoke(shop);
    }

    private async Task DeleteSelectedShopAsync()
    {
        if (OwnerWin is null) return;
        if (CurrentShop() is not { } shop)
        {
            await StudioDialogHelper.ConfirmAsync(OwnerWin, "Chưa chọn Shop", "Hãy bấm chọn gian hàng cần xoá trong bảng.");
            return;
        }
        if (!await StudioDialogHelper.ConfirmAsync(OwnerWin, "Xoá Gian hàng", $"Xoá hồ sơ '{shop.ShopName}' ({shop.ShopeeUid}) và toàn bộ SKU/Avatar liên kết?", yesNo: true)) return;
        await _repo.DeleteShopAsync(shop.Id);
        await ReloadAsync();
    }
}
