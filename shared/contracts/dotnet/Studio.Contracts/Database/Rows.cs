using Microsoft.Data.Sqlite;
using Studio.Contracts.Json;

namespace Studio.Contracts.Database;

// Bản ánh xạ 1-1 các bảng SQLite (migration 0001/0002). Thời gian = epoch ms (UTC), tiền = VND (long).
// Python Engine KHÔNG truy cập DB (Studio.App là single-writer) nên không có bản Python của các row này.

public sealed record ShopProfileRow(
    long Id, string ShopName, string ShopeeUid, string WebviewDataDir, string? ProxyUri,
    ShopStatus Status, long CreatedAt, long UpdatedAt)
{
    public static ShopProfileRow From(SqliteDataReader r) => new(
        r.Int64("id"), r.Str("shop_name"), r.Str("shopee_uid"), r.Str("webview_data_dir"), r.StrOrNull("proxy_uri"),
        Wire.Parse<ShopStatus>(r.Str("status")), r.Int64("created_at"), r.Int64("updated_at"));
}

public sealed record AvatarRow(
    string Id, long ShopId, string AvpkgPath, EngineType EngineType, string? VoiceRefWav,
    string FaceHash, string ManifestVersion, long CreatedAt)
{
    public static AvatarRow From(SqliteDataReader r) => new(
        r.Str("id"), r.Int64("shop_id"), r.Str("avpkg_path"), Wire.Parse<EngineType>(r.Str("engine_type")),
        r.StrOrNull("voice_ref_wav"), r.Str("face_hash"), r.Str("manifest_version"), r.Int64("created_at"));
}

public sealed record ProductSkuRow(
    long Id, long ShopId, int PinIndex, long ShopeeItemId, string ProductName, string AliasesJson, long LivePrice,
    string VariantsStockJson, string? SizeRulesJson, string BrollMapJson, bool IsActive, long? SyncedAt,
    long CreatedAt, long UpdatedAt)
{
    public static ProductSkuRow From(SqliteDataReader r) => new(
        r.Int64("id"), r.Int64("shop_id"), (int)r.Int64("pin_index"), r.Int64("shopee_item_id"), r.Str("product_name"),
        r.Str("aliases_json"), r.Int64("live_price"), r.Str("variants_stock_json"), r.StrOrNull("size_rules_json"),
        r.Str("broll_map_json"), r.Int64("is_active") == 1, r.Int64OrNull("synced_at"),
        r.Int64("created_at"), r.Int64("updated_at"));

    public List<string> Aliases => AliasesColumn.Parse(AliasesJson);
    public VariantsStock VariantsStock => VariantsStock.Parse(VariantsStockJson);
    public SizeRules? SizeRules => SizeRulesJson is null ? null : SizeRules.Parse(SizeRulesJson);
    public BrollMap BrollMap => BrollMap.Parse(BrollMapJson);
}

public sealed record ProductScriptRow(
    long Id, long SkuId, int VariantNo, string ScriptText, string? TtsTextNormalized, string? TextSha256,
    string? CachedPcmPath, int? PcmDurationMs, long CreatedAt, long UpdatedAt)
{
    public static ProductScriptRow From(SqliteDataReader r) => new(
        r.Int64("id"), r.Int64("sku_id"), (int)r.Int64("variant_no"), r.Str("script_text"),
        r.StrOrNull("tts_text_normalized"), r.StrOrNull("text_sha256"), r.StrOrNull("cached_pcm_path"),
        (int?)r.Int64OrNull("pcm_duration_ms"), r.Int64("created_at"), r.Int64("updated_at"));
}

public sealed record LiveSessionRow(
    long Id, long ShopId, string? ShopeeSessionId, string? RtmpHost, SessionStatus Status,
    long? StartedAt, long? EndedAt, string? EndReason, long CreatedAt)
{
    public static LiveSessionRow From(SqliteDataReader r) => new(
        r.Int64("id"), r.Int64("shop_id"), r.StrOrNull("shopee_session_id"), r.StrOrNull("rtmp_host"),
        Wire.Parse<SessionStatus>(r.Str("status")), r.Int64OrNull("started_at"), r.Int64OrNull("ended_at"),
        r.StrOrNull("end_reason"), r.Int64("created_at"));
}

public sealed record CommentLogRow(
    long Id, long SessionId, string TraceId, string ViewerName, string RawText, PriorityTier PriorityTier,
    long? MatchedSkuId, GuardrailVerdict GuardrailVerdict, string? AiSpokenReply, string? AiChatReply,
    int? LatencyMs, long CreatedAt)
{
    public static CommentLogRow From(SqliteDataReader r) => new(
        r.Int64("id"), r.Int64("session_id"), r.Str("trace_id"), r.Str("viewer_name"), r.Str("raw_text"),
        Wire.Parse<PriorityTier>(r.Str("priority_tier")), r.Int64OrNull("matched_sku_id"),
        Wire.Parse<GuardrailVerdict>(r.Str("guardrail_verdict")), r.StrOrNull("ai_spoken_reply"),
        r.StrOrNull("ai_chat_reply"), (int?)r.Int64OrNull("latency_ms"), r.Int64("created_at"));
}

public sealed record FillerTemplateRow(string Id, FillerCategory Category, string Text, bool Enabled)
{
    public static FillerTemplateRow From(SqliteDataReader r) => new(
        r.Str("id"), Wire.Parse<FillerCategory>(r.Str("category")), r.Str("text"), r.Int64("enabled") == 1);
}

public sealed record FillerAudioRow(
    long Id, long ShopId, string FillerId, string WavPath, int DurationMs, string VoiceHash, long CreatedAt)
{
    public static FillerAudioRow From(SqliteDataReader r) => new(
        r.Int64("id"), r.Int64("shop_id"), r.Str("filler_id"), r.Str("wav_path"), (int)r.Int64("duration_ms"),
        r.Str("voice_hash"), r.Int64("created_at"));
}

public sealed record GuardrailKeywordRow(
    long Id, string Term, KeywordCategory Category, KeywordMatchType MatchType, KeywordAppliesTo AppliesTo, bool Enabled)
{
    public static GuardrailKeywordRow From(SqliteDataReader r) => new(
        r.Int64("id"), r.Str("term"), Wire.Parse<KeywordCategory>(r.Str("category")),
        Wire.Parse<KeywordMatchType>(r.Str("match_type")), Wire.Parse<KeywordAppliesTo>(r.Str("applies_to")),
        r.Int64("enabled") == 1);
}

internal static class ReaderExtensions
{
    public static string Str(this SqliteDataReader r, string col) => r.GetString(r.GetOrdinal(col));

    public static string? StrOrNull(this SqliteDataReader r, string col)
    {
        var i = r.GetOrdinal(col);
        return r.IsDBNull(i) ? null : r.GetString(i);
    }

    public static long Int64(this SqliteDataReader r, string col) => r.GetInt64(r.GetOrdinal(col));

    public static long? Int64OrNull(this SqliteDataReader r, string col)
    {
        var i = r.GetOrdinal(col);
        return r.IsDBNull(i) ? null : r.GetInt64(i);
    }
}
