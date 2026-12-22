using System.Collections.Concurrent;
using System.Diagnostics;
using System.Net.Http;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Studio.App.Cdp;

/// <summary>
/// Phiên CDP đa nền tảng (macOS + Windows) chạy Chrome / Edge / Chromium / Brave với profile cô lập hoàn toàn
/// theo từng shop (<c>--user-data-dir</c> + <c>--proxy-server</c>) và giao tiếp Chrome DevTools Protocol qua WebSocket.
/// </summary>
public sealed class ChromiumCdpSession : ICdpSession
{
    private readonly Process _browserProcess;
    private readonly ClientWebSocket _ws;
    private readonly SemaphoreSlim _sendGate = new(1, 1);
    private readonly ConcurrentDictionary<int, TaskCompletionSource<string>> _pendingCalls = new();
    private readonly CancellationTokenSource _cts = new();
    private readonly string? _proxyUser;
    private readonly string? _proxyPass;
    private Task? _receiveLoop;
    private int _nextId;
    private bool _disposed;

    public event Action<string, string>? EventReceived;
    public int DebugPort { get; }
    public string InitialUrl { get; }

    private ChromiumCdpSession(Process proc, ClientWebSocket ws, int port, string url, string? proxyUser, string? proxyPass)
    {
        _browserProcess = proc;
        _ws = ws;
        DebugPort = port;
        InitialUrl = url;
        _proxyUser = proxyUser;
        _proxyPass = proxyPass;
        _receiveLoop = Task.Run(() => ReceiveLoopAsync(_cts.Token));
    }

    public static string? FindBrowserExecutable()
    {
        var env = Environment.GetEnvironmentVariable("AVLIVE_BROWSER_PATH");
        if (!string.IsNullOrWhiteSpace(env) && File.Exists(env)) return env;

        var candidates = new List<string>();
        if (OperatingSystem.IsMacOS())
        {
            var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            foreach (var root in new[] { "/Applications", Path.Combine(home, "Applications") })
            {
                candidates.Add(Path.Combine(root, "Google Chrome.app", "Contents", "MacOS", "Google Chrome"));
                candidates.Add(Path.Combine(root, "Microsoft Edge.app", "Contents", "MacOS", "Microsoft Edge"));
                candidates.Add(Path.Combine(root, "Brave Browser.app", "Contents", "MacOS", "Brave Browser"));
                candidates.Add(Path.Combine(root, "Chromium.app", "Contents", "MacOS", "Chromium"));
            }
        }
        else if (OperatingSystem.IsWindows())
        {
            var pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            var pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
            var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            candidates.AddRange(new[]
            {
                Path.Combine(pf, "Google", "Chrome", "Application", "chrome.exe"),
                Path.Combine(pf86, "Google", "Chrome", "Application", "chrome.exe"),
                Path.Combine(local, "Google", "Chrome", "Application", "chrome.exe"),
                Path.Combine(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
                Path.Combine(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
                Path.Combine(local, "Chromium", "Application", "chrome.exe"),
            });
        }
        else
        {
            candidates.AddRange(new[] { "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/microsoft-edge" });
        }

        return candidates.FirstOrDefault(File.Exists);
    }

    public static async Task<ChromiumCdpSession> LaunchAsync(
        string userDataDir,
        string initialUrl = "https://live.shopee.vn/pc/setup",
        string? proxyUri = null,
        bool headless = false,
        string? browserExecutablePath = null,
        CancellationToken ct = default)
    {
        var exe = browserExecutablePath ?? FindBrowserExecutable()
            ?? throw new InvalidOperationException(
                "Không tìm thấy Google Chrome / Microsoft Edge / Chromium. Hãy cài đặt Chrome hoặc đặt biến môi trường AVLIVE_BROWSER_PATH.");

        Directory.CreateDirectory(userDataDir);
        var activePortFile = Path.Combine(userDataDir, "DevToolsActivePort");
        if (File.Exists(activePortFile))
            try { File.Delete(activePortFile); } catch (IOException) { /* sẽ ghi đè khi khởi chạy */ }

        var psi = new ProcessStartInfo(exe)
        {
            UseShellExecute = false,
            RedirectStandardOutput = false,
            RedirectStandardError = false,
            CreateNoWindow = headless,
        };
        psi.ArgumentList.Add($"--user-data-dir={userDataDir}");
        psi.ArgumentList.Add("--remote-debugging-port=0");
        psi.ArgumentList.Add("--no-first-run");
        psi.ArgumentList.Add("--no-default-browser-check");
        psi.ArgumentList.Add("--disable-background-timer-throttling");
        psi.ArgumentList.Add("--disable-renderer-backgrounding");
        psi.ArgumentList.Add("--disable-backgrounding-occluded-windows");
        psi.ArgumentList.Add("--window-size=1100,820");

        string? proxyUser = null, proxyPass = null;
        if (!string.IsNullOrWhiteSpace(proxyUri) && Uri.TryCreate(proxyUri, UriKind.Absolute, out var pu))
        {
            psi.ArgumentList.Add($"--proxy-server={pu.Scheme}://{pu.Host}:{pu.Port}");
            if (!string.IsNullOrEmpty(pu.UserInfo) && !pu.Scheme.StartsWith("socks", StringComparison.OrdinalIgnoreCase))
            {
                var parts = pu.UserInfo.Split(':', 2);
                proxyUser = Uri.UnescapeDataString(parts[0]);
                proxyPass = parts.Length > 1 ? Uri.UnescapeDataString(parts[1]) : "";
            }
        }

        if (headless)
        {
            psi.ArgumentList.Add("--headless=new");
            psi.ArgumentList.Add(initialUrl);
        }
        else
        {
            psi.ArgumentList.Add($"--app={initialUrl}");
        }

        var proc = Process.Start(psi) ?? throw new InvalidOperationException($"Không khởi chạy được trình duyệt: {exe}");
        try
        {
            var port = await WaitForDevToolsPortAsync(activePortFile, proc, TimeSpan.FromSeconds(20), ct).ConfigureAwait(false);
            var pageWsUri = await ResolvePageWebSocketUriAsync(port, initialUrl, ct).ConfigureAwait(false);
            var ws = new ClientWebSocket();
            await ws.ConnectAsync(pageWsUri, ct).ConfigureAwait(false);

            var session = new ChromiumCdpSession(proc, ws, port, initialUrl, proxyUser, proxyPass);
            if (!string.IsNullOrEmpty(proxyUser))
            {
                await session.SendAsync("Fetch.enable", """{"handleAuthRequests":true}""", ct).ConfigureAwait(false);
            }
            return session;
        }
        catch
        {
            KillProcessTreeQuietly(proc);
            proc.Dispose();
            throw;
        }
    }

    private static async Task<int> WaitForDevToolsPortAsync(string activePortFile, Process proc, TimeSpan timeout, CancellationToken ct)
    {
        var deadline = DateTime.UtcNow + timeout;
        while (DateTime.UtcNow < deadline)
        {
            ct.ThrowIfCancellationRequested();
            if (proc.HasExited)
                throw new InvalidOperationException($"Trình duyệt thoát sớm (exit={proc.ExitCode}) — kiểm tra Profile có đang mở bởi cửa sổ khác không.");
            if (File.Exists(activePortFile))
            {
                try
                {
                    var lines = await File.ReadAllLinesAsync(activePortFile, ct).ConfigureAwait(false);
                    if (lines.Length > 0 && int.TryParse(lines[0].Trim(), out var port) && port > 0)
                        return port;
                }
                catch (IOException) { /* Chrome đang ghi tệp */ }
            }
            await Task.Delay(80, ct).ConfigureAwait(false);
        }
        throw new TimeoutException("Hết thời gian chờ Chrome mở cổng gỡ lỗi CDP (DevToolsActivePort).");
    }

    private static async Task<Uri> ResolvePageWebSocketUriAsync(int port, string initialUrl, CancellationToken ct)
    {
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(5) };
        var deadline = DateTime.UtcNow.AddSeconds(10);
        while (DateTime.UtcNow < deadline)
        {
            ct.ThrowIfCancellationRequested();
            try
            {
                var raw = await http.GetStringAsync($"http://127.0.0.1:{port}/json/list", ct).ConfigureAwait(false);
                var arr = JsonNode.Parse(raw)?.AsArray();
                if (arr is not null)
                {
                    var target = arr.OfType<JsonObject>()
                        .FirstOrDefault(o => string.Equals(o["type"]?.GetValue<string>(), "page", StringComparison.OrdinalIgnoreCase)
                                             && o["webSocketDebuggerUrl"] is not null);
                    var wsUrl = target?["webSocketDebuggerUrl"]?.GetValue<string>();
                    if (!string.IsNullOrWhiteSpace(wsUrl)) return new Uri(wsUrl);
                }
                using var putResp = await http.PutAsync($"http://127.0.0.1:{port}/json/new?{Uri.EscapeDataString(initialUrl)}", null, ct).ConfigureAwait(false);
                if (putResp.IsSuccessStatusCode)
                {
                    var node = JsonNode.Parse(await putResp.Content.ReadAsStringAsync(ct).ConfigureAwait(false));
                    var wsUrl = node?["webSocketDebuggerUrl"]?.GetValue<string>();
                    if (!string.IsNullOrWhiteSpace(wsUrl)) return new Uri(wsUrl);
                }
            }
            catch (Exception ex) when (ex is HttpRequestException or JsonException) { /* Chrome đang khởi tạo endpoint HTTP */ }
            await Task.Delay(100, ct).ConfigureAwait(false);
        }
        throw new TimeoutException("Không tìm thấy Page WebSocket URL của Chrome CDP.");
    }

    public async Task<string> SendAsync(string method, string paramsJson = "{}", CancellationToken ct = default)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        var id = Interlocked.Increment(ref _nextId);
        var tcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
        _pendingCalls[id] = tcs;

        var payload = new JsonObject
        {
            ["id"] = id,
            ["method"] = method,
            ["params"] = string.IsNullOrWhiteSpace(paramsJson) ? new JsonObject() : JsonNode.Parse(paramsJson),
        }.ToJsonString();

        try
        {
            var bytes = Encoding.UTF8.GetBytes(payload);
            await _sendGate.WaitAsync(ct).ConfigureAwait(false);
            try
            {
                await _ws.SendAsync(bytes, WebSocketMessageType.Text, true, ct).ConfigureAwait(false);
            }
            finally { _sendGate.Release(); }

            using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeoutCts.CancelAfter(TimeSpan.FromSeconds(15));
            return await tcs.Task.WaitAsync(timeoutCts.Token).ConfigureAwait(false);
        }
        finally
        {
            _pendingCalls.TryRemove(id, out _);
        }
    }

    public Task NavigateAsync(string url, CancellationToken ct = default) =>
        SendAsync("Page.navigate", JsonSerializer.Serialize(new { url }), ct);

    public Task ReloadAsync(CancellationToken ct = default) =>
        SendAsync("Page.reload", "{}", ct);

    public Task ClearCookiesAsync(CancellationToken ct = default) =>
        SendAsync("Network.clearBrowserCookies", "{}", ct);

    private async Task ReceiveLoopAsync(CancellationToken ct)
    {
        var buffer = new byte[64 * 1024];
        using var ms = new MemoryStream();
        try
        {
            while (!ct.IsCancellationRequested && _ws.State == WebSocketState.Open)
            {
                ms.SetLength(0);
                WebSocketReceiveResult r;
                do
                {
                    r = await _ws.ReceiveAsync(buffer, ct).ConfigureAwait(false);
                    if (r.MessageType == WebSocketMessageType.Close) return;
                    ms.Write(buffer, 0, r.Count);
                } while (!r.EndOfMessage);

                if (r.MessageType != WebSocketMessageType.Text) continue;
                var json = Encoding.UTF8.GetString(ms.GetBuffer(), 0, (int)ms.Length);
                var node = JsonNode.Parse(json)?.AsObject();
                if (node is null) continue;

                if (node["id"] is JsonValue idVal && idVal.TryGetValue<int>(out var id))
                {
                    if (_pendingCalls.TryRemove(id, out var tcs))
                    {
                        if (node["error"] is { } err)
                            tcs.TrySetException(new InvalidOperationException(err["message"]?.ToString() ?? "Lỗi CDP"));
                        else
                            tcs.TrySetResult(node["result"]?.ToJsonString() ?? "{}");
                    }
                    continue;
                }

                var method = node["method"]?.GetValue<string>();
                if (string.IsNullOrEmpty(method)) continue;
                var paramStr = node["params"]?.ToJsonString() ?? "{}";

                if (method == "Fetch.authRequired" && !string.IsNullOrEmpty(_proxyUser))
                {
                    _ = HandleProxyAuthAsync(node["params"]);
                    continue;
                }
                if (method == "Fetch.requestPaused" && !string.IsNullOrEmpty(_proxyUser))
                {
                    _ = ContinuePausedRequestAsync(node["params"]);
                    continue;
                }

                EventReceived?.Invoke(method, paramStr);
            }
        }
        catch (OperationCanceledException) { /* tắt sạch */ }
        catch (Exception) { /* WS đóng */ }
        finally
        {
            foreach (var p in _pendingCalls.Values) p.TrySetCanceled();
        }
    }

    private async Task HandleProxyAuthAsync(JsonNode? p)
    {
        var reqId = p?["requestId"]?.GetValue<string>();
        if (string.IsNullOrEmpty(reqId) || _disposed) return;
        try
        {
            var payload = new JsonObject
            {
                ["requestId"] = reqId,
                ["authChallengeResponse"] = new JsonObject
                {
                    ["response"] = "ProvideCredentials",
                    ["username"] = _proxyUser,
                    ["password"] = _proxyPass ?? "",
                },
            }.ToJsonString();
            await SendAsync("Fetch.continueWithAuth", payload).ConfigureAwait(false);
        }
        catch { /* bỏ qua khi đóng */ }
    }

    private async Task ContinuePausedRequestAsync(JsonNode? p)
    {
        var reqId = p?["requestId"]?.GetValue<string>();
        if (string.IsNullOrEmpty(reqId) || _disposed) return;
        try
        {
            await SendAsync("Fetch.continueRequest", JsonSerializer.Serialize(new { requestId = reqId })).ConfigureAwait(false);
        }
        catch { /* bỏ qua khi đóng */ }
    }

    private static void KillProcessTreeQuietly(Process p)
    {
        try { if (!p.HasExited) p.Kill(entireProcessTree: true); }
        catch { /* đã thoát */ }
    }

    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        _disposed = true;
        try
        {
            if (_ws.State == WebSocketState.Open)
            {
                await _sendGate.WaitAsync(TimeSpan.FromSeconds(1)).ConfigureAwait(false);
                try
                {
                    var closePayload = Encoding.UTF8.GetBytes("""{"id":999999,"method":"Browser.close","params":{}}""");
                    await _ws.SendAsync(closePayload, WebSocketMessageType.Text, true, CancellationToken.None).ConfigureAwait(false);
                }
                finally { _sendGate.Release(); }
            }
        }
        catch { /* đóng ép bên dưới */ }

        await _cts.CancelAsync().ConfigureAwait(false);
        if (_receiveLoop is not null)
        {
            try { await _receiveLoop.WaitAsync(TimeSpan.FromSeconds(2)).ConfigureAwait(false); }
            catch { /* bỏ qua */ }
        }
        _ws.Dispose();
        _sendGate.Dispose();
        _cts.Dispose();
        if (!_browserProcess.HasExited)
        {
            using var waitCts = new CancellationTokenSource(1500);
            try { await _browserProcess.WaitForExitAsync(waitCts.Token).ConfigureAwait(false); }
            catch
            {
                KillProcessTreeQuietly(_browserProcess);
                try { _browserProcess.WaitForExit(1000); } catch { /* bỏ qua */ }
            }
        }
        _browserProcess.Dispose();
    }
}
