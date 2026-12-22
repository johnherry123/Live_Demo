using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.Json.Serialization.Metadata;
using Studio.Contracts.Ipc;

namespace Studio.Contracts.Json;

/// <summary>
/// Cấu hình JSON DUY NHẤT cho mọi hợp đồng: snake_case, enum theo wire value, bỏ null khi ghi,
/// và TỪ CHỐI thuộc tính lạ khi đọc (tương đương additionalProperties:false / pydantic extra="forbid").
/// </summary>
public static class ContractJson
{
    public static readonly JsonSerializerOptions Options = Create();

    private static JsonSerializerOptions Create()
    {
        var o = new JsonSerializerOptions
        {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
            DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping, // giữ nguyên tiếng Việt
            UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
            NumberHandling = JsonNumberHandling.Strict,
            WriteIndented = false,
            TypeInfoResolver = new DefaultJsonTypeInfoResolver(),
        };
        o.Converters.Add(new WireEnumConverterFactory());
        o.Converters.Add(new IpcCommandConverter());
        o.Converters.Add(new IpcEventConverter());
        o.MakeReadOnly();
        return o;
    }

    public static string Serialize<T>(T value) => JsonSerializer.Serialize(value, Options);

    /// <summary>Đọc JSON; mọi lỗi cấu trúc được chuẩn hoá thành <see cref="ContractViolationException"/>.</summary>
    public static T Deserialize<T>(string json)
    {
        try
        {
            return JsonSerializer.Deserialize<T>(json, Options)
                   ?? throw new ContractViolationException(typeof(T).Name, new[] { "JSON null" });
        }
        catch (JsonException ex)
        {
            throw new ContractViolationException(typeof(T).Name, new[] { ex.Message }, ex);
        }
    }
}
