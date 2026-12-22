using Avalonia;
using Avalonia.Headless;

[assembly: AvaloniaTestApplication(typeof(Studio.App.Tests.TestAppBuilder))]

namespace Studio.App.Tests;

public static class TestAppBuilder
{
    public static AppBuilder BuildAvaloniaApp() =>
        AppBuilder.Configure<Studio.App.App>()
            .UseHeadless(new AvaloniaHeadlessPlatformOptions());
}
