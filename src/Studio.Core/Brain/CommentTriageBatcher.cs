using System.Collections.Concurrent;
using System.Text.RegularExpressions;
using Studio.App.Text;
using Studio.Contracts;

namespace Studio.App.Brain;

/// <summary>
/// Phân tầng ưu tiên P0/P1/P2/IGNORE và gom nhóm P1 (FR-S4.1):
///  • IGNORE: Prompt Injection / dẫn dụ ngoài sàn / rỗng — KHÔNG bao giờ tới LLM.
///  • P0: hỏi size (kèm số đo), mã hàng, tồn kho, giá → gọi LLM ngay (lô 1 người).
///  • P1: phí ship, voucher, chính sách → gom theo ý định trong cửa sổ 5–8 giây, 1 lần gọi LLM cho cả nhóm.
///  • P2: chitchat/icon → chỉ ghi log, không gọi LLM.
/// Đồng hồ dùng <see cref="TimeProvider"/> để kiểm thử xác định.
/// </summary>
public sealed partial class CommentTriageBatcher : IDisposable
{
    public static readonly TimeSpan DefaultP1Window = TimeSpan.FromSeconds(6);
    public const int MaxP1BatchSize = 12;

    private sealed class Window
    {
        public required CommentIntent Intent { get; init; }
        public List<ViewerComment> Comments { get; } = new();
        public List<ParsedComment> Parsed { get; } = new();
        public ITimer? Timer { get; set; }
    }

    private readonly SafetyGuardrailValidator _guard;
    private readonly Func<TriageBatch, Task> _onBatch;
    private readonly TimeProvider _time;
    private readonly TimeSpan _p1Window;
    private readonly object _gate = new();
    private readonly Dictionary<CommentIntent, Window> _open = new();
    private readonly ConcurrentQueue<Task> _inflight = new();
    private bool _disposed;

    /// <summary>Gọi cho mọi bình luận sau khi phân loại (kể cả IGNORE/P2) để ghi comment_logs.</summary>
    public event Action<ViewerComment, TriageResult>? Classified;
    public event Action<Exception>? HandlerFailed;

    public int LlmBatchCount { get; private set; }

    public CommentTriageBatcher(SafetyGuardrailValidator guard, Func<TriageBatch, Task> onBatch,
        TimeProvider? time = null, TimeSpan? p1Window = null)
    {
        var window = p1Window ?? DefaultP1Window;
        if (window < TimeSpan.FromSeconds(1) || window > TimeSpan.FromSeconds(15))
            throw new ArgumentOutOfRangeException(nameof(p1Window), "Cửa sổ gom P1 phải trong [1s, 15s] (SRS: 5–8s).");
        _guard = guard;
        _onBatch = onBatch;
        _time = time ?? TimeProvider.System;
        _p1Window = window;
    }

    // ------------------------------------------------------------------ phân loại thuần tuý
    [GeneratedRegex(@"\b(size|sai|mac vua|mac duoc|mac size|vua khong|vua ko|co vua)\b", RegexOptions.CultureInvariant)]
    private static partial Regex SizeWords();
    [GeneratedRegex(@"\b(con hang|het hang|het chua|con khong|con ko|con k |con size|con mau|con mau nao|ton kho|con bao nhieu|con may)\b", RegexOptions.CultureInvariant)]
    private static partial Regex StockWords();
    [GeneratedRegex(@"(freeship|free ship|phi ship|phi van chuyen|\bship\b|giao hang|van chuyen|bao lau nhan|cod\b|nhan hang)", RegexOptions.CultureInvariant)]
    private static partial Regex ShippingWords();
    [GeneratedRegex(@"(voucher|ma giam gia|giam gia|khuyen mai|\bcode\b|\bsale\b|uu dai|giam them)", RegexOptions.CultureInvariant)]
    private static partial Regex VoucherWords();
    [GeneratedRegex(@"(doi tra|bao hanh|hoan tien|chinh hang|hang that|hang gia|co that khong|cam ket)", RegexOptions.CultureInvariant)]
    private static partial Regex PolicyWords();
    [GeneratedRegex(@"(\bgia\b|bao nhieu tien|nhieu tien|\bbn\b|gia sao|bao nhieu\b)", RegexOptions.CultureInvariant)]
    private static partial Regex PriceWords();
    [GeneratedRegex(@"\b(ma nao|ma may|ma bao nhieu|len ma|len cho|cho xem ma|xem ma)\b", RegexOptions.CultureInvariant)]
    private static partial Regex CodeWords();

    public TriageResult Classify(ViewerComment comment)
    {
        var parsed = CommentParser.Parse(comment.Text);
        var scan = _guard.ScanInput(comment.Text);
        if (!scan.IsClean)
            return new TriageResult(PriorityTier.Ignore, CommentIntent.Ignored, scan.Reason, parsed);

        var f = parsed.Folded;
        CommentIntent intent;
        if (parsed.HasBodyMeasurements || SizeWords().IsMatch(f)) intent = CommentIntent.SizeAdvice;
        else if (StockWords().IsMatch(f)) intent = CommentIntent.StockCheck;
        else if (ShippingWords().IsMatch(f)) intent = CommentIntent.Shipping;
        else if (VoucherWords().IsMatch(f)) intent = CommentIntent.Voucher;
        else if (PolicyWords().IsMatch(f)) intent = CommentIntent.Policy;
        else if (PriceWords().IsMatch(f)) intent = CommentIntent.PriceCheck;
        else if (parsed.PinIndex is not null || CodeWords().IsMatch(f)) intent = CommentIntent.ProductCode;
        else intent = CommentIntent.Chitchat;

        var priority = intent switch
        {
            CommentIntent.SizeAdvice or CommentIntent.StockCheck or CommentIntent.PriceCheck or CommentIntent.ProductCode => PriorityTier.P0,
            CommentIntent.Shipping or CommentIntent.Voucher or CommentIntent.Policy => PriorityTier.P1,
            _ => PriorityTier.P2,
        };
        return new TriageResult(priority, intent, IgnoreReason.None, parsed);
    }

    // ------------------------------------------------------------------ định tuyến + gom nhóm
    public TriageResult Submit(ViewerComment comment)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        var result = Classify(comment);
        Classified?.Invoke(comment, result);

        switch (result.Priority)
        {
            case PriorityTier.P0:
                Dispatch(new TriageBatch(PriorityTier.P0, result.Intent, new[] { comment }, new[] { result.Parsed }));
                break;
            case PriorityTier.P1:
                AddToWindow(comment, result);
                break;
        }
        return result;
    }

    private void AddToWindow(ViewerComment comment, TriageResult result)
    {
        TriageBatch? full = null;
        lock (_gate)
        {
            if (!_open.TryGetValue(result.Intent, out var w))
            {
                w = new Window { Intent = result.Intent };
                _open[result.Intent] = w;
                var intent = result.Intent;
                w.Timer = _time.CreateTimer(_ => FlushIntent(intent), null, _p1Window, Timeout.InfiniteTimeSpan);
            }
            // cùng một khách spam cùng câu trong cửa sổ → chỉ tính một lần
            if (w.Comments.Any(c => c.ViewerName == comment.ViewerName && VietnameseText.Fold(c.Text) == result.Parsed.Folded)) return;
            w.Comments.Add(comment);
            w.Parsed.Add(result.Parsed);
            if (w.Comments.Count >= MaxP1BatchSize)
            {
                _open.Remove(result.Intent);
                w.Timer?.Dispose();
                full = ToBatch(w);
            }
        }
        if (full is not null) Dispatch(full);
    }

    private void FlushIntent(CommentIntent intent)
    {
        TriageBatch? batch = null;
        lock (_gate)
        {
            if (_open.Remove(intent, out var w))
            {
                w.Timer?.Dispose();
                batch = ToBatch(w);
            }
        }
        if (batch is not null) Dispatch(batch);
    }

    private static TriageBatch ToBatch(Window w) =>
        new(PriorityTier.P1, w.Intent, w.Comments.ToArray(), w.Parsed.ToArray());

    /// <summary>Đẩy ngay mọi cửa sổ P1 còn mở (khi tắt phiên live).</summary>
    public void FlushAll()
    {
        CommentIntent[] intents;
        lock (_gate) intents = _open.Keys.ToArray();
        foreach (var i in intents) FlushIntent(i);
    }

    private void Dispatch(TriageBatch batch)
    {
        lock (_gate) LlmBatchCount++;
        var task = Task.Run(async () =>
        {
            try { await _onBatch(batch).ConfigureAwait(false); }
            catch (Exception ex) { HandlerFailed?.Invoke(ex); }
        });
        _inflight.Enqueue(task);
    }

    /// <summary>Chờ mọi lô đang xử lý (dùng khi tắt ứng dụng và trong kiểm thử).</summary>
    public async Task DrainAsync()
    {
        while (_inflight.TryDequeue(out var t)) await t.ConfigureAwait(false);
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        lock (_gate)
        {
            foreach (var w in _open.Values) w.Timer?.Dispose();
            _open.Clear();
        }
    }
}
