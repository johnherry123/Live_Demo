using System.Diagnostics;
using System.Net.Sockets;

namespace Studio.App.Network;

public enum ProxyProbeStatus
{
    Direct,
    Ok,
    Warn,
    Error,
}

public sealed record ProxyProbeResult(bool Ok, string Summary, ProxyProbeStatus Status);

/// <summary>Kiểm tra kết nối TCP thực tế và tính hợp lệ của URI Proxy đa nền tảng (macOS &amp; Windows).</summary>
public static class ProxyProber
{
    public static async Task<ProxyProbeResult> ProbeAsync(string? proxyUri, CancellationToken ct = default)
    {
        if (string.IsNullOrWhiteSpace(proxyUri))
            return new ProxyProbeResult(true, "Trực tiếp (Direct)", ProxyProbeStatus.Direct);

        if (!Uri.TryCreate(proxyUri, UriKind.Absolute, out var uri) || uri.Port <= 0)
            return new ProxyProbeResult(false, "URI Proxy không hợp lệ", ProxyProbeStatus.Error);

        if (uri.Scheme.StartsWith("socks", StringComparison.OrdinalIgnoreCase) && !string.IsNullOrEmpty(uri.UserInfo))
            return new ProxyProbeResult(false, "SOCKS5 có user:pass không được Chromium hỗ trợ", ProxyProbeStatus.Warn);

        using var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        cts.CancelAfter(TimeSpan.FromSeconds(5));
        var sw = Stopwatch.StartNew();
        try
        {
            using var tcp = new TcpClient();
            await tcp.ConnectAsync(uri.Host, uri.Port, cts.Token).ConfigureAwait(false);
            sw.Stop();
            return new ProxyProbeResult(true, $"Proxy OK • {sw.ElapsedMilliseconds}ms", ProxyProbeStatus.Ok);
        }
        catch (OperationCanceledException)
        {
            return new ProxyProbeResult(false, "Proxy Timeout (>5s)", ProxyProbeStatus.Error);
        }
        catch (Exception ex) when (ex is SocketException or ArgumentException)
        {
            return new ProxyProbeResult(false, $"Lỗi TCP: {ex.GetType().Name}", ProxyProbeStatus.Error);
        }
    }
}
