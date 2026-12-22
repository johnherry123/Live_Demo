using System.Collections.Concurrent;
using System.Diagnostics;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using Studio.App.Persistence;
using Studio.App.Text;
using Studio.App.UI;
using Studio.Contracts;
using Studio.Contracts.Database;
using Studio.Contracts.Ipc;
using Studio.Contracts.Llm;

namespace Studio.App.Brain;

/// <summary>Dựng prompt người dùng: khối &lt;VERIFIED_SKU_CONTEXT&gt; (nguồn sự thật) + &lt;VIEWER_COMMENTS&gt; (dữ liệu KHÔNG tin cậy).</summary>
public static class SalesPromptBuilder
{
    public const int MaxCommentChars = 200;

    public static string LoadSystemPrompt(string? hostPersona = null)
    {
        var asm = typeof(SalesPromptBuilder).Assembly;
        using var s = asm.GetManifestResourceStream("prompts/sales_brain.system.v1.txt")
                      ?? throw new InvalidOperationException("Thiếu tài nguyên system prompt.");
        using var r = new StreamReader(s);
        var basePrompt = r.ReadToEnd();
        if (string.IsNullOrWhiteSpace(hostPersona)) return basePrompt;
        var cleanPersona = SalesCommentPersonaSanitize(hostPersona);
        return $"{basePrompt}\n\n<HOST_PERSONA>\n{cleanPersona}\n</HOST_PERSONA>";
    }

    private static string SalesCommentPersonaSanitize(string text)
    {
        var stripped = new string(text.Where(c => !char.IsControl(c) || c == ' ').ToArray()).Trim();
        return stripped.Length > 600 ? stripped[..600] : stripped;
    }

    // Encoder cho phép chữ Latin/tiếng Việt nguyên dạng nhưng LUÔN escape < > & ' thành \uXXXX
    // => bình luận/tên sản phẩm KHÔNG thể đóng thẻ </VIEWER_COMMENTS> hay mở thẻ giả.
    private static readonly JsonSerializerOptions Safe = new()
    {
        WriteIndented = false,
        TypeInfoResolver = new System.Text.Json.Serialization.Metadata.DefaultJsonTypeInfoResolver(),
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.Create(new System.Text.Encodings.Web.TextEncoderSettings(
            System.Text.Unicode.UnicodeRanges.BasicLatin, System.Text.Unicode.UnicodeRanges.Latin1Supplement,
            System.Text.Unicode.UnicodeRanges.LatinExtendedA, System.Text.Unicode.UnicodeRanges.LatinExtendedB,
            System.Text.Unicode.UnicodeRanges.LatinExtendedAdditional)),
    };

    public static string SanitizeComment(string text)
    {
        var cleaned = new string(text.Where(c => !char.IsControl(c) || c == ' ').ToArray()).Trim();
        return cleaned.Length > MaxCommentChars ? cleaned[..MaxCommentChars] : cleaned;
    }

    public static string BuildUserContent(TriageBatch batch, VerifiedSkuContext? ctx)
    {
        var comments = new JsonArray(batch.Comments.Select(c => (JsonNode)new JsonObject
        {
            ["viewer"] = c.ShortName,
            ["viewer_handle"] = "@" + c.ViewerName.TrimStart('@'),
            ["text"] = SanitizeComment(c.Text),
        }).ToArray());
        return
            $"<VERIFIED_SKU_CONTEXT>\n{BuildContextJson(batch, ctx)}\n</VERIFIED_SKU_CONTEXT>\n" +
            $"<VIEWER_COMMENTS>\n{comments.ToJsonString(Safe)}\n</VIEWER_COMMENTS>";
    }

    public static string BuildContextJson(TriageBatch batch, VerifiedSkuContext? ctx)
    {
        var root = new JsonObject
        {
            ["batch"] = new JsonObject
            {
                ["priority"] = Studio.Contracts.Json.Wire.Of(batch.Priority),
                ["intent"] = batch.Intent.ToString(),
                ["viewer_count"] = batch.ViewerNames.Count,
            },
        };
        if (ctx is null)
        {
            root["product"] = null;
            root["note"] = "Không xác định được sản phẩm khách hỏi; không được nêu giá hay tồn kho.";
            return root.ToJsonString(Safe);
        }

        root["product"] = new JsonObject
        {
            ["pin_index"] = ctx.PinIndex,
            ["name"] = ctx.ProductName,
            ["live_price_vnd"] = ctx.LivePriceVnd,
            ["has_size_chart"] = ctx.SizeRules is not null,
            ["variants"] = new JsonArray(ctx.Variants.Variants.Select(v => (JsonNode)new JsonObject
            {
                ["color"] = v.Color, ["size"] = v.Size, ["stock"] = v.Stock, ["price_vnd"] = v.PriceVnd,
            }).ToArray()),
            ["broll_keys"] = new JsonArray(ctx.Broll.Entries.Select(e => (JsonNode)new JsonObject
            {
                ["key"] = e.Key, ["color"] = e.Color,
            }).ToArray()),
        };
        if (ctx.SizeLookup is { } l)
        {
            root["size_lookup"] = new JsonObject
            {
                ["status"] = l.Status.ToString(),
                ["matched_size"] = l.MatchedSize,
                ["reason"] = l.Reason,
                ["belly_hint"] = l.BellyHint,
                ["requested_color"] = l.RequestedColor,
                ["requested_color_in_stock"] = l.RequestedColorInStockForMatchedSize,
                ["colors_in_stock_for_matched_size"] = new JsonArray(l.ColorsInStockForMatchedSize.Select(c => (JsonNode)JsonValue.Create(c)!).ToArray()),
                ["sold_out_colors_for_matched_size"] = new JsonArray(l.OutOfStockColorsForMatchedSize.Select(c => (JsonNode)JsonValue.Create(c)!).ToArray()),
                ["suggested_alternative_colors"] = new JsonArray(l.SuggestedAlternativeColors.Select(c => (JsonNode)JsonValue.Create(c)!).ToArray()),
            };
        }
        return root.ToJsonString(Safe);
    }
}

public sealed record BrainOutcome(
    string TraceId, GuardrailDecision Decision, EnqueueInterruptSpeechCommand? Command, int LatencyMs, VerifiedSkuContext? Context);

/// <summary>
/// SalesBrainService (Pha 4): lô bình luận → tra cứu xác định (SQLite) → LLM Structured Output →
/// Output Guardrails → lệnh IPC ENQUEUE_INTERRUPT_SPEECH + tin nhắn chat Shopee. KHÔNG BAO GIỜ phát câu chưa qua kiểm duyệt.
/// </summary>
public sealed class SalesBrainService
{
    private readonly StudioRepository _repo;
    private readonly ILlmClient _llm;
    private readonly SafetyGuardrailValidator _guard;
    private readonly IEngineCommandSink _engine;
    private readonly IShopeeChatSender _chat;
    private readonly TimeProvider _time;
    private readonly long _shopId;
    private readonly string _systemPrompt;
    private readonly ConcurrentDictionary<ViewerComment, Task<string>> _traceIds = new(ReferenceEqualityComparer.Instance);
    private long _sessionId;
    private int _seq;

    public int CurrentPinIndex { get; set; }
    public TimeSpan LlmTimeout { get; init; } = TimeSpan.FromSeconds(8);
    public string? HostPersona { get; set; }
    public IReadOnlyList<KeywordQaRule> KeywordQaRules { get; set; } = Array.Empty<KeywordQaRule>();
    public bool AutoChatReplyEnabled { get; set; } = true;

    public event Action<BrainOutcome>? Outcome;
    public event Action<Exception>? ChatSendFailed;

    public SalesBrainService(StudioRepository repo, ILlmClient llm, SafetyGuardrailValidator guard, IEngineCommandSink engine,
        IShopeeChatSender chat, long shopId, long sessionId, TimeProvider? time = null, string? systemPrompt = null)
    {
        _repo = repo; _llm = llm; _guard = guard; _engine = engine; _chat = chat;
        _shopId = shopId; _sessionId = sessionId;
        _time = time ?? TimeProvider.System;
        _systemPrompt = systemPrompt ?? SalesPromptBuilder.LoadSystemPrompt();
    }

    public void SetSession(long sessionId) => _sessionId = sessionId;

    /// <summary>Sinh trace_id dạng cmt_yyyyMMdd_NNNNN (khớp comment_logs.trace_id và IPC).</summary>
    private string NextTraceId() =>
        $"cmt_{_time.GetUtcNow():yyyyMMdd}_{Interlocked.Increment(ref _seq):D5}";

    /// <summary>Gắn vào <see cref="CommentTriageBatcher.Classified"/>: ghi nhật ký mọi bình luận (kể cả IGNORE/P2).</summary>
    public Task<string> RecordClassifiedAsync(ViewerComment comment, TriageResult result)
    {
        var traceId = NextTraceId();
        var task = Task.Run(async () =>
        {
            await _repo.InsertCommentAsync(_sessionId, traceId, comment.ViewerName, comment.Text, result.Priority,
                _time.GetUtcNow().ToUnixTimeMilliseconds()).ConfigureAwait(false);
            if (result.Priority is PriorityTier.Ignore)
                await _repo.UpdateCommentOutcomeAsync(traceId, new CommentOutcome(
                    result.IgnoreReason == IgnoreReason.PromptInjection ? GuardrailVerdict.BlockedInjection : GuardrailVerdict.BlockedBannedKeyword,
                    null, null, null, null)).ConfigureAwait(false);
            return traceId;
        });
        _traceIds[comment] = task;
        return task;
    }

    private async Task<string> TraceIdOfAsync(ViewerComment c) =>
        _traceIds.TryGetValue(c, out var t) ? await t.ConfigureAwait(false) : await RecordClassifiedAsync(c, new TriageResult(PriorityTier.P0, CommentIntent.Chitchat, IgnoreReason.None, CommentParser.Parse(c.Text))).ConfigureAwait(false);

    public async Task<BrainOutcome> HandleBatchAsync(TriageBatch batch, CancellationToken ct = default)
    {
        var sw = Stopwatch.StartNew();
        var traceIds = new List<string>();
        foreach (var c in batch.Comments) traceIds.Add(await TraceIdOfAsync(c).ConfigureAwait(false));
        var traceId = traceIds[0];

        var ctx = await BuildContextAsync(batch, ct).ConfigureAwait(false);

        if (TryMatchKeywordQa(batch, ctx) is { } qaReply)
        {
            var qaDecision = _guard.ValidateDecision(qaReply, ctx, batch.Comments);
            return await FinishAsync(batch, traceIds, qaDecision, ctx, sw, ct).ConfigureAwait(false);
        }

        SalesReply raw;
        try
        {
            using var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            cts.CancelAfter(LlmTimeout);
            var sysPrompt = string.IsNullOrWhiteSpace(HostPersona) ? _systemPrompt : SalesPromptBuilder.LoadSystemPrompt(HostPersona);
            var json = await _llm.GenerateJsonAsync(new LlmRequest(sysPrompt, SalesPromptBuilder.BuildUserContent(batch, ctx),
                SalesReplyLlmSchema.Json), cts.Token).ConfigureAwait(false);
            raw = SalesReply.Parse(json);
        }
        catch (Exception ex) when (ex is ContractViolationException or HttpRequestException or OperationCanceledException or InvalidOperationException)
        {
            if (ct.IsCancellationRequested) throw;
            // LLM lỗi/quá hạn/sai schema => câu fallback an toàn (không im lặng làm treo luồng live)
            raw = SafetyGuardrailValidator.BuildFallback(new SalesReply
            {
                Priority = batch.Priority, ShopeeChatReply = "", ShowSizeChart = false, SpokenTtsNormalized = "",
            }, batch.Comments);
            var failed = new GuardrailDecision(false, raw, new[] { new GuardrailFinding(GuardrailKind.SchemaViolation, "LLM: " + ex.GetType().Name) }, true);
            return await FinishAsync(batch, traceIds, failed, ctx, sw, ct).ConfigureAwait(false);
        }

        var decision = _guard.ValidateDecision(raw, ctx, batch.Comments);
        return await FinishAsync(batch, traceIds, decision, ctx, sw, ct).ConfigureAwait(false);
    }

    private SalesReply? TryMatchKeywordQa(TriageBatch batch, VerifiedSkuContext? ctx)
    {
        if (KeywordQaRules.Count == 0 || batch.Parsed.Any(p => p.HasBodyMeasurements) || ctx?.SizeLookup is not null)
            return null;
        foreach (var rule in KeywordQaRules.Where(r => r.Enabled && r.Replies.Count > 0))
        {
            var keys = rule.KeywordsCsv.Split(new[] { ',', ';', '\n', '\r' }, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
            var hit = keys.Any(rawKey =>
            {
                var foldedKey = VietnameseText.Fold(rawKey);
                return foldedKey.Length > 0 && batch.Parsed.Any(p => VietnameseText.ContainsPhrase(p.Folded, foldedKey) || p.Folded.Contains(foldedKey, StringComparison.Ordinal));
            });
            if (!hit) continue;
            var variants = rule.Replies.Where(x => !string.IsNullOrWhiteSpace(x)).ToList();
            if (variants.Count == 0) continue;
            var chosen = variants[Random.Shared.Next(variants.Count)].Trim();
            var viewerPrefix = batch.ViewerNames.Count > 0 ? "@" + batch.ViewerNames[0].TrimStart('@') + " " : "";
            var chat = (viewerPrefix + chosen).Trim();
            if (chat.Length > 140) chat = chat[..140];
            return new SalesReply
            {
                Priority = batch.Priority,
                FillerWavId = batch.Intent == CommentIntent.Policy ? Contracts.FillerWavId.Policy01 : null,
                ShopeeChatReply = chat,
                PinProductIndex = null,
                BrollAssetKey = null,
                ShowSizeChart = false,
                SpokenTtsNormalized = VietnameseSpeechNormalizer.NormalizeForTts(chosen),
            };
        }
        return null;
    }

    private async Task<BrainOutcome> FinishAsync(TriageBatch batch, List<string> traceIds, GuardrailDecision decision,
        VerifiedSkuContext? ctx, Stopwatch sw, CancellationToken ct)
    {
        var reply = decision.Reply;
        EnqueueInterruptSpeechCommand? command = null;

        if (reply.Priority != PriorityTier.Ignore && reply.SpokenTtsNormalized.Length > 0)
        {
            command = BuildCommand(batch, traceIds[0], reply, ctx);
            await _engine.SendAsync(command, ct).ConfigureAwait(false);
        }
        if (AutoChatReplyEnabled && reply.Priority != PriorityTier.Ignore && reply.ShopeeChatReply.Length > 0)
        {
            try
            {
                await _chat.SendChatAsync(reply.ShopeeChatReply, ct).ConfigureAwait(false);
            }
            catch (Exception ex) when (ex is InvalidOperationException or JsonException)
            {
                // Lỗi selector DOM (vd chưa mở tab live.shopee.vn/pc/live) không được phép làm rớt nhật ký DB & UI Outcome.
                ChatSendFailed?.Invoke(ex);
            }
        }

        var latency = (int)Math.Min(int.MaxValue, (_time.GetUtcNow() - batch.Comments.Min(c => c.ReceivedAt)).TotalMilliseconds);
        if (latency < 0) latency = (int)sw.ElapsedMilliseconds;
        var verdict = GuardrailMapping.ToVerdict(decision.PrimaryKind);
        foreach (var t in traceIds)
            await _repo.UpdateCommentOutcomeAsync(t, new CommentOutcome(verdict, reply.SpokenTtsNormalized, reply.ShopeeChatReply,
                latency, ctx?.SkuId), ct).ConfigureAwait(false);

        var outcome = new BrainOutcome(traceIds[0], decision, command, latency, ctx);
        Outcome?.Invoke(outcome);
        return outcome;
    }

    private EnqueueInterruptSpeechCommand BuildCommand(TriageBatch batch, string traceId, SalesReply reply, VerifiedSkuContext? ctx)
    {
        var broll = ctx?.Broll.Find(reply.BrollAssetKey);
        SizeChartTable? chart = null;
        if (reply.ShowSizeChart && ctx?.SizeRules?.Chart is { } c)
        {
            var matched = ctx.SizeLookup?.MatchedSize;
            var hi = matched is null ? (int?)null : c.Rows.FindIndex(r => r.Count > 0 && string.Equals(r[0], matched, StringComparison.OrdinalIgnoreCase));
            chart = new SizeChartTable
            {
                Title = c.Title, Headers = c.Headers, Rows = c.Rows, HighlightRowIndex = hi is >= 0 ? hi : null,
            };
        }
        var pin = reply.PinProductIndex;
        return new EnqueueInterruptSpeechCommand
        {
            TraceId = traceId,
            Priority = batch.Priority == PriorityTier.P0 ? InterruptPriority.P0 : InterruptPriority.P1,
            FillerWavId = reply.FillerWavId is { } f ? Studio.Contracts.Json.Wire.Of(f) : null,
            TtsTextNormalized = reply.SpokenTtsNormalized,
            AvatarState = pin is not null && reply.ShowSizeChart ? AvatarState.PointingCta : AvatarState.SpeakingNormal,
            SceneOverlay = new SceneOverlay
            {
                ActivePinIndex = pin,
                BrollMediaPath = broll?.MediaPath,
                ShowSizeChart = reply.ShowSizeChart && chart is not null,
                SizeChart = chart,
                PriceBadgeText = pin is not null && ctx is not null ? VietnameseText.FormatVnd(ctx.LivePriceVnd) : null,
                HighlightViewer = "@" + batch.Comments[0].ViewerName.TrimStart('@'),
            },
        };
    }

    // ------------------------------------------------------------------ bối cảnh xác thực
    public async Task<VerifiedSkuContext?> BuildContextAsync(TriageBatch batch, CancellationToken ct)
    {
        var skus = await _repo.GetActiveSkusAsync(_shopId, ct).ConfigureAwait(false);
        if (skus.Count == 0) return null;

        ProductSkuRow? sku = null;
        var pin = batch.Parsed.Select(p => p.PinIndex).FirstOrDefault(p => p is not null);
        if (pin is { } pinned) sku = skus.FirstOrDefault(s => s.PinIndex == pinned);
        if (sku is null)
            sku = skus.FirstOrDefault(s => s.Aliases.Concat(new[] { s.ProductName })
                .Any(a => batch.Parsed.Any(p => VietnameseText.ContainsPhrase(p.Folded, VietnameseText.Fold(a)))));
        sku ??= skus.FirstOrDefault(s => s.PinIndex == CurrentPinIndex);
        if (sku is null) return null;

        var variants = sku.VariantsStock;
        var rules = sku.SizeRules;
        var measured = batch.Parsed.FirstOrDefault(p => p.HasBodyMeasurements);
        var colorHit = batch.Parsed.Select(p => CommentParser.FindColor(p.Folded,
            variants.Variants.Select(v => v.Color).Where(c => !string.IsNullOrWhiteSpace(c))!)).FirstOrDefault(c => c is not null);

        SizeLookupResult? lookup = null;
        if (measured is not null || colorHit is not null || batch.Intent is CommentIntent.SizeAdvice or CommentIntent.StockCheck)
            lookup = DeterministicSizeLookup.Resolve(rules, variants, measured?.HeightCm, measured?.WeightKg, colorHit,
                batch.Parsed.Any(p => p.BellyHint));

        return new VerifiedSkuContext(sku.Id, sku.PinIndex, sku.ProductName, sku.LivePrice, variants, rules, sku.BrollMap, lookup,
            Array.Empty<long>());
    }
}
