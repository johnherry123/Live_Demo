using System.Net;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Studio.App.Brain;

public sealed record LlmRequest(string SystemPrompt, string UserContent, string ResponseSchemaJson);

public interface ILlmClient
{
    /// <summary>Trả về chuỗi JSON thô do mô hình sinh (đã ép theo schema nếu API hỗ trợ).</summary>
    Task<string> GenerateJsonAsync(LlmRequest request, CancellationToken ct);
}

/// <summary>Cách Studio.App gửi lệnh IPC sang Python Engine (cài đặt bởi EngineWebSocketHub).</summary>
public interface IEngineCommandSink
{
    Task SendAsync(Studio.Contracts.Ipc.IpcCommand command, CancellationToken ct = default);
}

/// <summary>Cách Studio.App gõ tin nhắn vào ô chat Shopee (cài đặt bởi ShopeeCdpBridge, đã qua rate limiter).</summary>
public interface IShopeeChatSender
{
    Task SendChatAsync(string text, CancellationToken ct = default);
}

/// <summary>
/// Gemini (REST generateContent) với Structured Output. LƯU Ý: chưa được kiểm chứng với API thật trong môi trường
/// phát triển này (không có GEMINI_API_KEY); phần dựng yêu cầu/giải mã phản hồi được kiểm thử bằng HttpMessageHandler giả.
/// </summary>
public sealed class GeminiLlmClient : ILlmClient
{
    public const string DefaultModel = "gemini-2.5-flash";
    private readonly HttpClient _http;
    private readonly string _model;
    private readonly string _apiKey;

    public GeminiLlmClient(HttpClient http, string apiKey, string model = DefaultModel)
    {
        if (string.IsNullOrWhiteSpace(apiKey)) throw new ArgumentException("Thiếu API key.", nameof(apiKey));
        _http = http;
        _apiKey = apiKey;
        _model = model;
        _http.BaseAddress ??= new Uri("https://generativelanguage.googleapis.com/");
        _http.Timeout = TimeSpan.FromSeconds(12);
    }

    /// <summary>Đọc key từ biến môi trường (không bao giờ từ tham số dòng lệnh/log).</summary>
    public static GeminiLlmClient? FromEnvironment(HttpClient http)
    {
        var key = Environment.GetEnvironmentVariable("GEMINI_API_KEY") ?? Environment.GetEnvironmentVariable("GOOGLE_API_KEY");
        return string.IsNullOrWhiteSpace(key) ? null : new GeminiLlmClient(http, key);
    }

    public static string BuildRequestBody(LlmRequest request)
    {
        var body = new JsonObject
        {
            ["systemInstruction"] = new JsonObject { ["parts"] = new JsonArray(new JsonObject { ["text"] = request.SystemPrompt }) },
            ["contents"] = new JsonArray(new JsonObject
            {
                ["role"] = "user",
                ["parts"] = new JsonArray(new JsonObject { ["text"] = request.UserContent }),
            }),
            ["generationConfig"] = new JsonObject
            {
                ["responseMimeType"] = "application/json",
                ["responseSchema"] = JsonNode.Parse(request.ResponseSchemaJson),
                ["temperature"] = 0.6,
                ["maxOutputTokens"] = 700,
            },
        };
        return body.ToJsonString(new JsonSerializerOptions { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping });
    }

    public static string ExtractText(string responseJson)
    {
        var root = JsonNode.Parse(responseJson) ?? throw new InvalidOperationException("Phản hồi Gemini rỗng.");
        var text = root["candidates"]?[0]?["content"]?["parts"]?[0]?["text"]?.GetValue<string>();
        if (string.IsNullOrWhiteSpace(text))
        {
            var reason = root["candidates"]?[0]?["finishReason"]?.ToString() ?? root["promptFeedback"]?["blockReason"]?.ToString() ?? "không rõ";
            throw new InvalidOperationException($"Gemini không trả văn bản (lý do: {reason}).");
        }
        return text;
    }

    public async Task<string> GenerateJsonAsync(LlmRequest request, CancellationToken ct)
    {
        var url = $"v1beta/models/{_model}:generateContent";
        for (var attempt = 0; ; attempt++)
        {
            using var msg = new HttpRequestMessage(HttpMethod.Post, url)
            {
                Content = new StringContent(BuildRequestBody(request), Encoding.UTF8, new MediaTypeHeaderValue("application/json")),
            };
            msg.Headers.Add("x-goog-api-key", _apiKey);
            using var resp = await _http.SendAsync(msg, ct).ConfigureAwait(false);
            var text = await resp.Content.ReadAsStringAsync(ct).ConfigureAwait(false);
            if (resp.IsSuccessStatusCode) return ExtractText(text);
            var transient = resp.StatusCode == HttpStatusCode.TooManyRequests || (int)resp.StatusCode >= 500;
            if (transient && attempt == 0)
            {
                await Task.Delay(400, ct).ConfigureAwait(false);
                continue;
            }
            // Không đưa body vào message nếu có thể chứa dữ liệu nhạy cảm; chỉ mã trạng thái.
            throw new HttpRequestException($"Gemini trả HTTP {(int)resp.StatusCode}.");
        }
    }
}

/// <summary>Schema responseSchema theo định dạng OpenAPI-subset của Gemini (nullable thay vì type:[x,null]).</summary>
public static class SalesReplyLlmSchema
{
    public const string Json = """
    {
      "type": "OBJECT",
      "properties": {
        "priority": { "type": "STRING", "enum": ["P0", "P1", "P2", "IGNORE"] },
        "filler_wav_id": { "type": "STRING", "nullable": true, "enum": ["filler_check_size_01", "filler_check_price_01", "filler_policy_01"] },
        "shopee_chat_reply": { "type": "STRING" },
        "pin_product_index": { "type": "INTEGER", "nullable": true },
        "broll_asset_key": { "type": "STRING", "nullable": true },
        "show_size_chart": { "type": "BOOLEAN" },
        "spoken_tts_normalized": { "type": "STRING" }
      },
      "required": ["priority", "shopee_chat_reply", "show_size_chart", "spoken_tts_normalized"],
      "propertyOrdering": ["priority", "filler_wav_id", "shopee_chat_reply", "pin_product_index", "broll_asset_key", "show_size_chart", "spoken_tts_normalized"]
    }
    """;
}
