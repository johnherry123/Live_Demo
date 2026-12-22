using System.Collections.Concurrent;
using System.Text.Json.Nodes;
using Studio.App.Brain;
using Studio.App.Cdp;
using Studio.App.Persistence;
using Studio.Contracts;
using Studio.Contracts.Database;
using Studio.Contracts.Ipc;
using Studio.Contracts.Json;
using Microsoft.Extensions.Time.Testing;

namespace Studio.App.Tests;

internal static class TestPaths
{
    public static readonly string ContractsRoot = Find("shared", "contracts");
    public static readonly string RepoRoot = Directory.GetParent(ContractsRoot)!.Parent!.FullName;

    private static string Find(params string[] rel)
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null)
        {
            var candidate = Path.Combine(new[] { dir.FullName }.Concat(rel).ToArray());
            if (Directory.Exists(Path.Combine(candidate, "schemas"))) return candidate;
            dir = dir.Parent;
        }
        throw new DirectoryNotFoundException("Không tìm thấy shared/contracts");
    }

    public static JsonNode Fixture(string rel) =>
        JsonNode.Parse(File.ReadAllText(Path.Combine(ContractsRoot, "fixtures", rel)))!;
}

public sealed class ScriptedLlm : ILlmClient
{
    private readonly Func<LlmRequest, string> _reply;
    public ConcurrentQueue<LlmRequest> Requests { get; } = new();
    public ScriptedLlm(Func<LlmRequest, string> reply) => _reply = reply;
    public ScriptedLlm(string json) : this(_ => json) { }

    public Task<string> GenerateJsonAsync(LlmRequest request, CancellationToken ct)
    {
        Requests.Enqueue(request);
        return Task.FromResult(_reply(request));
    }
}

public sealed class RecordingSink : IEngineCommandSink, IShopeeChatSender
{
    public ConcurrentQueue<IpcCommand> Commands { get; } = new();
    public ConcurrentQueue<string> Chats { get; } = new();
    public Task SendAsync(IpcCommand command, CancellationToken ct = default) { Commands.Enqueue(command); return Task.CompletedTask; }
    public Task SendChatAsync(string text, CancellationToken ct = default) { Chats.Enqueue(text); return Task.CompletedTask; }
}

public sealed class FakeCdpSession : ICdpSession
{
    public event Action<string, string>? EventReceived;
    public ConcurrentQueue<(string Method, string Params)> Calls { get; } = new();
    public Dictionary<string, string> Bodies { get; } = new();
    public Func<string, string>? EvaluateResult { get; set; }
    public bool Disposed { get; private set; }

    public Task<string> SendAsync(string method, string paramsJson = "{}", CancellationToken ct = default)
    {
        Calls.Enqueue((method, paramsJson));
        if (method == "Network.getResponseBody")
        {
            var id = JsonNode.Parse(paramsJson)!["requestId"]!.GetValue<string>();
            return Task.FromResult(new JsonObject { ["body"] = Bodies[id], ["base64Encoded"] = false }.ToJsonString());
        }
        if (method == "Runtime.evaluate")
        {
            var expr = JsonNode.Parse(paramsJson)!["expression"]!.GetValue<string>();
            var value = EvaluateResult?.Invoke(expr) ?? "OK";
            return Task.FromResult(new JsonObject { ["result"] = new JsonObject { ["type"] = "string", ["value"] = value } }.ToJsonString());
        }
        return Task.FromResult("{}");
    }

    public void Raise(string method, JsonNode p) => EventReceived?.Invoke(method, p.ToJsonString());

    public ValueTask DisposeAsync() { Disposed = true; return ValueTask.CompletedTask; }
}

/// <summary>Thế giới thử nghiệm: DB in-memory + 1 shop + SKU pin 3 (polo) & pin 5, dùng đúng fixtures hợp đồng.</summary>
public sealed class TestWorld : IAsyncDisposable
{
    public required StudioRepository Repo { get; init; }
    public required long ShopId { get; init; }
    public required long SessionId { get; init; }
    public required SafetyGuardrailValidator Guard { get; init; }
    public required FakeTimeProvider Time { get; init; }

    public static async Task<TestWorld> CreateAsync()
    {
        var repo = StudioRepository.OpenInMemory();
        var shop = await repo.CreateShopAsync("Shop Test", "shopee_vn_882910", "profiles/882910");
        var db = TestPaths.Fixture("db/json_columns.valid.json");
        var variants = VariantsStock.Parse(db["variants_stock"]!.ToJsonString());
        await repo.SyncCartAsync(shop, new[]
        {
            new SkuSyncItem(1001, 3, "Áo polo basic", 599000, variants),
            new SkuSyncItem(1002, 5, "Quần jeans slim", 349000, new VariantsStock
            {
                SyncedAtMs = 1, Variants = new() { new VariantStock { ModelId = 7, Color = "Xanh", Size = "30", Stock = 9 } },
            }),
        }, 1_700_000_000_000);
        var polo = (await repo.GetSkuByPinAsync(shop, 3))!;
        await repo.SetSkuConfigAsync(polo.Id, db["aliases"]!.ToJsonString(), db["size_rules"]!.ToJsonString(), db["broll_map"]!.ToJsonString());
        var session = await repo.StartSessionAsync(shop, "live-push.shopee.vn", 1_700_000_000_000);
        var guard = new SafetyGuardrailValidator(await repo.GetGuardrailKeywordsAsync());
        var time = new FakeTimeProvider(new DateTimeOffset(2026, 12, 22, 3, 0, 0, TimeSpan.Zero));
        return new TestWorld { Repo = repo, ShopId = shop, SessionId = session, Guard = guard, Time = time };
    }

    public SalesBrainService Brain(ILlmClient llm, RecordingSink sink) =>
        new(Repo, llm, Guard, sink, sink, ShopId, SessionId, Time);

    public ValueTask DisposeAsync() => Repo.DisposeAsync();
}

public static class TimeHelpers
{
    /// <summary>Tiến đồng hồ giả từng bước cho tới khi task hoàn tất (task dùng Task.Delay(…, TimeProvider)).</summary>
    public static async Task<T> AdvanceUntilAsync<T>(this FakeTimeProvider time, Task<T> task, TimeSpan step, int maxSteps = 400)
    {
        for (var i = 0; i < maxSteps && !task.IsCompleted; i++)
        {
            await Task.Delay(5);
            time.Advance(step);
        }
        return await task.WaitAsync(TimeSpan.FromSeconds(5));
    }

    public static async Task AdvanceUntilAsync(this FakeTimeProvider time, Task task, TimeSpan step, int maxSteps = 400)
    {
        for (var i = 0; i < maxSteps && !task.IsCompleted; i++)
        {
            await Task.Delay(5);
            time.Advance(step);
        }
        await task.WaitAsync(TimeSpan.FromSeconds(5));
    }
}
