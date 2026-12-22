using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Studio.App.Infrastructure;
using Studio.App.Persistence;

namespace Studio.App.UI;

/// <summary>
/// Cửa sổ chính Zero-OBS AI Live Commerce đa nền tảng (macOS + Windows) dùng Avalonia UI:
///   • Top Bar 3 không gian: Offline Avatar Studio, Phòng Live 3 Cột, Đa Gian hàng &amp; Lịch 24/7.
///   • Tự động nạp gian hàng mặc định khi khởi động và dừng phiên Live sạch khi đóng cửa sổ.
/// </summary>
public sealed class MainWindow : Window
{
    private readonly StudioRepository _repo;
    private readonly AvatarStudioView _avatarStudio;
    private readonly LiveRoomView _liveRoom;
    private readonly MultiShopView _multiShop;

    private readonly StudioButton[] _navButtons = new StudioButton[3];
    private readonly Control[] _workspaces = new Control[3];
    private readonly StudioStatusPill _activeShopPill = new("Shop: Chưa chọn");
    private readonly StudioStatusPill _globalSignalPill = new("OFFLINE");
    private bool _disposed;

    public int ActiveWorkspaceIndex { get; private set; }

    public MainWindow(string dbPath, AppPaths paths)
    {
        Title = "Zero-OBS AI Live Commerce Studio — Shopee VN (macOS + Windows)";
        Width = 1366;
        Height = 768;
        MinWidth = 1180;
        MinHeight = 680;
        Background = StudioTheme.BrushBgDeep;
        WindowStartupLocation = WindowStartupLocation.CenterScreen;

        _repo = StudioRepository.Open(dbPath);
        _avatarStudio = new AvatarStudioView(_repo, paths);
        _liveRoom = new LiveRoomView(_repo, paths);
        _multiShop = new MultiShopView(_repo, paths);

        _multiShop.ShopSelectedForLive += async shop =>
        {
            _activeShopPill.SetState($"Shop: {shop.ShopName}", StudioTheme.TealGood);
            _avatarStudio.AttachShop(shop);
            SwitchWorkspace(1);
            await _liveRoom.AttachShopAsync(shop);
        };
        _multiShop.ShopSelectedForAvatar += shop =>
        {
            _activeShopPill.SetState($"Shop: {shop.ShopName}", StudioTheme.EmeraldGood);
            _avatarStudio.AttachShop(shop);
            SwitchWorkspace(0);
        };
        _liveRoom.NavigateToAvatarRequested += () => SwitchWorkspace(0);
        _liveRoom.GlobalStatusChanged += (isLive, fps, codec, shopName) =>
        {
            if (isLive) _globalSignalPill.SetState($"ON AIR • {fps:F1} FPS • {codec}", StudioTheme.ShopeeOrange);
            else _globalSignalPill.SetState("OFFLINE", StudioTheme.TextDim);
            if (!string.IsNullOrWhiteSpace(shopName)) _activeShopPill.SetState($"Shop: {shopName}", StudioTheme.TealGood);
        };

        BuildShell();
        Opened += async (_, _) => await InitializeStartupShopAsync();
        Closing += (_, _) => DisposeResourcesSync();
    }

    private void BuildShell()
    {
        var shell = new Grid { RowDefinitions = new RowDefinitions("Auto,*") };
        var topBar = new Border
        {
            Background = StudioTheme.BrushBgDeep,
            BorderBrush = StudioTheme.BrushBorderSubtle,
            BorderThickness = new Thickness(0, 0, 0, 1),
            Padding = new Thickness(14, 9),
        };
        var topGrid = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*,Auto"), ColumnSpacing = 14 };

        var brand = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 9, VerticalAlignment = VerticalAlignment.Center };
        brand.Children.Add(new Border
        {
            Width = 30, Height = 30, CornerRadius = new CornerRadius(8), Background = StudioTheme.BrushShopeeOrange,
            Child = new Avalonia.Controls.Shapes.Path
            {
                Data = StudioTheme.IconGeometry(StudioIcon.Broadcast),
                Width = 15, Height = 15, Stroke = StudioTheme.BrushTextOnAccent, StrokeThickness = 1.9,
                HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
            },
        });
        brand.Children.Add(new TextBlock
        {
            Text = "ZERO-OBS STUDIO", FontWeight = FontWeight.Bold, FontSize = 13.5,
            Foreground = StudioTheme.BrushTextPrimary, VerticalAlignment = VerticalAlignment.Center,
        });
        brand.Children.Add(new Border
        {
            Background = StudioTheme.BrushBgCard, BorderBrush = StudioTheme.BrushBorderSubtle, BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(5), Padding = new Thickness(6, 2), VerticalAlignment = VerticalAlignment.Center,
            Child = new TextBlock { Text = "v3.0", FontFamily = StudioTheme.MonoFont, FontSize = 10, FontWeight = FontWeight.SemiBold, Foreground = StudioTheme.BrushTextDim },
        });

        var navPillRail = new Border
        {
            Background = Color.FromRgb(220, 217, 209) is var groove ? new Avalonia.Media.SolidColorBrush(groove) : StudioTheme.BrushBgDeep,
            BorderBrush = StudioTheme.BrushBorderSubtle,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(9),
            Padding = new Thickness(3),
            VerticalAlignment = VerticalAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        var nav = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 4, VerticalAlignment = VerticalAlignment.Center };
        (string Title, StudioIcon Icon)[] specs =
        {
            ("1. Avatar Studio", StudioIcon.Sliders),
            ("2. Live Control Room", StudioIcon.Broadcast),
            ("3. Đa Gian hàng & 24/7", StudioIcon.Store),
        };
        for (var i = 0; i < 3; i++)
        {
            var idx = i;
            var btn = new StudioButton(specs[i].Title, StudioButtonVariant.GhostDark, specs[i].Icon)
            {
                Padding = new Thickness(12, 6),
            };
            btn.Click += (_, _) => SwitchWorkspace(idx);
            _navButtons[i] = btn;
            nav.Children.Add(btn);
        }
        navPillRail.Child = nav;

        var right = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8, VerticalAlignment = VerticalAlignment.Center };
        right.Children.Add(_activeShopPill);
        right.Children.Add(_globalSignalPill);

        Grid.SetColumn(navPillRail, 1); Grid.SetColumn(right, 2);
        topGrid.Children.Add(brand); topGrid.Children.Add(navPillRail); topGrid.Children.Add(right);
        topBar.Child = topGrid;

        var host = new Grid { Background = StudioTheme.BrushBgShell };
        _workspaces[0] = _avatarStudio;
        _workspaces[1] = _liveRoom;
        _workspaces[2] = _multiShop;
        foreach (var w in _workspaces) { w.IsVisible = false; host.Children.Add(w); }

        Grid.SetRow(host, 1);
        shell.Children.Add(topBar); shell.Children.Add(host);
        Content = shell;
        SwitchWorkspace(1);
    }

    private async Task InitializeStartupShopAsync()
    {
        if (_disposed) return;
        try
        {
            await _multiShop.ReloadAsync();
            if (_disposed) return;
            if (_multiShop.LoadedShops.Count > 0 && _liveRoom.CurrentShop is null)
            {
                var first = _multiShop.LoadedShops[0];
                _activeShopPill.SetState($"Shop: {first.ShopName}", StudioTheme.TealGood);
                _avatarStudio.AttachShop(first);
                await _liveRoom.AttachShopAsync(first);
            }
            else if (_multiShop.LoadedShops.Count == 0)
            {
                _activeShopPill.SetState("Chưa có Shop — Hãy tạo mới", StudioTheme.AmberWarn);
                SwitchWorkspace(2);
            }
        }
        catch (ObjectDisposedException) { /* cửa sổ đã đóng trong khi khởi tạo */ }
    }

    public void SwitchWorkspace(int index)
    {
        ActiveWorkspaceIndex = Math.Clamp(index, 0, 2);
        for (var i = 0; i < 3; i++)
        {
            _workspaces[i].IsVisible = i == ActiveWorkspaceIndex;
            _navButtons[i].Variant = i == ActiveWorkspaceIndex ? StudioButtonVariant.SecondarySlate : StudioButtonVariant.GhostDark;
            _navButtons[i].BorderThickness = new Thickness(i == ActiveWorkspaceIndex ? 1 : 0);
        }
    }

    public void DisposeResourcesSync()
    {
        if (_disposed) return;
        _disposed = true;
        _avatarStudio.Dispose();
        Task.Run(() => _liveRoom.DisposeAsync().AsTask()).GetAwaiter().GetResult();
        _repo.Dispose();
    }
}
