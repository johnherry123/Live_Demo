using System.Collections.Concurrent;
using System.Reflection;
using System.Runtime.Serialization;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Studio.Contracts.Json;

/// <summary>Chuyển enum &lt;-&gt; chuỗi theo <see cref="EnumMemberAttribute"/>; từ chối mọi giá trị lạ (không rơi về số).</summary>
public sealed class WireEnumConverterFactory : JsonConverterFactory
{
    public override bool CanConvert(Type typeToConvert) => typeToConvert.IsEnum;

    public override JsonConverter CreateConverter(Type typeToConvert, JsonSerializerOptions options) =>
        (JsonConverter)Activator.CreateInstance(typeof(WireEnumConverter<>).MakeGenericType(typeToConvert))!;
}

public sealed class WireEnumConverter<T> : JsonConverter<T> where T : struct, Enum
{
    private static readonly Dictionary<string, T> FromWire = new(StringComparer.Ordinal);
    private static readonly Dictionary<T, string> ToWire = new();

    static WireEnumConverter()
    {
        foreach (var field in typeof(T).GetFields(BindingFlags.Public | BindingFlags.Static))
        {
            var attr = field.GetCustomAttribute<EnumMemberAttribute>()
                ?? throw new InvalidOperationException($"{typeof(T).Name}.{field.Name} thiếu [EnumMember].");
            var value = (T)field.GetValue(null)!;
            FromWire.Add(attr.Value!, value);
            ToWire.Add(value, attr.Value!);
        }
    }

    public override T Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        if (reader.TokenType != JsonTokenType.String)
            throw new JsonException($"{typeof(T).Name}: cần chuỗi, gặp {reader.TokenType}.");
        var s = reader.GetString()!;
        return FromWire.TryGetValue(s, out var v)
            ? v
            : throw new JsonException($"Giá trị '{s}' không hợp lệ cho {typeof(T).Name}.");
    }

    public override void Write(Utf8JsonWriter writer, T value, JsonSerializerOptions options) =>
        writer.WriteStringValue(ToWire[value]);

    public override T ReadAsPropertyName(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
        Read(ref reader, typeToConvert, options);

    public override void WriteAsPropertyName(Utf8JsonWriter writer, T value, JsonSerializerOptions options) =>
        writer.WritePropertyName(ToWire[value]);

    /// <summary>Wire value của một enum (dùng khi ghi cột DB TEXT).</summary>
    public static string Wire(T value) => ToWire[value];

    public static T Parse(string wire) =>
        FromWire.TryGetValue(wire, out var v) ? v : throw new FormatException($"'{wire}' không hợp lệ cho {typeof(T).Name}.");
}

/// <summary>Tiện ích đọc/ghi wire value của enum (DB TEXT columns).</summary>
public static class Wire
{
    public static string Of<T>(T value) where T : struct, Enum => WireEnumConverter<T>.Wire(value);
    public static T Parse<T>(string wire) where T : struct, Enum => WireEnumConverter<T>.Parse(wire);
}
