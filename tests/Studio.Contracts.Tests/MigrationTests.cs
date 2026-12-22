using Microsoft.Data.Sqlite;
using Studio.Contracts.Database;
using Studio.Contracts.Persistence;
using Xunit;

namespace Studio.Contracts.Tests;

public class MigrationTests
{
    private static SqliteConnection NewDb() => StudioDatabase.OpenInMemory();

    private static long Scalar(SqliteConnection c, string sql, params (string, object?)[] p)
    {
        using var cmd = c.CreateCommand();
        cmd.CommandText = sql;
        foreach (var (k, v) in p) cmd.Parameters.AddWithValue(k, v ?? DBNull.Value);
        return Convert.ToInt64(cmd.ExecuteScalar());
    }

    private static void Run(SqliteConnection c, string sql, params (string, object?)[] p) => Scalar(c, sql, p);

    private static long AddShop(SqliteConnection c, string uid = "shopee_vn_882910", string dir = "profiles/882910")
    {
        Run(c, "INSERT INTO shop_profiles(shop_name, shopee_uid, webview_data_dir) VALUES('Shop 1', $u, $d)", ("$u", uid), ("$d", dir));
        return Scalar(c, "SELECT last_insert_rowid()");
    }

    [Fact]
    public void Embedded_migrations_apply_in_order_and_are_idempotent()
    {
        using var db = NewDb();
        Assert.Equal(3, Scalar(db, "SELECT MAX(version) FROM schema_migrations"));
        Assert.Empty(SqliteMigrator.Migrate(db));
        foreach (var t in new[] { "shop_profiles", "avatars", "products_sku", "product_scripts", "comment_logs",
                                  "live_sessions", "filler_templates", "filler_audios", "guardrail_keywords" })
            Assert.Equal(1, Scalar(db, "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=$n", ("$n", t)));
    }

    [Fact]
    public void Embedded_and_directory_loaders_agree_on_checksums()
    {
        var dir = Path.Combine(TestEnv.ContractsRoot, "sqlite", "migrations");
        var a = SqliteMigrator.LoadEmbedded();
        var b = SqliteMigrator.LoadFromDirectory(dir);
        Assert.Equal(b.Select(x => (x.Version, x.Name, x.Checksum)), a.Select(x => (x.Version, x.Name, x.Checksum)));
    }

    [Fact]
    public void Checksum_ignores_line_endings()
    {
        Assert.Equal(SqliteMigrator.ComputeChecksum("a\nb\n"), SqliteMigrator.ComputeChecksum("a\r\nb\r\n"));
    }

    [Fact]
    public void Modified_applied_migration_is_detected()
    {
        using var db = NewDb();
        var tampered = SqliteMigrator.LoadEmbedded()
            .Select(s => s with { Checksum = SqliteMigrator.ComputeChecksum(s.Sql + "\n-- hack") }).ToList();
        var ex = Assert.Throws<MigrationException>(() => SqliteMigrator.Migrate(db, tampered));
        Assert.Contains("đã bị sửa", ex.Message);
    }

    [Fact]
    public void Database_newer_than_code_is_rejected()
    {
        using var db = NewDb();
        Run(db, "INSERT INTO schema_migrations VALUES (99,'future','x',0)");
        Assert.Throws<MigrationException>(() => SqliteMigrator.Migrate(db));
    }

    [Fact]
    public void Failed_migration_rolls_back_completely()
    {
        using var db = StudioDatabase.OpenInMemory(migrate: false);
        const string sql = "CREATE TABLE ok(x); INSERT INTO nope VALUES(1);";
        var bad = new[] { new MigrationScript(1, "bad", sql, SqliteMigrator.ComputeChecksum(sql)) };
        Assert.Throws<MigrationException>(() => SqliteMigrator.Migrate(db, bad));
        Assert.Equal(0, Scalar(db, "SELECT count(*) FROM sqlite_master WHERE name='ok'"));
        Assert.Equal(0, Scalar(db, "SELECT count(*) FROM schema_migrations"));
    }

    [Fact]
    public void Seeds_are_present()
    {
        using var db = NewDb();
        Assert.Equal(3, Scalar(db, "SELECT count(*) FROM filler_templates"));
        Assert.Equal(4, Scalar(db, "SELECT count(DISTINCT category) FROM guardrail_keywords"));
        using var cmd = db.CreateCommand();
        cmd.CommandText = "SELECT * FROM guardrail_keywords";
        using var r = cmd.ExecuteReader();
        var rows = new List<GuardrailKeywordRow>();
        while (r.Read()) rows.Add(GuardrailKeywordRow.From(r));
        Assert.Contains(rows, k => k.MatchType == KeywordMatchType.Regex && k.Category == KeywordCategory.OffPlatformContact);
        foreach (var k in rows.Where(k => k.MatchType == KeywordMatchType.Regex))
            _ = new System.Text.RegularExpressions.Regex(k.Term); // phải biên dịch được trên .NET
    }

    [Fact]
    public void Seed_phone_regex_works_on_dotnet()
    {
        using var db = NewDb();
        using var cmd = db.CreateCommand();
        cmd.CommandText = "SELECT term FROM guardrail_keywords WHERE match_type='REGEX' AND term LIKE '%84%'";
        var rx = new System.Text.RegularExpressions.Regex((string)cmd.ExecuteScalar()!);
        Assert.Matches(rx, "liên hệ 0912 345 678 nha");
        Assert.Matches(rx, "zalo +84 912-345-678");
        Assert.DoesNotMatch(rx, "giá 599000 đồng");
    }

    [Fact]
    public void Shop_profile_isolation_constraints()
    {
        using var db = NewDb();
        AddShop(db);
        Assert.Throws<SqliteException>(() => AddShop(db, dir: "profiles/other"));                       // uid trùng
        Assert.Throws<SqliteException>(() => AddShop(db, "shopee_vn_1", "profiles/882910"));            // thư mục cookie trùng
        Assert.Throws<SqliteException>(() => AddShop(db, "vn_2", "p2"));                                // sai định dạng uid
        Assert.Throws<SqliteException>(() => Run(db,
            "INSERT INTO shop_profiles(shop_name,shopee_uid,webview_data_dir,proxy_uri) VALUES('x','shopee_vn_3','p3','ftp://bad')"));
        Run(db, "INSERT INTO shop_profiles(shop_name,shopee_uid,webview_data_dir,proxy_uri) VALUES('x','shopee_vn_4','p4','socks5://u:p@10.0.0.1:1080')");
    }

    [Fact]
    public void One_shop_one_unique_avatar()
    {
        using var db = NewDb();
        var s1 = AddShop(db);
        var s2 = AddShop(db, "shopee_vn_2", "profiles/2");
        const string ins = "INSERT INTO avatars(id, shop_id, avpkg_path, face_hash) VALUES($i,$s,'x.avpkg',$h)";
        Run(db, ins, ("$i", "av_shop01_v3"), ("$s", s1), ("$h", new string('a', 64)));
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$i", "av_other_v1"), ("$s", s1), ("$h", new string('b', 64))));
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$i", "av_shop02_v1"), ("$s", s2), ("$h", new string('a', 64))));
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$i", "av_shop02_v1"), ("$s", s2), ("$h", new string('Z', 64))));
        Run(db, ins, ("$i", "av_shop02_v1"), ("$s", s2), ("$h", new string('c', 64)));
    }

    [Fact]
    public void Foreign_keys_enforced_and_delete_cascades()
    {
        using var db = NewDb();
        Assert.Throws<SqliteException>(() => Run(db,
            "INSERT INTO avatars(id, shop_id, avpkg_path, face_hash) VALUES('av_x_v1', 999, 'p', $h)", ("$h", new string('d', 64))));
        var s = AddShop(db);
        Run(db, "INSERT INTO avatars(id, shop_id, avpkg_path, face_hash) VALUES('av_a_v1', $s, 'p', $h)", ("$s", s), ("$h", new string('e', 64)));
        Run(db, "INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price) VALUES($s,3,111,'Polo',599000)", ("$s", s));
        Run(db, "INSERT INTO product_scripts(sku_id,variant_no,script_text) VALUES(1,0,'xin chào')");
        Run(db, "DELETE FROM shop_profiles WHERE id=$s", ("$s", s));
        foreach (var t in new[] { "avatars", "products_sku", "product_scripts" })
            Assert.Equal(0, Scalar(db, $"SELECT count(*) FROM {t}"));
    }

    [Fact]
    public void Sku_defaults_conform_to_csharp_json_contracts_and_row_mapping_works()
    {
        using var db = NewDb();
        var s = AddShop(db);
        Run(db, "INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price,size_rules_json) VALUES($s,1,1,'P',1000,$j)",
            ("$s", s), ("$j", TestEnv.FixtureNode("db/json_columns.valid.json")["size_rules"]!.ToJsonString()));
        using var cmd = db.CreateCommand();
        cmd.CommandText = "SELECT * FROM products_sku";
        using var r = cmd.ExecuteReader();
        Assert.True(r.Read());
        var row = ProductSkuRow.From(r);
        Assert.Empty(row.Aliases);
        Assert.Empty(row.VariantsStock.Variants);
        Assert.Empty(row.BrollMap.Entries);
        Assert.Equal("XL", row.SizeRules!.Rules[2].Size);
        Assert.True(row.IsActive);
        Assert.True(row.CreatedAt > 1_700_000_000_000);
    }

    [Fact]
    public void Sku_json_and_range_checks()
    {
        using var db = NewDb();
        var s = AddShop(db);
        const string ins = "INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price,aliases_json) VALUES($s,$p,$i,'P',100,$a)";
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$s", s), ("$p", 1), ("$i", 1), ("$a", "not json")));
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$s", s), ("$p", 1), ("$i", 2), ("$a", "{\"a\":1}")));
        Run(db, ins, ("$s", s), ("$p", 1), ("$i", 3), ("$a", "[]"));
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$s", s), ("$p", 1), ("$i", 3), ("$a", "[]")));      // (shop,item) trùng
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$s", s), ("$p", 0), ("$i", 4), ("$a", "[]")));      // pin_index >= 1
    }

    [Fact]
    public void Comment_logs_rules_and_row_mapping()
    {
        using var db = NewDb();
        var s = AddShop(db);
        Run(db, "INSERT INTO live_sessions(shop_id,status,started_at) VALUES($s,'LIVE',1000)", ("$s", s));
        const string ins = "INSERT INTO comment_logs(session_id,trace_id,viewer_name,raw_text,priority_tier,latency_ms) VALUES(1,$t,'v','r',$p,$l)";
        Run(db, ins, ("$t", "cmt_1"), ("$p", "P0"), ("$l", 1450));
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$t", "cmt_1"), ("$p", "P0"), ("$l", 1)));
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$t", "cmt_2"), ("$p", "P9"), ("$l", 1)));
        Assert.Throws<SqliteException>(() => Run(db, ins, ("$t", "cmt_3"), ("$p", "P1"), ("$l", -1)));
        Assert.Throws<SqliteException>(() => Run(db, "UPDATE live_sessions SET ended_at = 1 WHERE id = 1"));
        using var cmd = db.CreateCommand();
        cmd.CommandText = "SELECT * FROM comment_logs";
        using var r = cmd.ExecuteReader();
        Assert.True(r.Read());
        var row = CommentLogRow.From(r);
        Assert.Equal(PriorityTier.P0, row.PriorityTier);
        Assert.Equal(GuardrailVerdict.NotEvaluated, row.GuardrailVerdict);
        Assert.Equal(1450, row.LatencyMs);
    }

    [Fact]
    public void Updated_at_trigger_fires_only_when_not_set_explicitly()
    {
        using var db = NewDb();
        var s = AddShop(db);
        Run(db, "UPDATE shop_profiles SET updated_at = 1 WHERE id=$s", ("$s", s));
        Assert.Equal(1, Scalar(db, "SELECT updated_at FROM shop_profiles WHERE id=$s", ("$s", s)));
        Run(db, "UPDATE shop_profiles SET shop_name='Renamed' WHERE id=$s", ("$s", s));
        Assert.True(Scalar(db, "SELECT updated_at FROM shop_profiles WHERE id=$s", ("$s", s)) > 1_700_000_000_000);
    }

    [Fact]
    public void Open_creates_file_database_with_wal_and_foreign_keys()
    {
        var path = Path.Combine(Path.GetTempPath(), $"avlive_{Guid.NewGuid():N}", "studio.db");
        try
        {
            using (var db = StudioDatabase.Open(path))
            {
                Assert.Equal(1, Scalar(db, "PRAGMA foreign_keys"));
                using var cmd = db.CreateCommand();
                cmd.CommandText = "PRAGMA journal_mode";
                Assert.Equal("wal", cmd.ExecuteScalar());
            }
            using var again = StudioDatabase.Open(path); // mở lại: không áp dụng lại gì, không lỗi checksum
            Assert.Equal(3, Scalar(again, "SELECT MAX(version) FROM schema_migrations"));
        }
        finally
        {
            SqliteConnection.ClearAllPools();
            try { Directory.Delete(Path.GetDirectoryName(path)!, true); } catch (IOException) { /* WAL file còn giữ */ }
        }
    }
}
