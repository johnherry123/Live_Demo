using System.Collections.Concurrent;
using System.Net.WebSockets;
using System.Text;
using Studio.App.Brain;
using Studio.Contracts;
using Studio.Contracts.Ipc;

namespace Studio.App.Ipc;

public sealed class EngineRejectedException : Exception
{
    public EngineErrorCode? Code { get; }
    public EngineRejectedException(string commandKind, EngineErrorCode? code, string? detail)
        : base($"Engine từ chối {commandKind}: {code?.ToString() ?? "?"} {detail}") => Code = code;
}

public sealed record EngineHandshakeInfo(int ShopProfileId, string ShopeeUid, string DataRoot,
    string ClientName = "Studio.App", string ClientVersion = "0.2.0");

/// <summary>
/// Phía client của IPC Control Plane (Python là WebSocket server). Gồm: bắt tay + xác thực token, gửi lệnh có chờ ACK,
/// nhận sự kiện, heartbeat PING/PONG và giải phóng đầy đủ tài nguyên khi Dispose.
/// </summary>
public sealed class EngineWebSocketHub : IEngineCommandSink, IAsyncDisposable
{
    private readonly Uri _uri;
    private readonly string _token;
    private readonly EngineHandshakeInfo _info;
    private readonly TimeProvider _time;
    private readonly SemaphoreSlim _sendGate = new(1, 1);
    private readonly ConcurrentDictionary<string, TaskCompletionSource<AckEvent>> _acks = new();
    private readonly ConcurrentDictionary<Guid, Func<IpcEvent, bool>> _waiters = new();
    private readonly ConcurrentDictionary<Guid, TaskCompletionSource<IpcEvent>> _waiterTasks = new();
    private ClientWebSocket? _ws;
    private CancellationTokenSource? _cts;
    private Task? _receiveLoop;
    private Task? _heartbeatLoop;
    private bool _disposed;

    public HandshakeOkEvent? Handshake { get; private set; }
    public bool IsConnected => _ws?.State == WebSocketState.Open;
    public TimeSpan HeartbeatInterval { get; init; } = TimeSpan.FromSeconds(2);
    public TimeSpan AckTimeout { get; init; } = TimeSpan.FromSeconds(5);

    public event Action<IpcEvent>? EventReceived;
    public event Action<EngineStatsEvent>? StatsReceived;
    public event Action<SpeechProgressEvent>? SpeechProgress;
    public event Action<EngineErrorEvent>? EngineError;
    public event Action<Exception?>? Disconnected;
  
    public double LastRoundTripMs { get; private set; }

    public EngineWebSocketHub(Uri uri, string authToken, EngineHandshakeInfo info, TimeProvider? time = null)
    {
        _uri = uri; _token = authToken; _info = info;
        _time = time ?? TimeProvider.System;
    }

    public async Task<HandshakeOkEvent> ConnectAsync(CancellationToken ct = default)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        var ws = new ClientWebSocket();
        var cts = new CancellationTokenSource();
        try
        {
            using var connectCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            connectCts.CancelAfter(TimeSpan.FromSeconds(8));
            await ws.ConnectAsync(_uri, connectCts.Token).ConfigureAwait(false);
        }
        catch
        {
            ws.Dispose(); cts.Dispose();
            throw;
        }
        _ws = ws;
        _cts = cts;
        _receiveLoop = Task.Run(() => ReceiveLoopAsync(ws, cts.Token));

        var hello = new HandshakeCommand
        {
            ClientName = _info.ClientName, ClientVersion = _info.ClientVersion, AuthToken = _token,
            ShopProfileId = _info.ShopProfileId, ShopeeUid = _info.ShopeeUid, DataRoot = _info.DataRoot,
        };
        var waitOk = WaitForAsync<HandshakeOkEvent>(_ => true, TimeSpan.FromSeconds(8), ct);
        await SendRawAsync(hello, ct).ConfigureAwait(false);
        try
        {
            Handshake = await waitOk.ConfigureAwait(false);
        }
        catch (TimeoutException)
        {
            await DisposeAsync().ConfigureAwait(false);
            throw new InvalidOperationException("Engine không phản hồi HANDSHAKE (sai token hoặc Engine chưa sẵn sàng).");
        }
        catch
        {
            await DisposeAsync().ConfigureAwait(false);   
            throw;
        }
        _heartbeatLoop = Task.Run(() => HeartbeatLoopAsync(cts.Token));
        return Handshake;
    }

    // ------------------------------------------------------------------ gửi
    private async Task SendRawAsync(IpcCommand cmd, CancellationToken ct)
    {
        var bytes = IpcSerializer.SerializeToUtf8(cmd);
        await _sendGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            var ws = _ws ?? throw new InvalidOperationException("Chưa kết nối Engine.");
            await ws.SendAsync(bytes, WebSocketMessageType.Text, true, ct).ConfigureAwait(false);
        }
        finally { _sendGate.Release(); }
    }

    /// <summary>Gửi lệnh và KHÔNG chờ ACK (dùng cho lệnh tần suất cao).</summary>
    public Task SendAsync(IpcCommand command, CancellationToken ct = default) => SendRawAsync(command, ct);

    /// <summary>Gửi lệnh và chờ ACK tương ứng. REJECTED → <see cref="EngineRejectedException"/>.</summary>
    public async Task<AckEvent> SendAndWaitAckAsync(IpcCommand command, CancellationToken ct = default, TimeSpan? timeout = null)
    {
        var tcs = new TaskCompletionSource<AckEvent>(TaskCreationOptions.RunContinuationsAsynchronously);
        _acks[command.MsgId] = tcs;
        try
        {
            await SendRawAsync(command, ct).ConfigureAwait(false);
            var ack = await tcs.Task.WaitAsync(timeout ?? AckTimeout, _time, ct).ConfigureAwait(false);
            if (ack.Status == AckStatus.Rejected) throw new EngineRejectedException(command.Kind, ack.ErrorCode, ack.Detail);
            return ack;
        }
        finally { _acks.TryRemove(command.MsgId, out _); }
    }

    // ------------------------------------------------------------------ nhận
    private async Task ReceiveLoopAsync(ClientWebSocket ws, CancellationToken ct)
    {
        var buffer = new byte[64 * 1024];
        Exception? failure = null;
        try
        {
            using var ms = new MemoryStream();
            while (!ct.IsCancellationRequested && ws.State == WebSocketState.Open)
            {
                ms.SetLength(0);
                ValueWebSocketReceiveResult r;
                do
                {
                    r = await ws.ReceiveAsync(buffer.AsMemory(), ct).ConfigureAwait(false);
                    if (r.MessageType == WebSocketMessageType.Close) return;
                    ms.Write(buffer, 0, r.Count);
                    if (ms.Length > 4 * 1024 * 1024) throw new InvalidDataException("Khung IPC quá lớn.");
                } while (!r.EndOfMessage);

                if (r.MessageType != WebSocketMessageType.Text) continue;
                IpcEvent evt;
                try { evt = IpcSerializer.DeserializeEvent(Encoding.UTF8.GetString(ms.GetBuffer(), 0, (int)ms.Length)); }
                catch (ContractViolationException) { continue; } // khung sai hợp đồng: bỏ qua, không làm sập kết nối
                Route(evt);
            }
        }
        catch (OperationCanceledException) { /* tắt chủ động */ }
        catch (Exception ex) when (ex is WebSocketException or IOException or InvalidDataException) { failure = ex; }
        finally
        {
            foreach (var t in _acks.Values) t.TrySetException(new IOException("Mất kết nối Engine."));
            foreach (var t in _waiterTasks.Values) t.TrySetException(new IOException("Mất kết nối Engine."));
            if (!_disposed) Disconnected?.Invoke(failure);
        }
    }

    private void Route(IpcEvent evt)
    {
        switch (evt)
        {
            case AckEvent ack when _acks.TryGetValue(ack.AckMsgId, out var tcs):
                tcs.TrySetResult(ack);
                break;
            case EngineStatsEvent s: StatsReceived?.Invoke(s); break;
            case SpeechProgressEvent sp: SpeechProgress?.Invoke(sp); break;
            case EngineErrorEvent err: EngineError?.Invoke(err); break;
        }
        foreach (var (id, predicate) in _waiters)
            if (predicate(evt) && _waiterTasks.TryRemove(id, out var wt)) { _waiters.TryRemove(id, out _); wt.TrySetResult(evt); }
        EventReceived?.Invoke(evt);
    }

    /// <summary>Chờ sự kiện kiểu T thoả điều kiện (đăng ký TRƯỚC khi gửi lệnh để không lỡ sự kiện).</summary>
    public Task<T> WaitForAsync<T>(Func<T, bool> predicate, TimeSpan timeout, CancellationToken ct = default) where T : IpcEvent
    {
        var id = Guid.NewGuid();
        var tcs = new TaskCompletionSource<IpcEvent>(TaskCreationOptions.RunContinuationsAsynchronously);
        _waiterTasks[id] = tcs;
        _waiters[id] = e => e is T t && predicate(t);
        return Await();

        async Task<T> Await()
        {
            try { return (T)await tcs.Task.WaitAsync(timeout, _time, ct).ConfigureAwait(false); }
            finally { _waiters.TryRemove(id, out _); _waiterTasks.TryRemove(id, out _); }
        }
    }

    private async Task HeartbeatLoopAsync(CancellationToken ct)
    {
        try
        {
            using var timer = new PeriodicTimer(HeartbeatInterval, _time);
            while (await timer.WaitForNextTickAsync(ct).ConfigureAwait(false))
            {
                var ping = new PingCommand();
                var start = _time.GetTimestamp();
                try
                {
                    await SendAndWaitAckAsync(ping, ct, TimeSpan.FromSeconds(3)).ConfigureAwait(false);
                    LastRoundTripMs = _time.GetElapsedTime(start).TotalMilliseconds;
                }
                catch (Exception ex) when (ex is TimeoutException or IOException or WebSocketException or InvalidOperationException)
                {
                    return; // ReceiveLoop sẽ phát Disconnected
                }
            }
        }
        catch (OperationCanceledException) { /* tắt chủ động */ }
    }

    // ------------------------------------------------------------------ vòng đời
    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        _disposed = true;
        var cts = _cts;
        var ws = _ws;
        if (cts is not null) await cts.CancelAsync().ConfigureAwait(false);
        if (ws is { State: WebSocketState.Open or WebSocketState.CloseReceived })
        {
            try
            {
                using var closeCts = new CancellationTokenSource(TimeSpan.FromSeconds(2));
                await ws.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "bye", closeCts.Token).ConfigureAwait(false);
            }
            catch (Exception ex) when (ex is WebSocketException or OperationCanceledException or IOException) { /* đóng ép */ }
        }
        foreach (var t in new[] { _receiveLoop, _heartbeatLoop })
        {
            if (t is null) continue;
            try { await t.WaitAsync(TimeSpan.FromSeconds(3)).ConfigureAwait(false); }
            catch (Exception ex) when (ex is OperationCanceledException or TimeoutException or WebSocketException or IOException) { }
        }
        ws?.Dispose();
        cts?.Dispose();
        _sendGate.Dispose();
    }
}
