using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Controls.Presenters;
using Avalonia.Controls.Primitives;
using Avalonia.Input;
using Avalonia.Markup.Xaml.Styling;
using Avalonia.Media;
using Avalonia.Styling;
using Avalonia.Themes.Fluent;
using Studio.App.Infrastructure;
using Studio.App.UI;

namespace Studio.App;

public sealed class App : Application
{
    public override void Initialize()
    {
        RequestedThemeVariant = ThemeVariant.Light;

        var fluent = new FluentTheme();
        fluent.Palettes[ThemeVariant.Light] = new ColorPaletteResources
        {
            Accent = StudioTheme.ShopeeOrange,
            RegionColor = StudioTheme.BgShell,
            BaseHigh = StudioTheme.TextPrimary,
            BaseMediumHigh = StudioTheme.TextSecondary,
            BaseMedium = StudioTheme.TextDim,
            BaseLow = StudioTheme.BorderSubtle,
            AltHigh = StudioTheme.BgCard,
            ChromeLow = StudioTheme.BgCard,
            ChromeMediumLow = StudioTheme.BgCardHeader,
            ChromeMedium = StudioTheme.BgControlSecondary,
            ChromeHigh = StudioTheme.BorderInput,
        };
        Styles.Add(fluent);
        Styles.Add(new StyleInclude(new Uri("avares://Studio.App/"))
        {
            Source = new Uri("avares://Avalonia.Controls.DataGrid/Themes/Fluent.xaml"),
        });

        // Token Warm Daylight Aluminum (Braun / Teenage Engineering) cho FluentTheme controls
        Resources["SystemRegionBrush"] = StudioTheme.BrushBgShell;
        Resources["TextControlBackground"] = StudioTheme.BrushBgInput;
        Resources["TextControlBackgroundFocused"] = StudioTheme.BrushBgCard;
        Resources["TextControlBackgroundPointerOver"] = new SolidColorBrush(Color.FromRgb(250, 249, 246));
        Resources["TextControlBorderBrush"] = StudioTheme.BrushBorderInput;
        Resources["TextControlBorderBrushPointerOver"] = StudioTheme.BrushBorderFocus;
        Resources["TextControlBorderBrushFocused"] = StudioTheme.BrushShopeeOrange;
        Resources["TextControlForeground"] = StudioTheme.BrushTextPrimary;
        Resources["TextControlForegroundFocused"] = StudioTheme.BrushTextPrimary;
        Resources["TextControlPlaceholderForeground"] = StudioTheme.BrushTextDim;
        Resources["TextControlPlaceholderForegroundPointerOver"] = StudioTheme.BrushTextSecondary;
        Resources["TextControlPlaceholderForegroundFocused"] = StudioTheme.BrushTextDim;
        Resources["TextControlSelectionHighlightColor"] = StudioTheme.ShopeeOrange;

        Resources["ComboBoxBackground"] = StudioTheme.BrushBgCard;
        Resources["ComboBoxBackgroundPointerOver"] = StudioTheme.BrushBgControlSecondary;
        Resources["ComboBoxBackgroundPressed"] = StudioTheme.BrushBgDeep;
        Resources["ComboBoxBorderBrush"] = StudioTheme.BrushBorderInput;
        Resources["ComboBoxBorderBrushPointerOver"] = StudioTheme.BrushBorderFocus;
        Resources["ComboBoxForeground"] = StudioTheme.BrushTextPrimary;
        Resources["ComboBoxDropDownBackground"] = StudioTheme.BrushBgCard;
        Resources["ComboBoxDropDownBorderBrush"] = StudioTheme.BrushBorderInput;

        Resources["DataGridRowSelectedBackgroundColor"] = Color.FromArgb(24, 238, 77, 45);
        Resources["DataGridRowSelectedUnfocusedBackgroundColor"] = Color.FromArgb(16, 238, 77, 45);
        Resources["DataGridRowSelectedHoveredBackgroundColor"] = Color.FromArgb(34, 238, 77, 45);
        Resources["DataGridRowSelectedBackgroundBrush"] = new SolidColorBrush(Color.FromArgb(24, 238, 77, 45));
        Resources["DataGridRowSelectedUnfocusedBackgroundBrush"] = new SolidColorBrush(Color.FromArgb(16, 238, 77, 45));
        Resources["DataGridRowSelectedHoveredBackgroundBrush"] = new SolidColorBrush(Color.FromArgb(34, 238, 77, 45));
        Resources["DataGridCellFocusVisualPrimaryBrush"] = StudioTheme.BrushShopeeOrange;

        void AddBtnVariant(string cls, Color bg, Color hoverBg, Color border, Color fg)
        {
            var normal = new Style(x => x.OfType<Button>().Class(cls));
            normal.Setters.Add(new Setter(TemplatedControl.BackgroundProperty, new SolidColorBrush(bg)));
            normal.Setters.Add(new Setter(TemplatedControl.BorderBrushProperty, new SolidColorBrush(border)));
            normal.Setters.Add(new Setter(TemplatedControl.ForegroundProperty, new SolidColorBrush(fg)));
            Styles.Add(normal);

            var hover = new Style(x => x.OfType<Button>().Class(cls).Class(":pointerover").Template().OfType<ContentPresenter>().Name("PART_ContentPresenter"));
            hover.Setters.Add(new Setter(ContentPresenter.BackgroundProperty, new SolidColorBrush(hoverBg)));
            hover.Setters.Add(new Setter(ContentPresenter.BorderBrushProperty, new SolidColorBrush(border)));
            hover.Setters.Add(new Setter(ContentPresenter.ForegroundProperty, new SolidColorBrush(fg)));
            Styles.Add(hover);
        }

        // Chuẩn Braun: Nút phụ trắng/xám mờ chữ đen sắc nét; duy nhất nút chính mang màu Cam Vermilion
        AddBtnVariant("btn-primary", StudioTheme.ShopeeOrange, StudioTheme.ShopeeOrangeHover, StudioTheme.ShopeeOrangeDark, Colors.White);
        AddBtnVariant("btn-success", Color.FromRgb(236, 250, 243), Color.FromRgb(220, 245, 233), Color.FromRgb(134, 212, 174), StudioTheme.TealGood);
        AddBtnVariant("btn-danger", Color.FromRgb(254, 242, 242), Color.FromRgb(254, 226, 226), Color.FromRgb(248, 165, 165), StudioTheme.CrimsonDanger);
        AddBtnVariant("btn-ghost", Color.FromRgb(242, 240, 235), Color.FromRgb(231, 228, 220), StudioTheme.BorderSubtle, StudioTheme.TextSecondary);
        AddBtnVariant("btn-secondary", Colors.White, StudioTheme.BgControlSecondary, StudioTheme.BorderInput, StudioTheme.TextPrimary);

        Styles.Add(new Style(x => x.OfType<Button>().Class("studioBtn"))
        {
            Setters =
            {
                new Setter(InputElement.CursorProperty, new Cursor(StandardCursorType.Hand)),
                new Setter(TemplatedControl.CornerRadiusProperty, new CornerRadius(7)),
                new Setter(TemplatedControl.FontFamilyProperty, StudioTheme.UiFont),
            },
        });
        Styles.Add(new Style(x => x.OfType<Button>().Class("studioBtn").Class(":pressed"))
        {
            Setters = { new Setter(Visual.OpacityProperty, 0.80) },
        });
        Styles.Add(new Style(x => x.OfType<Button>().Class("studioBtn").Class(":disabled"))
        {
            Setters = { new Setter(Visual.OpacityProperty, 0.45) },
        });

        Styles.Add(new Style(x => x.OfType<ToggleButton>().Class("studioToggle"))
        {
            Setters =
            {
                new Setter(InputElement.CursorProperty, new Cursor(StandardCursorType.Hand)),
                new Setter(TemplatedControl.CornerRadiusProperty, new CornerRadius(7)),
            },
        });
        Styles.Add(new Style(x => x.OfType<ToggleButton>().Class("studioToggle").Template().OfType<ContentPresenter>().Name("PART_ContentPresenter"))
        {
            Setters =
            {
                new Setter(ContentPresenter.BackgroundProperty, StudioTheme.BrushBgInput),
                new Setter(ContentPresenter.BorderBrushProperty, StudioTheme.BrushBorderSubtle),
                new Setter(ContentPresenter.ForegroundProperty, StudioTheme.BrushTextSecondary),
            },
        });
        Styles.Add(new Style(x => x.OfType<ToggleButton>().Class("studioToggle").Class(":checked").Template().OfType<ContentPresenter>().Name("PART_ContentPresenter"))
        {
            Setters =
            {
                new Setter(ContentPresenter.BackgroundProperty, new SolidColorBrush(Color.FromRgb(254, 243, 239))),
                new Setter(ContentPresenter.BorderBrushProperty, StudioTheme.BrushShopeeOrange),
                new Setter(ContentPresenter.ForegroundProperty, StudioTheme.BrushShopeeOrangeDark),
            },
        });
        Styles.Add(new Style(x => x.OfType<ToggleButton>().Class("studioToggle").Class(":pointerover"))
        {
            Setters = { new Setter(Visual.OpacityProperty, 0.88) },
        });

        Styles.Add(new Style(x => x.OfType<TextBox>().Class("studioInput"))
        {
            Setters =
            {
                new Setter(TemplatedControl.BackgroundProperty, StudioTheme.BrushBgInput),
                new Setter(TemplatedControl.ForegroundProperty, StudioTheme.BrushTextPrimary),
                new Setter(TemplatedControl.BorderBrushProperty, StudioTheme.BrushBorderInput),
                new Setter(TemplatedControl.BorderThicknessProperty, new Thickness(1)),
                new Setter(TemplatedControl.CornerRadiusProperty, new CornerRadius(7)),
                new Setter(TemplatedControl.FontSizeProperty, 12.5),
                new Setter(TemplatedControl.FontFamilyProperty, StudioTheme.UiFont),
                new Setter(TemplatedControl.PaddingProperty, new Thickness(10, 6)),
                new Setter(Avalonia.Layout.Layoutable.MinHeightProperty, 32.0),
            },
        });
        Styles.Add(new Style(x => x.OfType<TextBox>().Class("studioInput").Class(":focus"))
        {
            Setters =
            {
                new Setter(TemplatedControl.BackgroundProperty, StudioTheme.BrushBgCard),
                new Setter(TemplatedControl.BorderBrushProperty, StudioTheme.BrushShopeeOrange),
            },
        });

        Styles.Add(new Style(x => x.OfType<CheckBox>())
        {
            Setters =
            {
                new Setter(TemplatedControl.ForegroundProperty, StudioTheme.BrushTextSecondary),
                new Setter(TemplatedControl.FontSizeProperty, 12.0),
                new Setter(InputElement.CursorProperty, new Cursor(StandardCursorType.Hand)),
            },
        });

        Styles.Add(new Style(x => x.OfType<DataGridColumnHeader>())
        {
            Setters =
            {
                new Setter(TemplatedControl.BackgroundProperty, StudioTheme.BrushBgCardHeader),
                new Setter(TemplatedControl.ForegroundProperty, StudioTheme.BrushTextSecondary),
                new Setter(TemplatedControl.FontSizeProperty, 11.5),
                new Setter(TemplatedControl.FontWeightProperty, FontWeight.SemiBold),
                new Setter(TemplatedControl.PaddingProperty, new Thickness(8, 6)),
            },
        });
        Styles.Add(new Style(x => x.OfType<DataGridCell>())
        {
            Setters =
            {
                new Setter(TemplatedControl.ForegroundProperty, StudioTheme.BrushTextPrimary),
                new Setter(TemplatedControl.FontSizeProperty, 12.0),
            },
        });
    }

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var paths = new AppPaths();
            var dbPath = Program.StartupDbPath ?? paths.DatabasePath;
            desktop.MainWindow = new MainWindow(dbPath, paths);
        }
        base.OnFrameworkInitializationCompleted();
    }
}
