using Studio.App.Brain;
using Studio.App.Cdp;
using Studio.App.Ipc;
using Studio.App.Persistence;
using Studio.Contracts;
using Studio.Contracts.Database;
using Studio.Contracts.Ipc;

namespace Studio.App;

/// <summary>
/// Điều phối một phòng live (Process A): Shopee CDP → bình luận → phân tầng/gom nhóm → SalesBrain → Engine (IPC),
/// đồng bộ giỏ hàng vào SQLite và tự ghim sản phẩm theo mã Engine đang nói.
/// </summary>
public sealed class LiveRoomCoordinator : IAsyncDisposable
{
    private readonly StudioRepository _repo;
    private readonly EngineWebSocketHub _hub;
    private readonly ShopeeCdpBridge _bridge;
    private readonly SalesBrainService _brain;
    private readonly CommentTriageBatcher _batcher;
    private readonly long _shopId;
    private readonly TimeProvider _time;
    private Action<Exception>? _batchErrHandler;
    private Action<Exception>? _bridgeErrHandler;
    private int _lastPinned;
    private bool _wired;

    public bool CaptureCommentsEnabled { get; set; } = true;
    public bool AutoPinEnabled { get; set; } = true;

    public event Action<ViewerComment, TriageResult>? CommentClassified;
    public event Action<Exception>? Error;

    public LiveRoomCoordinator(StudioRepository repo, EngineWebSocketHub hub, ShopeeCdpBridge bridge, SalesBrainService brain,
        CommentTriageBatcher batcher, long shopId, TimeProvider? time = null)
    {
        _repo = repo; _hub = hub; _bridge = bridge; _brain = brain; _batcher = batcher; _shopId = shopId;
        _time = time ?? TimeProvider.System;
    }

    public void Wire()
    {
        if (_wired) return;
        _wired = true;
        _batchErrHandler = ex => Error?.Invoke(ex);
        _bridgeErrHandler = ex => Error?.Invoke(ex);
        _bridge.CommentReceived += OnComment;
        _bridge.CartSynced += OnCart;
        _hub.SpeechProgress += OnSpeechProgress;
        _batcher.Classified += OnClassified;
        _batcher.HandlerFailed += _batchErrHandler;
        _bridge.Error += _bridgeErrHandler;
    }

    private void OnClassified(ViewerComment c, TriageResult r)
    {
        CommentClassified?.Invoke(c, r);
        _ = ReportAsync(() => _brain.RecordClassifiedAsync(c, r));
    }

    private void OnComment(ShopeeComment c)
    {
        if (!CaptureCommentsEnabled) return;
        _batcher.Submit(new ViewerComment(c.ViewerName, c.Text, _time.GetUtcNow(), c.ExternalId));
    }

    /// <summary>Nạp trực tiếp một bình luận thử nghiệm vào luồng Triage → SalesBrain → Engine (dùng khi Test/Dry-Run).</summary>
    public TriageResult SubmitComment(string viewerName, string text, string? externalId = null) =>
        _batcher.Submit(new ViewerComment(string.IsNullOrWhiteSpace(viewerName) ? "viewer" : viewerName.Trim(), text, _time.GetUtcNow(), externalId));

    private void OnCart(IReadOnlyList<ShopeeCartItem> items) => _ = ReportAsync(async () =>
    {
        var sync = items.Select(i => new SkuSyncItem(i.ItemId, i.PinIndex, i.Name, i.PriceVnd, new VariantsStock
        {
            SyncedAtMs = _time.GetUtcNow().ToUnixTimeMilliseconds(),
            Variants = i.Variants.ToList(),
        })).ToList();
        await _repo.SyncCartAsync(_shopId, sync, _time.GetUtcNow().ToUnixTimeMilliseconds()).ConfigureAwait(false);
        return 0;
    });

    /// <summary>Engine báo đang nói mã nào → ghim đúng sản phẩm đó (qua throttle của bridge) và cập nhật bối cảnh cho LLM.</summary>
    private void OnSpeechProgress(SpeechProgressEvent e)
    {
        if (e.Phase != SpeechPhase.Started || e.PinIndex is not { } pin) return;
        _brain.CurrentPinIndex = pin;
        if (!AutoPinEnabled || pin == _lastPinned) return;
        _lastPinned = pin;
        _ = ReportAsync(async () => { await _bridge.PinProductAsync(pin).ConfigureAwait(false); return 0; });
    }

    private async Task ReportAsync<T>(Func<Task<T>> work)
    {
        try { await work().ConfigureAwait(false); }
        catch (Exception ex) when (ex is InvalidOperationException or IOException or Microsoft.Data.Sqlite.SqliteException or HttpRequestException)
        {
            Error?.Invoke(ex);
        }
    }

    // ------------------------------------------------------------------ điều khiển Engine
    public async Task LoadAvatarAsync(AvatarRow avatar, string shopeeUid, CancellationToken ct = default) =>
        await _hub.SendAndWaitAckAsync(new LoadAvatarCommand
        {
            AvpkgPath = avatar.AvpkgPath, Engine = avatar.EngineType, ExpectedBoundShopId = shopeeUid,
        }, ct, TimeSpan.FromSeconds(60)).ConfigureAwait(false);

    /// <summary>Nạp sẵn các câu đệm Filler từ SQLite lên RAM Engine để ngắt P0/P1 không trễ (SRS Phụ lục C).</summary>
    public async Task<int> PrecacheFillersAsync(CancellationToken ct = default)
    {
        var templates = await _repo.GetFillerTemplatesAsync(ct).ConfigureAwait(false);
        if (templates.Count == 0) return 0;
        var items = templates.Take(500).Select(t => new PrecacheItem
        {
            Kind = PrecacheKind.Filler,
            RefId = t.Id,
            TextNormalized = t.Text,
        }).ToList();
        await _hub.SendAndWaitAckAsync(new PrecacheAudioCommand
        {
            CacheDir = "pcm_cache",
            Overwrite = false,
            Items = items,
        }, ct, TimeSpan.FromSeconds(30)).ConfigureAwait(false);
        return items.Count;
    }

    /// <summary>Gửi kịch bản nền của một sản phẩm (câu 3–5 giây) cho BaseScriptQueue.</summary>
    public async Task SetBaseScriptAsync(int pinIndex, IReadOnlyList<string> sentences, bool loop = true, CancellationToken ct = default)
    {
        var list = sentences.Select((s, i) => new BaseSentence
        {
            SentenceId = $"pin{pinIndex}_s{i + 1}", TextNormalized = s,
            EstDurationMs = Math.Clamp(s.Length * 70, 1500, 12000),
        }).ToList();
        await _hub.SendAndWaitAckAsync(new SetBaseScriptCommand
        {
            PinIndex = pinIndex, Loop = loop, ReplaceExisting = true, Sentences = list,
        }, ct).ConfigureAwait(false);
    }

    /// <summary>Đọc kịch bản từ SQLite và xoay vòng biến thể chống lặp (variant_no 0..4, SRS §1.2).</summary>
    public async Task<int?> RotateBaseScriptVariantAsync(long skuId, int pinIndex, int variantIndex, bool loop = true,
        CancellationToken ct = default)
    {
        var scripts = await _repo.GetScriptsForSkuAsync(skuId, ct).ConfigureAwait(false);
        if (scripts.Count == 0) return null;
        var chosen = scripts[Math.Abs(variantIndex) % scripts.Count];
        var parts = SplitSentences(chosen.TtsTextNormalized ?? chosen.ScriptText);
        var list = parts.Select((s, i) => new BaseSentence
        {
            SentenceId = $"pin{pinIndex}_v{chosen.VariantNo}_s{i + 1}",
            TextNormalized = s,
            PcmPath = parts.Count == 1 ? chosen.CachedPcmPath : null,
            EstDurationMs = Math.Clamp(s.Length * 70, 1500, 12000),
        }).ToList();
        await _hub.SendAndWaitAckAsync(new SetBaseScriptCommand
        {
            PinIndex = pinIndex, Loop = loop, ReplaceExisting = true, Sentences = list,
        }, ct).ConfigureAwait(false);
        return chosen.VariantNo;
    }

    private static IReadOnlyList<string> SplitSentences(string text)
    {
        var parts = text.Split(new[] { '\n', '.', '!', '?' }, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Where(s => s.Length > 0).ToList();
        return parts.Count > 0 ? parts : new List<string> { text.Trim() };
    }

    public Task StartBroadcastAsync(StreamCredentials creds, string? bgmPath, CancellationToken ct = default) =>
        _hub.SendAndWaitAckAsync(new StartBroadcastCommand
        {
            RtmpUrl = creds.RtmpUrl, StreamKey = creds.StreamKey, Video = VideoSettings.Default, Audio = AudioSettings.Default,
            Bgm = new BgmSettings { Path = bgmPath, GainDb = -26 }, Reconnect = ReconnectPolicy.Default,
        }, ct, TimeSpan.FromSeconds(20));

    public Task StopBroadcastAsync(string reason = "user_requested", CancellationToken ct = default) =>
        _hub.SendAndWaitAckAsync(new StopBroadcastCommand { Reason = reason }, ct, TimeSpan.FromSeconds(20));

    /// <summary>Director Whisper (FR-S4.3): nhắc bài thầm cho AI nói ngay ở ranh giới câu kế tiếp.</summary>
    public Task DirectorWhisperAsync(string text, SceneOverlay? overlay = null, CancellationToken ct = default) =>
        _hub.SendAndWaitAckAsync(new DirectorWhisperCommand
        {
            TraceId = $"whp_{_time.GetUtcNow():yyyyMMddHHmmssfff}",
            TtsTextNormalized = text,
            SceneOverlay = overlay,
        }, ct);

    /// <summary>Giữ Mic người thật điều khiển trực tiếp khẩu hình Avatar (FR-S4.3).</summary>
    public Task SetMicTakeoverAsync(bool enabled, string? inputDeviceId = null, CancellationToken ct = default) =>
        _hub.SendAndWaitAckAsync(new MicTakeoverCommand { Enabled = enabled, InputDeviceId = inputDeviceId }, ct);

    public Task SetBgmAsync(string? path, double gainDb = -26, CancellationToken ct = default) =>
        _hub.SendAndWaitAckAsync(new SetBgmCommand { Path = path, GainDb = gainDb }, ct);

    public Task UpdateSceneAsync(SceneOverlay overlay, CancellationToken ct = default) =>
        _hub.SendAndWaitAckAsync(new UpdateSceneCommand { SceneOverlay = overlay }, ct);

    public Task ShutdownEngineAsync(int graceMs = 3000, CancellationToken ct = default) =>
        _hub.SendAndWaitAckAsync(new ShutdownCommand { GraceMs = graceMs }, ct, TimeSpan.FromSeconds(10));

    public async ValueTask DisposeAsync()
    {
        if (_wired)
        {
            _bridge.CommentReceived -= OnComment;
            _bridge.CartSynced -= OnCart;
            _hub.SpeechProgress -= OnSpeechProgress;
            _batcher.Classified -= OnClassified;
            if (_batchErrHandler is not null) _batcher.HandlerFailed -= _batchErrHandler;
            if (_bridgeErrHandler is not null) _bridge.Error -= _bridgeErrHandler;
            _wired = false;
        }
        _batcher.FlushAll();
        await _batcher.DrainAsync().ConfigureAwait(false);
    }
}
