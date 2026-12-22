using Microsoft.Data.Sqlite;
using Studio.Contracts;
using Studio.Contracts.Database;
using Studio.Contracts.Json;
using Studio.Contracts.Persistence;

namespace Studio.App.Persistence;

public sealed class AvatarBindingException : Exception
{
    public AvatarBindingException(string message, Exception? inner = null) : base(message, inner) { }
}

public sealed record SkuSyncItem(long ShopeeItemId, int PinIndex, string ProductName, long LivePriceVnd, VariantsStock Variants);

public sealed record CommentOutcome(
    GuardrailVerdict Verdict, string? SpokenReply, string? ChatReply, int? LatencyMs, long? MatchedSkuId);

public sealed record SkuAnalyticsRow(
    long? SkuId, int? PinIndex, string ProductName, int TotalComments, int P0Count, int P1Count, int BlockedCount, double? AvgLatencyMs);

/// <summary>
/// Truy cập SQLite (Studio.App là single-writer). Một kết nối duy nhất được tuần tự hoá bằng SemaphoreSlim
/// (SqliteConnection không an toàn đa luồng). Toàn bộ vòng đời kết nối được giải phóng trong <see cref="Dispose"/>.
/// </summary>
public sealed class StudioRepository : IDisposable, IAsyncDisposable
{
    private readonly SqliteConnection _conn;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private bool _disposed;

    public StudioRepository(SqliteConnection openConnection) => _conn = openConnection;

    public static StudioRepository Open(string path) => new(StudioDatabase.Open(path));
    public static StudioRepository OpenInMemory() => new(StudioDatabase.OpenInMemory());

    // ------------------------------------------------------------------ helpers
    private async Task<T> WithConnectionAsync<T>(Func<SqliteConnection, Task<T>> work, CancellationToken ct)
    {
        await _gate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            ObjectDisposedException.ThrowIf(_disposed, this);
            return await work(_conn).ConfigureAwait(false);
        }
        finally { _gate.Release(); }
    }

    private static SqliteCommand Cmd(SqliteConnection c, string sql, SqliteTransaction? tx = null, params (string, object?)[] p)
    {
        var cmd = c.CreateCommand();
        cmd.CommandText = sql;
        cmd.Transaction = tx;
        foreach (var (k, v) in p) cmd.Parameters.AddWithValue(k, v ?? DBNull.Value);
        return cmd;
    }

    private static async Task<List<T>> QueryAsync<T>(SqliteConnection c, SqliteTransaction? tx, string sql, Func<SqliteDataReader, T> map, CancellationToken ct,
        params (string, object?)[] p)
    {
        await using var cmd = Cmd(c, sql, tx, p);
        await using var r = await cmd.ExecuteReaderAsync(ct).ConfigureAwait(false);
        var list = new List<T>();
        while (await r.ReadAsync(ct).ConfigureAwait(false)) list.Add(map(r));
        return list;
    }

    // ------------------------------------------------------------------ shops
    public Task<long> CreateShopAsync(string shopName, string shopeeUid, string webviewDataDir, string? proxyUri = null, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c,
                "INSERT INTO shop_profiles(shop_name, shopee_uid, webview_data_dir, proxy_uri) VALUES($n,$u,$d,$p); SELECT last_insert_rowid();",
                null, ("$n", shopName), ("$u", shopeeUid), ("$d", webviewDataDir), ("$p", proxyUri));
            return Convert.ToInt64(await cmd.ExecuteScalarAsync(ct).ConfigureAwait(false));
        }, ct);

    public Task<ShopProfileRow?> GetShopByUidAsync(string shopeeUid, CancellationToken ct = default) =>
        WithConnectionAsync(async c => (await QueryAsync(c, null, "SELECT * FROM shop_profiles WHERE shopee_uid=$u", ShopProfileRow.From, ct, ("$u", shopeeUid))).FirstOrDefault(), ct);

    public Task<IReadOnlyList<ShopProfileRow>> ListShopsAsync(CancellationToken ct = default) =>
        WithConnectionAsync<IReadOnlyList<ShopProfileRow>>(async c =>
            await QueryAsync(c, null, "SELECT * FROM shop_profiles ORDER BY id", ShopProfileRow.From, ct).ConfigureAwait(false), ct);

    /// <summary>Xoá hồ sơ gian hàng cùng toàn bộ avatar/SKU/phiên live liên kết (ON DELETE CASCADE).</summary>
    public Task DeleteShopAsync(long shopId, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c, "DELETE FROM shop_profiles WHERE id=$id", null, ("$id", shopId));
            return await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }, ct);

    // ------------------------------------------------------------------ avatar (1-Shop-1-Unique-Avatar)
    /// <summary>
    /// Gắn gói avatar cho shop. Ném <see cref="AvatarBindingException"/> nếu:
    /// gói/khuôn mặt đã gắn cho shop KHÁC (Shared Avatar Penalty), hoặc shop đã có avatar khác (trừ khi allowReplace).
    /// Kiểm tra ở tầng C# TRƯỚC, đồng thời ràng buộc UNIQUE trong SQLite là lớp chặn cuối.
    /// </summary>
    public Task BindUniqueAvatarAsync(long shopId, string avatarId, string avpkgPath, EngineType engine, string? voiceRefWav,
        string faceHash, string manifestVersion = ContractVersions.Manifest, bool allowReplace = false, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            var fullPath = Path.GetFullPath(avpkgPath);
            await using var tx = (SqliteTransaction)await c.BeginTransactionAsync(ct).ConfigureAwait(false);
            try
            {
                await using (var shopCmd = Cmd(c, "SELECT count(*) FROM shop_profiles WHERE id=$s", tx, ("$s", shopId)))
                    if (Convert.ToInt64(await shopCmd.ExecuteScalarAsync(ct).ConfigureAwait(false)) == 0)
                        throw new AvatarBindingException($"shop_id {shopId} không tồn tại.");

                var clash = await QueryAsync(c, tx,
                    "SELECT * FROM avatars WHERE shop_id <> $s AND (face_hash = $h OR lower(avpkg_path) = lower($p) OR id = $i)",
                    AvatarRow.From, ct, ("$s", shopId), ("$h", faceHash), ("$p", fullPath), ("$i", avatarId));
                if (clash.Count > 0)
                    throw new AvatarBindingException(
                        $"Gói avatar '{avatarId}' (hoặc khuôn mặt/đường dẫn) đã được gắn cho shop_id {clash[0].ShopId}; " +
                        "1-Shop-1-Unique-Avatar cấm dùng chung.");

                var existing = await QueryAsync(c, tx, "SELECT * FROM avatars WHERE shop_id = $s", AvatarRow.From, ct, ("$s", shopId));
                if (existing.Count > 0)
                {
                    if (existing[0].Id != avatarId && !allowReplace)
                        throw new AvatarBindingException($"shop_id {shopId} đã có avatar '{existing[0].Id}'.");
                    await using var del = Cmd(c, "DELETE FROM avatars WHERE shop_id=$s", tx, ("$s", shopId));
                    await del.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
                }

                await using (var ins = Cmd(c,
                    "INSERT INTO avatars(id, shop_id, avpkg_path, engine_type, voice_ref_wav, face_hash, manifest_version) VALUES($i,$s,$p,$e,$v,$h,$m)",
                    tx, ("$i", avatarId), ("$s", shopId), ("$p", fullPath), ("$e", Wire.Of(engine)), ("$v", voiceRefWav), ("$h", faceHash), ("$m", manifestVersion)))
                    await ins.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
                await tx.CommitAsync(ct).ConfigureAwait(false);
                return 0;
            }
            catch (SqliteException ex)
            {
                await tx.RollbackAsync(CancellationToken.None).ConfigureAwait(false);
                throw new AvatarBindingException("SQLite từ chối việc gắn avatar: " + ex.Message, ex);
            }
            catch
            {
                await tx.RollbackAsync(CancellationToken.None).ConfigureAwait(false);
                throw;
            }
        }, ct);

    public Task<AvatarRow?> GetAvatarForShopAsync(long shopId, CancellationToken ct = default) =>
        WithConnectionAsync(async c => (await QueryAsync(c, null, "SELECT * FROM avatars WHERE shop_id=$s", AvatarRow.From, ct, ("$s", shopId))).FirstOrDefault(), ct);

    // ------------------------------------------------------------------ SKU (đồng bộ từ giỏ live)
    /// <summary>Upsert theo (shop_id, shopee_item_id); giữ nguyên alias/bảng size/B-Roll do seller cấu hình; SKU vắng mặt → is_active=0.</summary>
    public Task SyncCartAsync(long shopId, IReadOnlyList<SkuSyncItem> items, long nowMs, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var tx = (SqliteTransaction)await c.BeginTransactionAsync(ct).ConfigureAwait(false);
            try
            {
                foreach (var it in items)
                {
                    await using var up = Cmd(c, """
                        INSERT INTO products_sku(shop_id, pin_index, shopee_item_id, product_name, live_price, variants_stock_json, is_active, synced_at)
                        VALUES($s,$p,$i,$n,$pr,$v,1,$t)
                        ON CONFLICT(shop_id, shopee_item_id) DO UPDATE SET
                            pin_index=excluded.pin_index, product_name=excluded.product_name, live_price=excluded.live_price,
                            variants_stock_json=excluded.variants_stock_json, is_active=1, synced_at=excluded.synced_at
                        """, tx, ("$s", shopId), ("$p", it.PinIndex), ("$i", it.ShopeeItemId), ("$n", it.ProductName),
                        ("$pr", it.LivePriceVnd), ("$v", it.Variants.ToJson()), ("$t", nowMs));
                    await up.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
                }
                var ids = string.Join(",", items.Select(i => i.ShopeeItemId.ToString(System.Globalization.CultureInfo.InvariantCulture)));
                var deactivate = items.Count == 0
                    ? "UPDATE products_sku SET is_active=0 WHERE shop_id=$s"
                    : $"UPDATE products_sku SET is_active=0 WHERE shop_id=$s AND shopee_item_id NOT IN ({ids})";
                await using var off = Cmd(c, deactivate, tx, ("$s", shopId));
                await off.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
                await tx.CommitAsync(ct).ConfigureAwait(false);
                return 0;
            }
            catch
            {
                await tx.RollbackAsync(CancellationToken.None).ConfigureAwait(false);
                throw;
            }
        }, ct);

    public Task<IReadOnlyList<ProductSkuRow>> GetActiveSkusAsync(long shopId, CancellationToken ct = default) =>
        WithConnectionAsync<IReadOnlyList<ProductSkuRow>>(async c =>
            await QueryAsync(c, null, "SELECT * FROM products_sku WHERE shop_id=$s AND is_active=1 ORDER BY pin_index", ProductSkuRow.From, ct, ("$s", shopId)).ConfigureAwait(false), ct);

    public Task<ProductSkuRow?> GetSkuByPinAsync(long shopId, int pinIndex, CancellationToken ct = default) =>
        WithConnectionAsync(async c => (await QueryAsync(c, null,
            "SELECT * FROM products_sku WHERE shop_id=$s AND pin_index=$p AND is_active=1 ORDER BY synced_at DESC LIMIT 1",
            ProductSkuRow.From, ct, ("$s", shopId), ("$p", pinIndex))).FirstOrDefault(), ct);

    public Task SetSkuConfigAsync(long skuId, string? aliasesJson, string? sizeRulesJson, string? brollMapJson, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c, """
                UPDATE products_sku SET
                  aliases_json   = COALESCE($a, aliases_json),
                  size_rules_json = COALESCE($r, size_rules_json),
                  broll_map_json = COALESCE($b, broll_map_json)
                WHERE id=$i
                """, null, ("$a", aliasesJson), ("$r", sizeRulesJson), ("$b", brollMapJson), ("$i", skuId));
            return await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }, ct);

    /// <summary>Thêm hoặc cập nhật sản phẩm thủ công (dùng khi chưa đồng bộ giỏ Shopee hoặc chạy Dry-Run).</summary>
    public Task<long> UpsertManualSkuAsync(long shopId, int pinIndex, string productName, long livePriceVnd,
        VariantsStock variants, long nowMs, long? existingSkuId = null, string? aliasesJson = null, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            if (pinIndex < 1) throw new ArgumentOutOfRangeException(nameof(pinIndex));
            if (string.IsNullOrWhiteSpace(productName)) throw new ArgumentException("Tên sản phẩm không được trống.", nameof(productName));
            if (livePriceVnd < 0) throw new ArgumentOutOfRangeException(nameof(livePriceVnd));
            var vJson = variants.ToJson();
            var aJson = string.IsNullOrWhiteSpace(aliasesJson) ? "[]" : aliasesJson;
            if (existingSkuId is { } id)
            {
                await using var upd = Cmd(c, """
                    UPDATE products_sku
                    SET pin_index=$p, product_name=$n, live_price=$pr, variants_stock_json=$v, aliases_json=$a, is_active=1, synced_at=$t
                    WHERE id=$id AND shop_id=$s
                    """, null, ("$p", pinIndex), ("$n", productName.Trim()), ("$pr", livePriceVnd),
                    ("$v", vJson), ("$a", aJson), ("$t", nowMs), ("$id", id), ("$s", shopId));
                await upd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
                return id;
            }
            // ID âm tạm thời cho SKU thêm thủ công để không bao giờ đụng shopee_item_id dương từ Shopee thật.
            await using var minCmd = Cmd(c, "SELECT COALESCE(MIN(shopee_item_id), 0) FROM products_sku WHERE shop_id=$s", null, ("$s", shopId));
            var minExisting = Convert.ToInt64(await minCmd.ExecuteScalarAsync(ct).ConfigureAwait(false));
            var manualItemId = Math.Min(-1L, minExisting - 1L);
            await using var ins = Cmd(c, """
                INSERT INTO products_sku(shop_id, pin_index, shopee_item_id, product_name, aliases_json, live_price, variants_stock_json, is_active, synced_at)
                VALUES($s,$p,$i,$n,$a,$pr,$v,1,$t);
                SELECT last_insert_rowid();
                """, null, ("$s", shopId), ("$p", pinIndex), ("$i", manualItemId),
                ("$n", productName.Trim()), ("$a", aJson), ("$pr", livePriceVnd), ("$v", vJson), ("$t", nowMs));
            return Convert.ToInt64(await ins.ExecuteScalarAsync(ct).ConfigureAwait(false));
        }, ct);

    /// <summary>Xoá sản phẩm khỏi giỏ live (kèm các kịch bản con qua ON DELETE CASCADE).</summary>
    public Task DeleteSkuAsync(long skuId, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c, "DELETE FROM products_sku WHERE id=$i", null, ("$i", skuId));
            return await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }, ct);

    // ------------------------------------------------------------------ phiên live & nhật ký bình luận
    public Task<long> StartSessionAsync(long shopId, string? rtmpHost, long nowMs, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c,
                "INSERT INTO live_sessions(shop_id, rtmp_host, status, started_at) VALUES($s,$h,'LIVE',$t); SELECT last_insert_rowid();",
                null, ("$s", shopId), ("$h", rtmpHost), ("$t", nowMs));
            return Convert.ToInt64(await cmd.ExecuteScalarAsync(ct).ConfigureAwait(false));
        }, ct);

    public Task EndSessionAsync(long sessionId, SessionStatus status, string? reason, long nowMs, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c, "UPDATE live_sessions SET status=$st, ended_at=$t, end_reason=$r WHERE id=$i", null,
                ("$st", Wire.Of(status)), ("$t", nowMs), ("$r", reason), ("$i", sessionId));
            return await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }, ct);

    public Task<long> InsertCommentAsync(long sessionId, string traceId, string viewer, string rawText, PriorityTier tier,
        long createdAtMs, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c,
                "INSERT INTO comment_logs(session_id, trace_id, viewer_name, raw_text, priority_tier, created_at) VALUES($s,$t,$v,$r,$p,$c); SELECT last_insert_rowid();",
                null, ("$s", sessionId), ("$t", traceId), ("$v", viewer), ("$r", rawText), ("$p", Wire.Of(tier)), ("$c", createdAtMs));
            return Convert.ToInt64(await cmd.ExecuteScalarAsync(ct).ConfigureAwait(false));
        }, ct);

    public Task UpdateCommentOutcomeAsync(string traceId, CommentOutcome o, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c, """
                UPDATE comment_logs SET guardrail_verdict=$v, ai_spoken_reply=$s, ai_chat_reply=$c, latency_ms=$l, matched_sku_id=$k
                WHERE trace_id=$t
                """, null, ("$v", Wire.Of(o.Verdict)), ("$s", o.SpokenReply), ("$c", o.ChatReply), ("$l", o.LatencyMs),
                ("$k", o.MatchedSkuId), ("$t", traceId));
            return await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }, ct);

    public Task<IReadOnlyList<CommentLogRow>> GetCommentsAsync(long sessionId, CancellationToken ct = default) =>
        WithConnectionAsync<IReadOnlyList<CommentLogRow>>(async c =>
            await QueryAsync(c, null, "SELECT * FROM comment_logs WHERE session_id=$s ORDER BY id", CommentLogRow.From, ct, ("$s", sessionId)).ConfigureAwait(false), ct);

    // ------------------------------------------------------------------ kịch bản biến thể & thống kê
    public Task UpsertProductScriptAsync(long skuId, int variantNo, string scriptText, string? ttsTextNormalized = null,
        string? textSha256 = null, string? cachedPcmPath = null, int? pcmDurationMs = null, CancellationToken ct = default) =>
        WithConnectionAsync(async c =>
        {
            await using var cmd = Cmd(c, """
                INSERT INTO product_scripts(sku_id, variant_no, script_text, tts_text_normalized, text_sha256, cached_pcm_path, pcm_duration_ms)
                VALUES($k,$v,$s,$n,$h,$p,$d)
                ON CONFLICT(sku_id, variant_no) DO UPDATE SET
                    script_text=excluded.script_text, tts_text_normalized=excluded.tts_text_normalized,
                    text_sha256=excluded.text_sha256, cached_pcm_path=excluded.cached_pcm_path, pcm_duration_ms=excluded.pcm_duration_ms
                """, null, ("$k", skuId), ("$v", variantNo), ("$s", scriptText), ("$n", ttsTextNormalized),
                ("$h", textSha256), ("$p", cachedPcmPath), ("$d", pcmDurationMs));
            return await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }, ct);

    public Task<IReadOnlyList<ProductScriptRow>> GetScriptsForSkuAsync(long skuId, CancellationToken ct = default) =>
        WithConnectionAsync<IReadOnlyList<ProductScriptRow>>(async c =>
            await QueryAsync(c, null, "SELECT * FROM product_scripts WHERE sku_id=$k ORDER BY variant_no", ProductScriptRow.From, ct, ("$k", skuId)).ConfigureAwait(false), ct);

    /// <summary>Thống kê mật độ tương tác theo từng mã ghim (SRS §2.2).</summary>
    public Task<IReadOnlyList<SkuAnalyticsRow>> GetSkuAnalyticsAsync(long shopId, CancellationToken ct = default) =>
        WithConnectionAsync<IReadOnlyList<SkuAnalyticsRow>>(async c =>
        {
            const string sql = """
                SELECT p.id, p.pin_index, COALESCE(p.product_name, '(Chung / Không xác định)'),
                       COUNT(cl.id),
                       SUM(CASE WHEN cl.priority_tier = 'P0' THEN 1 ELSE 0 END),
                       SUM(CASE WHEN cl.priority_tier = 'P1' THEN 1 ELSE 0 END),
                       SUM(CASE WHEN cl.guardrail_verdict LIKE 'BLOCKED_%' THEN 1 ELSE 0 END),
                       AVG(cl.latency_ms)
                FROM comment_logs cl
                JOIN live_sessions ls ON ls.id = cl.session_id
                LEFT JOIN products_sku p ON p.id = cl.matched_sku_id
                WHERE ls.shop_id = $s
                GROUP BY p.id, p.pin_index, p.product_name
                ORDER BY COUNT(cl.id) DESC
                """;
            return await QueryAsync(c, null, sql, r => new SkuAnalyticsRow(
                r.IsDBNull(0) ? null : r.GetInt64(0),
                r.IsDBNull(1) ? null : (int)r.GetInt64(1),
                r.GetString(2),
                (int)r.GetInt64(3),
                (int)r.GetInt64(4),
                (int)r.GetInt64(5),
                (int)r.GetInt64(6),
                r.IsDBNull(7) ? null : r.GetDouble(7)), ct, ("$s", shopId)).ConfigureAwait(false);
        }, ct);

    // ------------------------------------------------------------------ cấu hình Guardrails / Filler
    public Task<IReadOnlyList<GuardrailKeywordRow>> GetGuardrailKeywordsAsync(CancellationToken ct = default) =>
        WithConnectionAsync<IReadOnlyList<GuardrailKeywordRow>>(async c =>
            await QueryAsync(c, null, "SELECT * FROM guardrail_keywords WHERE enabled=1", GuardrailKeywordRow.From, ct).ConfigureAwait(false), ct);

    public Task<IReadOnlyList<FillerTemplateRow>> GetFillerTemplatesAsync(CancellationToken ct = default) =>
        WithConnectionAsync<IReadOnlyList<FillerTemplateRow>>(async c =>
            await QueryAsync(c, null, "SELECT * FROM filler_templates WHERE enabled=1", FillerTemplateRow.From, ct).ConfigureAwait(false), ct);

    // ------------------------------------------------------------------ vòng đời
    public void Dispose()
    {
        if (_disposed) return;
        _gate.Wait();
        try { _disposed = true; _conn.Dispose(); }
        finally { _gate.Release(); _gate.Dispose(); }
    }

    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        await _gate.WaitAsync().ConfigureAwait(false);
        try { _disposed = true; await _conn.DisposeAsync().ConfigureAwait(false); }
        finally { _gate.Release(); _gate.Dispose(); }
    }
}
