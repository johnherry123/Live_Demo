using System.Net;
using System.Text;
using System.Text.Json.Nodes;
using Microsoft.Extensions.Time.Testing;
using Studio.App.Brain;
using Studio.App.Cdp;
using Xunit;

namespace Studio.App.Tests;

/// <summary>
/// CỔNG 3b — ShopeeCdpBridge. LƯU Ý: payload bên dưới là dữ liệu TỔNG HỢP mô phỏng cấu trúc phổ biến; tên trường thật của Shopee
/// chưa được kiểm chứng (cần phiên đăng nhập thật). Các bài test chứng minh đường ống CDP + bộ diễn giải + throttle hoạt động đúng.
/// </summary>
public class CdpBridgeTests
{
    private static readonly string CartJson = """
        {"data":{"items":[
          {"item_id":1001,"name":"Áo polo basic","price":59900000000,"models":[
              {"model_id":9100000001,"name":"Đen,XL","stock":0},
              {"model_id":9100000002,"name":"Ghi tàn,XL","stock":5},
              {"model_id":9100000003,"name":"L - Ghi tàn","stock":12}]},
          {"item_id":1002,"name":"Quần jeans slim","price":349000,"models":[{"model_id":7,"name":"Xanh","stock":9}]}
        ]}}
        """;

    private static readonly string StreamJson = """{"data":{"push_url":"rtmp://live-push.shopee.vn/live","stream_key":"sk_live_abc123"}}""";
    private static readonly string CommentWs = """{"type":"comment","data":"{\"msg_id\":\"m1\",\"username\":\"anh_minh_89\",\"content\":\"mã 3 còn không shop\",\"timestamp\":1797902400}"}""";

    [Fact]
    public void Interpreter_extracts_cart_with_price_scale_and_variant_labels()
    {
        var items = ShopeePayloadInterpreter.ParseCart(ShopeePayloadInterpreter.ParseJson(CartJson));
        Assert.Equal(2, items.Count);
        var polo = items[0];
        Assert.Equal(1001, polo.ItemId);
        Assert.Equal(599_000, polo.PriceVnd);                   // 59.900.000.000 / 100000
        Assert.Equal(1, polo.PinIndex);
        Assert.Equal(3, polo.Variants.Count);
        Assert.Equal(("Đen", "XL", 0), (polo.Variants[0].Color, polo.Variants[0].Size, polo.Variants[0].Stock));
        Assert.Equal(("Ghi tàn", "L"), (polo.Variants[2].Color, polo.Variants[2].Size));   // "L - Ghi tàn" đảo thứ tự
        Assert.Equal(349_000, items[1].PriceVnd);
    }

    [Fact]
    public void Interpreter_extracts_nested_websocket_comment_and_stream_credentials()
    {
        var c = Assert.Single(ShopeePayloadInterpreter.ParseComments(ShopeePayloadInterpreter.ParseJson(CommentWs)));
        Assert.Equal(("anh_minh_89", "mã 3 còn không shop", "m1"), (c.ViewerName, c.Text, c.ExternalId));

        var creds = ShopeePayloadInterpreter.ParseStreamCredentials(ShopeePayloadInterpreter.ParseJson(StreamJson))!;
        Assert.Equal("rtmp://live-push.shopee.vn/live", creds.RtmpUrl);
        Assert.Equal("sk_live_abc123", creds.StreamKey);
        Assert.DoesNotContain("sk_live_abc123", creds.ToString());

        var combined = ShopeePayloadInterpreter.ParseStreamCredentials(ShopeePayloadInterpreter.ParseJson(
            """{"url":"rtmp://push.shopee.vn/live/KEY12345"}"""))!;
        Assert.Equal(("rtmp://push.shopee.vn/live", "KEY12345"), (combined.RtmpUrl, combined.StreamKey));

        Assert.Null(ShopeePayloadInterpreter.ParseStreamCredentials(ShopeePayloadInterpreter.ParseJson("""{"a":"b"}""")));
        Assert.Empty(ShopeePayloadInterpreter.ParseComments(ShopeePayloadInterpreter.ParseJson(CartJson)));   // sản phẩm không bị nhầm là bình luận
    }

    private static async Task<(ShopeeCdpBridge Bridge, FakeCdpSession Cdp, FakeTimeProvider Time)> StartAsync()
    {
        var cdp = new FakeCdpSession();
        var time = new FakeTimeProvider();
        var bridge = new ShopeeCdpBridge(cdp, time);
        await bridge.StartAsync();
        return (bridge, cdp, time);
    }

    private static void HttpResponse(FakeCdpSession cdp, string id, string url, string body, string mime = "application/json")
    {
        cdp.Bodies[id] = body;
        cdp.Raise("Network.responseReceived", new JsonObject { ["requestId"] = id, ["response"] = new JsonObject { ["url"] = url, ["mimeType"] = mime } });
        cdp.Raise("Network.loadingFinished", new JsonObject { ["requestId"] = id });
    }

    private static async Task<T> FirstAsync<T>(Action<Action<T>> subscribe, Action trigger)
    {
        var tcs = new TaskCompletionSource<T>(TaskCreationOptions.RunContinuationsAsynchronously);
        subscribe(v => tcs.TrySetResult(v));
        trigger();
        return await tcs.Task.WaitAsync(TimeSpan.FromSeconds(5));
    }

    [Fact]
    public async Task Bridge_captures_cart_comments_and_stream_key_passively()
    {
        var (bridge, cdp, _) = await StartAsync();
        await using var _b = bridge;
        Assert.Contains(cdp.Calls, c => c.Method == "Network.enable");

        var cart = await FirstAsync<IReadOnlyList<ShopeeCartItem>>(a => bridge.CartSynced += a,
            () => HttpResponse(cdp, "r1", "https://live.shopee.vn/api/v1/session/1/items", CartJson));
        Assert.Equal(2, cart.Count);

        var creds = await FirstAsync<StreamCredentials>(a => bridge.StreamCredentialsFound += a,
            () => HttpResponse(cdp, "r2", "https://live.shopee.vn/api/v1/session/create", StreamJson));
        Assert.Equal("sk_live_abc123", creds.StreamKey);

        var comment = await FirstAsync<ShopeeComment>(a => bridge.CommentReceived += a,
            () => cdp.Raise("Network.webSocketFrameReceived", new JsonObject
            {
                ["response"] = new JsonObject { ["opcode"] = 1, ["payloadData"] = CommentWs },
            }));
        Assert.Equal("anh_minh_89", comment.ViewerName);

        // lọc: host lạ và nội dung không phải JSON bị bỏ qua, không gọi getResponseBody
        var before = cdp.Calls.Count(c => c.Method == "Network.getResponseBody");
        HttpResponse(cdp, "r3", "https://evil.example.com/x", CartJson);
        HttpResponse(cdp, "r4", "https://live.shopee.vn/img.png", "xx", mime: "image/png");
        await Task.Delay(100);
        Assert.Equal(before, cdp.Calls.Count(c => c.Method == "Network.getResponseBody"));
    }

    [Fact]
    public async Task Duplicate_websocket_frames_emit_one_comment()
    {
        var (bridge, cdp, _) = await StartAsync();
        await using var _b = bridge;
        var seen = 0;
        bridge.CommentReceived += _ => Interlocked.Increment(ref seen);
        for (var i = 0; i < 3; i++)
            cdp.Raise("Network.webSocketFrameReceived", new JsonObject { ["response"] = new JsonObject { ["opcode"] = 1, ["payloadData"] = CommentWs } });
        Assert.Equal(1, seen);
    }

    [Fact]
    public async Task Chat_sends_are_throttled_to_at_least_4_seconds_apart()
    {
        var (bridge, cdp, time) = await StartAsync();
        await using var _b = bridge;
        var sendTimes = new List<DateTimeOffset>();
        cdp.EvaluateResult = js =>
        {
            if (js.Contains("btn.click")) sendTimes.Add(time.GetUtcNow());
            return "OK";
        };

        var t1 = bridge.SendChatAsync("@a Dạ miễn phí vận chuyển nha");
        var t2 = bridge.SendChatAsync("@b Dạ còn hàng nha");
        await time.AdvanceUntilAsync(Task.WhenAll(t1, t2), TimeSpan.FromMilliseconds(250));

        Assert.Equal(2, sendTimes.Count);
        Assert.True(sendTimes[1] - sendTimes[0] >= TimeSpan.FromSeconds(4), $"khoảng cách {sendTimes[1] - sendTimes[0]}");
    }

    [Fact]
    public async Task Chat_failure_is_reported_and_long_text_is_cut_to_140()
    {
        var (bridge, cdp, time) = await StartAsync();
        await using var _b = bridge;
        string? captured = null;
        cdp.EvaluateResult = js => { captured = js; return "NO_INPUT"; };
        var t = bridge.SendChatAsync(new string('a', 300));
        var ex = await Assert.ThrowsAsync<InvalidOperationException>(async () => await time.AdvanceUntilAsync(t, TimeSpan.FromMilliseconds(250)));
        Assert.Contains("NO_INPUT", ex.Message);
        Assert.DoesNotContain(new string('a', 141), captured!);
    }

    [Fact]
    public async Task Pin_uses_selector_with_the_requested_index()
    {
        var (bridge, cdp, time) = await StartAsync();
        await using var _b = bridge;
        string? js = null;
        cdp.EvaluateResult = s => { js = s; return "OK"; };
        await time.AdvanceUntilAsync(bridge.PinProductAsync(3), TimeSpan.FromMilliseconds(250));
        Assert.Contains("nth-child(3)", js);
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => bridge.PinProductAsync(0));
    }

    [Fact]
    public async Task Dom_pruner_runs_every_10_minutes_and_keeps_latest_comments()
    {
        var (bridge, cdp, time) = await StartAsync();
        await using var _b = bridge;
        var scripts = new List<string>();
        cdp.EvaluateResult = js => { scripts.Add(js); return """{"removed":5,"remaining":80}"""; };

        time.Advance(TimeSpan.FromMinutes(9.9));
        await Task.Delay(100);
        Assert.Empty(scripts);
        time.Advance(TimeSpan.FromMinutes(0.2));
        await Task.Delay(200);
        Assert.Single(scripts);
        time.Advance(TimeSpan.FromMinutes(10));
        await Task.Delay(200);
        Assert.Equal(2, scripts.Count);
        Assert.Contains("remove()", scripts[0]);
        Assert.Contains("- 80", scripts[0]);                         // giữ 80 bình luận mới nhất
        Assert.Equal(TimeSpan.FromMinutes(10), DomPruner.Interval);
    }

    [Fact]
    public void Throttle_rejects_intervals_below_4_seconds()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => new ActionThrottle(null, TimeSpan.FromSeconds(2)));
    }

    [Fact]
    public async Task Recorder_masks_stream_key_in_captured_traffic()
    {
        var path = Path.Combine(Path.GetTempPath(), $"cdp_{Guid.NewGuid():N}.jsonl");
        try
        {
            using (var rec = new CdpTrafficRecorder(path)) rec.Record("http", "https://live.shopee.vn/x", StreamJson);
            var text = File.ReadAllText(path);
            Assert.DoesNotContain("sk_live_abc123", text);
            Assert.Contains("***", text);
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public async Task Dispose_unsubscribes_and_disposes_the_session()
    {
        var (bridge, cdp, _) = await StartAsync();
        await bridge.DisposeAsync();
        Assert.True(cdp.Disposed);
        var seen = 0;
        bridge.CommentReceived += _ => seen++;
        cdp.Raise("Network.webSocketFrameReceived", new JsonObject { ["response"] = new JsonObject { ["opcode"] = 1, ["payloadData"] = CommentWs } });
        Assert.Equal(0, seen);
    }
}

public class GeminiClientTests
{
    private sealed class Handler : HttpMessageHandler
    {
        public List<(HttpRequestMessage Request, string Body)> Calls { get; } = new();
        public Queue<HttpResponseMessage> Responses { get; } = new();
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            Calls.Add((request, await request.Content!.ReadAsStringAsync(ct)));
            return Responses.Dequeue();
        }
    }

    private static HttpResponseMessage Ok(string text) => new(HttpStatusCode.OK)
    {
        Content = new StringContent(new JsonObject
        {
            ["candidates"] = new JsonArray(new JsonObject { ["content"] = new JsonObject { ["parts"] = new JsonArray(new JsonObject { ["text"] = text }) } }),
        }.ToJsonString(), Encoding.UTF8, "application/json"),
    };

    [Fact]
    public async Task Request_uses_structured_output_header_key_and_returns_text()
    {
        var h = new Handler();
        h.Responses.Enqueue(Ok("""{"priority":"P2"}"""));
        var client = new GeminiLlmClient(new HttpClient(h), "KEY123");
        var json = await client.GenerateJsonAsync(new LlmRequest("SYS", "USER", SalesReplyLlmSchema.Json), default);

        Assert.Equal("""{"priority":"P2"}""", json);
        var (req, body) = Assert.Single(h.Calls);
        Assert.EndsWith("v1beta/models/gemini-2.5-flash:generateContent", req.RequestUri!.AbsolutePath.TrimStart('/'));
        Assert.Equal("KEY123", req.Headers.GetValues("x-goog-api-key").Single());
        Assert.DoesNotContain("KEY123", body);
        var node = JsonNode.Parse(body)!;
        Assert.Equal("SYS", node["systemInstruction"]!["parts"]![0]!["text"]!.GetValue<string>());
        Assert.Equal("application/json", node["generationConfig"]!["responseMimeType"]!.GetValue<string>());
        Assert.Equal("OBJECT", node["generationConfig"]!["responseSchema"]!["type"]!.GetValue<string>());
        Assert.Contains("filler_check_size_01", body);
    }

    [Fact]
    public async Task Transient_errors_are_retried_once_and_errors_do_not_leak_key()
    {
        var h = new Handler();
        h.Responses.Enqueue(new HttpResponseMessage(HttpStatusCode.ServiceUnavailable) { Content = new StringContent("busy") });
        h.Responses.Enqueue(Ok("{}"));
        var client = new GeminiLlmClient(new HttpClient(h), "KEY123");
        Assert.Equal("{}", await client.GenerateJsonAsync(new LlmRequest("s", "u", SalesReplyLlmSchema.Json), default));
        Assert.Equal(2, h.Calls.Count);

        var h2 = new Handler();
        h2.Responses.Enqueue(new HttpResponseMessage(HttpStatusCode.BadRequest) { Content = new StringContent("KEY123 bad") });
        var c2 = new GeminiLlmClient(new HttpClient(h2), "KEY123");
        var ex = await Assert.ThrowsAsync<HttpRequestException>(() => c2.GenerateJsonAsync(new LlmRequest("s", "u", SalesReplyLlmSchema.Json), default));
        Assert.DoesNotContain("KEY123", ex.Message);
    }

    [Fact]
    public void Blocked_or_empty_response_raises_clear_error_and_missing_key_is_rejected()
    {
        Assert.Throws<InvalidOperationException>(() => GeminiLlmClient.ExtractText("""{"promptFeedback":{"blockReason":"SAFETY"}}"""));
        Assert.Throws<ArgumentException>(() => new GeminiLlmClient(new HttpClient(), ""));
    }
}
