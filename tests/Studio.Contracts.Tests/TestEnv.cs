using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Json.Schema;

namespace Studio.Contracts.Tests;

internal static class TestEnv
{
    public static readonly string ContractsRoot = FindRoot();

    private static string FindRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null)
        {
            var candidate = Path.Combine(dir.FullName, "shared", "contracts");
            if (Directory.Exists(Path.Combine(candidate, "schemas"))) return candidate;
            dir = dir.Parent;
        }
        throw new DirectoryNotFoundException("Không tìm thấy shared/contracts");
    }

    public static string ReadFixture(string rel) => File.ReadAllText(Path.Combine(ContractsRoot, "fixtures", rel), Encoding.UTF8);
    public static JsonNode FixtureNode(string rel) => JsonNode.Parse(ReadFixture(rel))!;

    private static readonly Dictionary<string, JsonSchema> Cache = new();

    public static JsonSchema Schema(string rel)
    {
        lock (Cache)
        {
            if (!Cache.TryGetValue(rel, out var s))
                Cache[rel] = s = JsonSchema.FromText(File.ReadAllText(Path.Combine(ContractsRoot, "schemas", rel), Encoding.UTF8));
            return s;
        }
    }

    public static bool IsValid(string schemaRel, string json) =>
        Schema(schemaRel).Evaluate(JsonNode.Parse(json), new EvaluationOptions { OutputFormat = OutputFormat.List }).IsValid;

    public static bool IsValid(string schemaRel, JsonNode? node) => IsValid(schemaRel, node?.ToJsonString() ?? "null");

    /// <summary>Dạng chuẩn tắc: khoá sắp xếp, số chuẩn hoá, bỏ null — để so sánh JSON độc lập định dạng.</summary>
    public static string Canon(string json)
    {
        using var doc = JsonDocument.Parse(json);
        var sb = new StringBuilder();
        Write(doc.RootElement, sb);
        return sb.ToString();
    }

    private static void Write(JsonElement e, StringBuilder sb)
    {
        switch (e.ValueKind)
        {
            case JsonValueKind.Object:
                sb.Append('{');
                foreach (var p in e.EnumerateObject().Where(p => p.Value.ValueKind != JsonValueKind.Null).OrderBy(p => p.Name, StringComparer.Ordinal))
                {
                    sb.Append(JsonSerializer.Serialize(p.Name)).Append(':');
                    Write(p.Value, sb);
                    sb.Append(',');
                }
                sb.Append('}');
                break;
            case JsonValueKind.Array:
                sb.Append('[');
                foreach (var x in e.EnumerateArray()) { Write(x, sb); sb.Append(','); }
                sb.Append(']');
                break;
            case JsonValueKind.Number:
                sb.Append(e.GetDouble().ToString("R", CultureInfo.InvariantCulture));
                break;
            case JsonValueKind.String:
                sb.Append(JsonSerializer.Serialize(e.GetString()));   // chuẩn hoá escape (\uXXXX) độc lập bộ mã hoá
                break;
            default:
                sb.Append(e.GetRawText());
                break;
        }
    }
}
