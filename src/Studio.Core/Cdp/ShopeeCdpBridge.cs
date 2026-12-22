using System.Collections.Concurrent;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Threading.Channels;
using Studio.App.Brain;

namespace Studio.App.Cdp;

/// <summary>Phiên Chrome DevTools Protocol: trừu tượng hoá để kiểm thử mà không cần trình duyệt.</summary>
public interface ICdpSession : IAsyncDisposable
{
    /// <summary>(tên phương thức CDP, JSON params)</summary>
    event Action<string, string>? EventReceived;
    Task<string> SendAsync(string method, string paramsJson = "{}", CancellationToken ct = default);
}

/// <summary>Bộ chọn DOM Shopee Live. MẶC ĐỊNH LÀ ƯỚC LƯỢNG (chưa kiểm chứng với trang thật) — phải cấu hình khi triển khai.</summary>
public sealed record ShopeeUiSelectors(
    string ChatInput = "textarea, input[type='text'][placeholder]",
    string ChatSendButton = "button[type='submit'], button.send, [class*='send']",
    string CommentItem = "[class*='comment-item'], [class*='chat-item'], [class*='message-item']",
    string CommentList = "[class*='comment-list'], [class*='chat-list'], [class*='message-list']",
    string PinButtonTemplate = "[data-pin-index='{0}'] button, [class*='product-item']:nth-child({0}) [class*='pin']");

/// <summary>Giới hạn tốc độ thao tác (FR-S3.3): tối thiểu 4–5 giây giữa 2 thao tác + độ trễ gõ phím ngẫu nhiên.</summary>
public sealed class ActionThrottle
{
    private readonly TimeProvider _time;
    private readonly TimeSpan _min;
    private readonly Func<double> _rand01;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private long _lastTimestamp;
    private bool _hasLast;

    public static readonly TimeSpan DefaultMinInterval = TimeSpan.FromSeconds(4.5);

    public ActionThrottle(TimeProvider? time = null, TimeSpan? minInterval = null, Func<double>? rand01 = null)
    {
        _time = time ?? TimeProvider.System;
        _min = minInterval ?? DefaultMinInterval;
        if (_min < TimeSpan.FromSeconds(4)) throw new ArgumentOutOfRangeException(nameof(minInterval), "SRS: tối thiểu 4–5 giây/thao tác.");
        _rand01 = rand01 ?? Random.Shared.NextDouble;
    }

    /// <summary>Độ trễ gõ phím ngẫu nhiên (35–95 ms/ký tự).</summary>
    public TimeSpan TypingDelay(string text) => TimeSpan.FromMilliseconds(text.Length * (35 + 60 * _rand01()));

    /// <summary>Chờ tới lượt; trả về khoảng đã chờ. Các thao tác được tuần tự hoá.</summary>
    public async Task<IDisposable> AcquireAsync(CancellationToken ct)
    {
        await _gate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            if (_hasLast)
            {
                var jitter = TimeSpan.FromMilliseconds(500 * _rand01());
                var wait = _min + jitter - _time.GetElapsedTime(_lastTimestamp);
                if (wait > TimeSpan.Zero) await Task.Delay(wait, _time, ct).ConfigureAwait(false);
            }
        }
        catch { _gate.Release(); throw; }
        return new Releaser(this);
    }

    private sealed class Releaser : IDisposable
    {
        private ActionThrottle? _owner;
        public Releaser(ActionThrottle o) => _owner = o;
        public void Dispose()
        {
            var o = Interlocked.Exchange(ref _owner, null);
            if (o is null) return;
            o._lastTimestamp = o._time.GetTimestamp();
            o._hasLast = true;
            o._gate.Release();
        }
    }
}

/// <summary>Script dọn DOM bình luận cũ (chống tràn RAM khi treo máy 24h). Chạy mỗi 10 phút.</summary>
public static class DomPruner
{
    public static readonly TimeSpan Interval = TimeSpan.FromMinutes(10);

    /// <summary>Giữ lại <paramref name="keep"/> bình luận mới nhất trong danh sách; trả về JSON {removed, remaining}.</summary>
    public static string BuildScript(ShopeeUiSelectors sel, int keep = 80) => $$"""
        (() => {
          const items = Array.from(document.querySelectorAll({{JsonSerializer.Serialize(sel.CommentItem)}}));
          const excess = Math.max(0, items.length - {{keep}});
          for (let i = 0; i < excess; i++) { items[i].remove(); }
          return JSON.stringify({ removed: excess, remaining: items.length - excess });
        })()
        """;
}

/// <summary>Ghi lại payload thô (HTTP JSON/WebSocket) ra tệp JSONL để hiệu chỉnh bộ diễn giải với lưu lượng Shopee thật.</summary>
public sealed class CdpTrafficRecorder : IDisposable
{
    private readonly StreamWriter _w;
    private readonly object _gate = new();
    public CdpTrafficRecorder(string path)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path))!);
        _w = new StreamWriter(new FileStream(path, FileMode.Append, FileAccess.Write, FileShare.Read)) { AutoFlush = true };
    }
    public void Record(string kind, string url, string body)
    {
        // Cắt bỏ khoá phát sóng khỏi bản ghi để tệp không chứa secret.
        var safe = Regex.Replace(body, "(\"(?:stream_key|streamKey|push_key|pushKey|key)\"\\s*:\\s*\")[^\"]+", "$1***", RegexOptions.CultureInvariant);
        lock (_gate)
            _w.WriteLine(JsonSerializer.Serialize(new { t = DateTimeOffset.UtcNow, kind, url, body = safe }));
    }
    public void Dispose() { lock (_gate) _w.Dispose(); }
}

/// <summary>
/// ShopeeCdpBridge (FR-S3): lắng nghe THỤ ĐỘNG Network.responseReceived / Network.webSocketFrameReceived của phiên đăng nhập hợp lệ
/// (không gọi API ký x-sap-ri từ ngoài) để lấy bình luận, giỏ hàng + tồn kho, RTMP URL + Stream Key. Đồng thời thực thi
/// Ghim/Chat qua DOM với bộ điều tiết 4–5 giây và dọn DOM mỗi 10 phút.
/// </summary>
public sealed class ShopeeCdpBridge : IShopeeChatSender, IAsyncDisposable
{
    private readonly ICdpSession _cdp;
    private readonly TimeProvider _time;
    private readonly ActionThrottle _throttle;
    private readonly ShopeeUiSelectors _selectors;
    private readonly CdpTrafficRecorder? _recorder;
    private readonly Channel<(string RequestId, string Url)> _bodyQueue = Channel.CreateBounded<(string, string)>(
        new BoundedChannelOptions(256) { FullMode = BoundedChannelFullMode.DropOldest, SingleReader = true });
    private readonly ConcurrentDictionary<string, string> _pending = new();
    private readonly ConcurrentDictionary<string, byte> _seenComments = new();
    private readonly CancellationTokenSource _cts = new();
    private Task? _worker;
    private ITimer? _pruneTimer;
    private bool _started;

    public event Action<ShopeeComment>? CommentReceived;
    public event Action<IReadOnlyList<ShopeeCartItem>>? CartSynced;
    public event Action<StreamCredentials>? StreamCredentialsFound;
    public event Action<Exception>? Error;

    /// <summary>Chỉ xử lý phản hồi từ các host này (mặc định Shopee Live).</summary>
    public IReadOnlyList<string> HostSuffixes { get; init; } = new[] { "shopee.vn", "shopee.com", "shopeemobile.com" };

    public ShopeeCdpBridge(ICdpSession cdp, TimeProvider? time = null, ActionThrottle? throttle = null,
        ShopeeUiSelectors? selectors = null, CdpTrafficRecorder? recorder = null)
    {
        _cdp = cdp;
        _time = time ?? TimeProvider.System;
        _throttle = throttle ?? new ActionThrottle(_time);
        _selectors = selectors ?? new ShopeeUiSelectors();
        _recorder = recorder;
    }

    public async Task StartAsync(CancellationToken ct = default)
    {
        if (_started) return;
        _started = true;
        _cdp.EventReceived += OnCdpEvent;
        await _cdp.SendAsync("Network.enable", "{}", ct).ConfigureAwait(false);
        _worker = Task.Run(() => BodyWorkerAsync(_cts.Token));
        _pruneTimer = _time.CreateTimer(_ => _ = PruneAsync(), null, DomPruner.Interval, DomPruner.Interval);
    }

    // ------------------------------------------------------------------ sự kiện CDP
    private void OnCdpEvent(string method, string paramsJson)
    {
        try
        {
            switch (method)
            {
                case "Network.responseReceived":
                    OnResponseReceived(paramsJson);
                    break;
                case "Network.loadingFinished":
                    OnLoadingFinished(paramsJson);
                    break;
                case "Network.webSocketFrameReceived":
                    OnWebSocketFrame(paramsJson);
                    break;
            }
        }
        catch (Exception ex) when (ex is JsonException or InvalidOperationException or KeyNotFoundException)
        {
            Error?.Invoke(ex);
        }
    }

    private void OnResponseReceived(string p)
    {
        var node = JsonNode.Parse(p)!;
        var url = node["response"]?["url"]?.GetValue<string>() ?? "";
        var mime = node["response"]?["mimeType"]?.GetValue<string>() ?? "";
        var id = node["requestId"]?.GetValue<string>();
        if (id is null || !mime.Contains("json", StringComparison.OrdinalIgnoreCase)) return;
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri)) return;
        if (!HostSuffixes.Any(h => uri.Host.EndsWith(h, StringComparison.OrdinalIgnoreCase))) return;
        _pending[id] = url; // thân phản hồi chỉ lấy được SAU Network.loadingFinished
    }

    private void OnLoadingFinished(string p)
    {
        var id = JsonNode.Parse(p)?["requestId"]?.GetValue<string>();
        if (id is not null && _pending.TryRemove(id, out var url)) _bodyQueue.Writer.TryWrite((id, url));
    }

    private void OnWebSocketFrame(string p)
    {
        var resp = JsonNode.Parse(p)?["response"];
        var opcode = resp?["opcode"]?.GetValue<int>() ?? 1;
        var payload = resp?["payloadData"]?.GetValue<string>();
        if (payload is null || opcode != 1) return; // chỉ khung văn bản (JSON); khung nhị phân chưa hỗ trợ
        _recorder?.Record("ws", "", payload);
        Dispatch(ShopeePayloadInterpreter.ParseJson(payload));
    }

    private async Task BodyWorkerAsync(CancellationToken ct)
    {
        try
        {
            await foreach (var (requestId, url) in _bodyQueue.Reader.ReadAllAsync(ct).ConfigureAwait(false))
            {
                try
                {
                    var resp = await _cdp.SendAsync("Network.getResponseBody", JsonSerializer.Serialize(new { requestId }), ct).ConfigureAwait(false);
                    var node = JsonNode.Parse(resp);
                    var body = node?["body"]?.GetValue<string>();
                    if (body is null) continue;
                    if (node?["base64Encoded"]?.GetValue<bool>() == true) body = System.Text.Encoding.UTF8.GetString(Convert.FromBase64String(body));
                    _recorder?.Record("http", url, body);
                    Dispatch(ShopeePayloadInterpreter.ParseJson(body));
                }
                catch (Exception ex) when (ex is JsonException or InvalidOperationException or FormatException or IOException)
                {
                    Error?.Invoke(ex);
                }
            }
        }
        catch (OperationCanceledException) { /* tắt bridge */ }
    }

    private void Dispatch(JsonNode? root)
    {
        if (root is null) return;
        foreach (var c in ShopeePayloadInterpreter.ParseComments(root))
        {
            var key = c.ExternalId ?? $"{c.ViewerName}|{c.Text}|{c.TimestampMs}";
            if (_seenComments.Count > 5000) _seenComments.Clear(); // giới hạn bộ nhớ khi chạy 24h
            if (_seenComments.TryAdd(key, 0)) CommentReceived?.Invoke(c);
        }
        var cart = ShopeePayloadInterpreter.ParseCart(root);
        if (cart.Count > 0) CartSynced?.Invoke(cart);
        if (ShopeePayloadInterpreter.ParseStreamCredentials(root) is { } creds) StreamCredentialsFound?.Invoke(creds);
    }

    // ------------------------------------------------------------------ thao tác DOM (qua throttle)
    private async Task<string> EvalAsync(string js, CancellationToken ct)
    {
        var resp = await _cdp.SendAsync("Runtime.evaluate",
            JsonSerializer.Serialize(new { expression = js, returnByValue = true, awaitPromise = true }), ct).ConfigureAwait(false);
        var node = JsonNode.Parse(resp);
        if (node?["exceptionDetails"] is { } ex)
            throw new InvalidOperationException("Script DOM lỗi: " + (ex["text"]?.ToString() ?? "không rõ"));
        return node?["result"]?["value"]?.ToString() ?? "";
    }

    /// <summary>Gõ tin nhắn vào ô chat Shopee: chờ tới lượt (≥4,5 s), trễ gõ ngẫu nhiên, rồi bấm Gửi.</summary>
    public async Task SendChatAsync(string text, CancellationToken ct = default)
    {
        if (string.IsNullOrWhiteSpace(text)) return;
        if (text.Length > 140) text = text[..140];
        using var turn = await _throttle.AcquireAsync(ct).ConfigureAwait(false);
        await Task.Delay(_throttle.TypingDelay(text), _time, ct).ConfigureAwait(false);
        var js = $$"""
            (() => {
              const input = document.querySelector({{JsonSerializer.Serialize(_selectors.ChatInput)}});
              if (!input) return 'NO_INPUT';
              input.focus();
              const proto = input.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
              Object.getOwnPropertyDescriptor(proto, 'value').set.call(input, {{JsonSerializer.Serialize(text)}});
              input.dispatchEvent(new Event('input', { bubbles: true }));
              const btn = document.querySelector({{JsonSerializer.Serialize(_selectors.ChatSendButton)}});
              if (!btn) return 'NO_BUTTON';
              btn.click();
              return 'OK';
            })()
            """;
        var result = await EvalAsync(js, ct).ConfigureAwait(false);
        if (result != "OK") throw new InvalidOperationException($"Gửi chat thất bại: {result} (kiểm tra ShopeeUiSelectors).");
    }

    /// <summary>Ghim sản phẩm theo số thứ tự trong giỏ live.</summary>
    public async Task PinProductAsync(int pinIndex, CancellationToken ct = default)
    {
        if (pinIndex < 1) throw new ArgumentOutOfRangeException(nameof(pinIndex));
        using var turn = await _throttle.AcquireAsync(ct).ConfigureAwait(false);
        var selector = string.Format(System.Globalization.CultureInfo.InvariantCulture, _selectors.PinButtonTemplate, pinIndex);
        var js = $$"""
            (() => {
              const b = document.querySelector({{JsonSerializer.Serialize(selector)}});
              if (!b) return 'NO_PIN_BUTTON';
              b.click();
              return 'OK';
            })()
            """;
        var result = await EvalAsync(js, ct).ConfigureAwait(false);
        if (result != "OK") throw new InvalidOperationException($"Ghim sản phẩm {pinIndex} thất bại: {result}.");
    }

    /// <summary>Dọn DOM bình luận cũ. Public để kiểm thử và để bấm tay khi cần.</summary>
    public async Task<string> PruneAsync(CancellationToken ct = default)
    {
        try { return await EvalAsync(DomPruner.BuildScript(_selectors), ct).ConfigureAwait(false); }
        catch (Exception ex) when (ex is InvalidOperationException or JsonException)
        {
            Error?.Invoke(ex);
            return "";
        }
    }

    public async ValueTask DisposeAsync()
    {
        _cdp.EventReceived -= OnCdpEvent;
        _pruneTimer?.Dispose();
        _bodyQueue.Writer.TryComplete();
        await _cts.CancelAsync().ConfigureAwait(false);
        if (_worker is not null)
        {
            try { await _worker.ConfigureAwait(false); }
            catch (OperationCanceledException) { /* bình thường */ }
        }
        _cts.Dispose();
        await _cdp.DisposeAsync().ConfigureAwait(false);
    }
}
