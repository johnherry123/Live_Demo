using System.Text;
using System.Text.Json;
using Studio.Contracts.Json;

namespace Studio.Contracts.Ipc;

/// <summary>Bộ chuyển đa hình theo trường phân biệt `command` — không phụ thuộc thứ tự thuộc tính JSON.</summary>
public sealed class IpcCommandConverter : PolymorphicMessageConverter<IpcCommand>
{
    private static readonly IReadOnlyDictionary<string, Type> Map = new Dictionary<string, Type>
    {
        [IpcCommandNames.Handshake] = typeof(HandshakeCommand),
        [IpcCommandNames.LoadAvatar] = typeof(LoadAvatarCommand),
        [IpcCommandNames.PrecacheAudio] = typeof(PrecacheAudioCommand),
        [IpcCommandNames.SetBaseScript] = typeof(SetBaseScriptCommand),
        [IpcCommandNames.StartBroadcast] = typeof(StartBroadcastCommand),
        [IpcCommandNames.StopBroadcast] = typeof(StopBroadcastCommand),
        [IpcCommandNames.EnqueueInterruptSpeech] = typeof(EnqueueInterruptSpeechCommand),
        [IpcCommandNames.UpdateScene] = typeof(UpdateSceneCommand),
        [IpcCommandNames.DirectorWhisper] = typeof(DirectorWhisperCommand),
        [IpcCommandNames.MicTakeover] = typeof(MicTakeoverCommand),
        [IpcCommandNames.SetBgm] = typeof(SetBgmCommand),
        [IpcCommandNames.Ping] = typeof(PingCommand),
        [IpcCommandNames.Shutdown] = typeof(ShutdownCommand),
    };

    public IpcCommandConverter() : base("command", Map) { }
    public static IReadOnlyDictionary<string, Type> Registry => Map;
}

public sealed class IpcEventConverter : PolymorphicMessageConverter<IpcEvent>
{
    private static readonly IReadOnlyDictionary<string, Type> Map = new Dictionary<string, Type>
    {
        [IpcEventNames.HandshakeOk] = typeof(HandshakeOkEvent),
        [IpcEventNames.Ack] = typeof(AckEvent),
        [IpcEventNames.EngineState] = typeof(EngineStateEvent),
        [IpcEventNames.EngineStats] = typeof(EngineStatsEvent),
        [IpcEventNames.SpeechProgress] = typeof(SpeechProgressEvent),
        [IpcEventNames.PrecacheResult] = typeof(PrecacheResultEvent),
        [IpcEventNames.EngineError] = typeof(EngineErrorEvent),
        [IpcEventNames.Pong] = typeof(PongEvent),
    };

    public IpcEventConverter() : base("event", Map) { }
    public static IReadOnlyDictionary<string, Type> Registry => Map;
}

public abstract class PolymorphicMessageConverter<TBase> : System.Text.Json.Serialization.JsonConverter<TBase>
    where TBase : IpcMessage
{
    private readonly string _discriminator;
    private readonly IReadOnlyDictionary<string, Type> _map;

    protected PolymorphicMessageConverter(string discriminator, IReadOnlyDictionary<string, Type> map)
    {
        _discriminator = discriminator;
        _map = map;
    }

    // Chỉ áp dụng cho đúng kiểu cơ sở; kiểu dẫn xuất dùng converter object mặc định (tránh đệ quy).
    public override bool CanConvert(Type typeToConvert) => typeToConvert == typeof(TBase);

    public override TBase Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        using var doc = JsonDocument.ParseValue(ref reader);
        var root = doc.RootElement;
        if (root.ValueKind != JsonValueKind.Object)
            throw new JsonException("Khung IPC phải là JSON object.");
        if (!root.TryGetProperty(_discriminator, out var tag) || tag.ValueKind != JsonValueKind.String)
            throw new JsonException($"Thiếu trường phân biệt '{_discriminator}'.");
        var name = tag.GetString()!;
        if (!_map.TryGetValue(name, out var concrete))
            throw new JsonException($"'{_discriminator}' không xác định: '{name}'.");
        return (TBase)(root.Deserialize(concrete, options)
                       ?? throw new JsonException("JSON null."));
    }

    public override void Write(Utf8JsonWriter writer, TBase value, JsonSerializerOptions options) =>
        JsonSerializer.Serialize(writer, value, value.GetType(), options);
}

/// <summary>Điểm vào duy nhất để mã hoá/giải mã khung WebSocket. Luôn kiểm tra hợp đồng 2 chiều.</summary>
public static class IpcSerializer
{
    public static string Serialize(IpcMessage message)
    {
        var errors = message.Validate();
        if (errors.Count > 0) throw new ContractViolationException(message.Kind, errors);
        return JsonSerializer.Serialize(message, message.GetType(), ContractJson.Options);
    }

    public static byte[] SerializeToUtf8(IpcMessage message) => Encoding.UTF8.GetBytes(Serialize(message));

    public static IpcCommand DeserializeCommand(string json) => Deserialize<IpcCommand>(json);
    public static IpcEvent DeserializeEvent(string json) => Deserialize<IpcEvent>(json);

    /// <summary>Tự nhận hướng theo trường phân biệt có mặt (`command` hoặc `event`).</summary>
    public static IpcMessage DeserializeAny(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            if (doc.RootElement.ValueKind == JsonValueKind.Object)
            {
                if (doc.RootElement.TryGetProperty("command", out _)) return DeserializeCommand(json);
                if (doc.RootElement.TryGetProperty("event", out _)) return DeserializeEvent(json);
            }
        }
        catch (JsonException ex)
        {
            throw new ContractViolationException("IpcMessage", new[] { ex.Message }, ex);
        }
        throw new ContractViolationException("IpcMessage", new[] { "Thiếu trường 'command' hoặc 'event'." });
    }

    private static T Deserialize<T>(string json) where T : IpcMessage
    {
        var msg = ContractJson.Deserialize<T>(json);
        var errors = msg.Validate();
        if (errors.Count > 0) throw new ContractViolationException(msg.Kind, errors);
        return msg;
    }

    /// <summary>Bản sao an toàn để ghi log: che stream_key / auth_token.</summary>
    public static string ToLogString(IpcMessage message)
    {
        var json = JsonSerializer.Serialize(message, message.GetType(), ContractJson.Options);
        var node = System.Text.Json.Nodes.JsonNode.Parse(json)!.AsObject();
        foreach (var secret in new[] { "stream_key", "auth_token" })
            if (node.ContainsKey(secret)) node[secret] = "***";
        return node.ToJsonString(ContractJson.Options);
    }
}
