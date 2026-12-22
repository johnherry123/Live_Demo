using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Data.Sqlite;

namespace Studio.Contracts.Persistence;

public sealed record MigrationScript(int Version, string Name, string Sql, string Checksum);

public sealed class MigrationException : Exception
{
    public MigrationException(string message, Exception? inner = null) : base(message, inner) { }
}

/// <summary>
/// Trình chạy SQLite migration. Quy tắc bất biến giống hệt bản Python (avlive_contracts/migrations.py):
/// mỗi migration 1 transaction; lưu sha256 (CRLF→LF) vào schema_migrations; phát hiện migration bị sửa;
/// chặn DB mới hơn code; chuỗi version phải liên tục từ 0001.
/// </summary>
public static partial class SqliteMigrator
{
    [GeneratedRegex(@"^(\d{4})_([a-z0-9_]+)\.sql$", RegexOptions.CultureInvariant)]
    private static partial Regex NamePattern();

    public static string ComputeChecksum(string sql) =>
        Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(sql.Replace("\r\n", "\n")))).ToLowerInvariant();

    /// <summary>Nạp migrations nhúng trong assembly (logical name `migrations/NNNN_ten.sql`).</summary>
    public static IReadOnlyList<MigrationScript> LoadEmbedded()
    {
        var asm = typeof(SqliteMigrator).Assembly;
        var scripts = new List<MigrationScript>();
        foreach (var resource in asm.GetManifestResourceNames().Where(n => n.StartsWith("migrations/", StringComparison.Ordinal)))
        {
            using var stream = asm.GetManifestResourceStream(resource)!;
            using var reader = new StreamReader(stream, new UTF8Encoding(false), detectEncodingFromByteOrderMarks: true);
            scripts.Add(Build(resource["migrations/".Length..], reader.ReadToEnd()));
        }
        return Order(scripts);
    }

    public static IReadOnlyList<MigrationScript> LoadFromDirectory(string directory) =>
        Order(Directory.EnumerateFiles(directory, "*.sql")
            .Select(f => Build(Path.GetFileName(f), File.ReadAllText(f, new UTF8Encoding(false))))
            .ToList());

    private static MigrationScript Build(string fileName, string sql)
    {
        var m = NamePattern().Match(fileName);
        if (!m.Success) throw new MigrationException($"Tên migration không hợp lệ: {fileName}");
        return new MigrationScript(int.Parse(m.Groups[1].Value), m.Groups[2].Value, sql, ComputeChecksum(sql));
    }

    private static IReadOnlyList<MigrationScript> Order(List<MigrationScript> scripts)
    {
        scripts.Sort((a, b) => a.Version.CompareTo(b.Version));
        for (var i = 0; i < scripts.Count; i++)
            if (scripts[i].Version != i + 1)
                throw new MigrationException($"Chuỗi migration không liên tục: cần {i + 1:0000}, gặp {scripts[i].Version:0000}");
        return scripts;
    }

    /// <summary>Áp dụng các migration còn thiếu. Trả về danh sách version vừa áp dụng.</summary>
    public static IReadOnlyList<int> Migrate(SqliteConnection connection, IReadOnlyList<MigrationScript>? scripts = null)
    {
        scripts ??= LoadEmbedded();
        if (connection.State != System.Data.ConnectionState.Open) connection.Open();

        Exec(connection,
            "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, " +
            "checksum TEXT NOT NULL, applied_at INTEGER NOT NULL)");

        var applied = new Dictionary<int, string>();
        using (var cmd = connection.CreateCommand())
        {
            cmd.CommandText = "SELECT version, checksum FROM schema_migrations";
            using var r = cmd.ExecuteReader();
            while (r.Read()) applied[r.GetInt32(0)] = r.GetString(1);
        }

        var latest = scripts.Count == 0 ? 0 : scripts.Max(s => s.Version);
        if (applied.Count > 0 && applied.Keys.Max() > latest)
            throw new MigrationException($"DB ở version {applied.Keys.Max()} mới hơn ứng dụng ({latest})");

        var newly = new List<int>();
        foreach (var s in scripts)
        {
            if (applied.TryGetValue(s.Version, out var checksum))
            {
                if (!string.Equals(checksum, s.Checksum, StringComparison.Ordinal))
                    throw new MigrationException($"Migration {s.Version:0000}_{s.Name} đã bị sửa sau khi áp dụng");
                continue;
            }

            using var tx = connection.BeginTransaction();
            try
            {
                using (var cmd = connection.CreateCommand())
                {
                    cmd.Transaction = tx;
                    cmd.CommandText = s.Sql;
                    cmd.ExecuteNonQuery();
                }
                using (var ins = connection.CreateCommand())
                {
                    ins.Transaction = tx;
                    ins.CommandText = "INSERT INTO schema_migrations(version, name, checksum, applied_at) VALUES ($v, $n, $c, $t)";
                    ins.Parameters.AddWithValue("$v", s.Version);
                    ins.Parameters.AddWithValue("$n", s.Name);
                    ins.Parameters.AddWithValue("$c", s.Checksum);
                    ins.Parameters.AddWithValue("$t", DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
                    ins.ExecuteNonQuery();
                }
                tx.Commit();
            }
            catch (SqliteException ex)
            {
                tx.Rollback();
                throw new MigrationException($"Migration {s.Version:0000}_{s.Name} thất bại: {ex.Message}", ex);
            }
            newly.Add(s.Version);
        }
        return newly;
    }

    internal static void Exec(SqliteConnection c, string sql)
    {
        using var cmd = c.CreateCommand();
        cmd.CommandText = sql;
        cmd.ExecuteNonQuery();
    }
}

/// <summary>Mở kết nối SQLite với PRAGMA chuẩn của dự án rồi (tuỳ chọn) chạy migration.</summary>
public static class StudioDatabase
{
    public static SqliteConnection Open(string path, bool migrate = true)
    {
        var dir = Path.GetDirectoryName(Path.GetFullPath(path));
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        var cs = new SqliteConnectionStringBuilder
        {
            DataSource = path,
            Mode = SqliteOpenMode.ReadWriteCreate,
            Pooling = false,
            ForeignKeys = true,
        }.ToString();
        return Prepare(new SqliteConnection(cs), walMode: true, migrate);
    }

    public static SqliteConnection OpenInMemory(bool migrate = true) =>
        Prepare(new SqliteConnection("Data Source=:memory:;Foreign Keys=True"), walMode: false, migrate);

    private static SqliteConnection Prepare(SqliteConnection conn, bool walMode, bool migrate)
    {
        conn.Open();
        try
        {
            SqliteMigrator.Exec(conn, "PRAGMA foreign_keys = ON");
            SqliteMigrator.Exec(conn, "PRAGMA busy_timeout = 5000");
            if (walMode)
            {
                using var cmd = conn.CreateCommand();
                cmd.CommandText = "PRAGMA journal_mode = WAL";
                cmd.ExecuteScalar();
            }
            if (migrate) SqliteMigrator.Migrate(conn);
            return conn;
        }
        catch
        {
            conn.Dispose();
            throw;
        }
    }
}
