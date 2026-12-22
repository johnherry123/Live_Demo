using System.Diagnostics;
using System.Text.Json.Nodes;
using Studio.App.Brain;
using Studio.App.Cdp;
using Studio.App.Infrastructure;
using Studio.App.Ipc;
using Studio.App.Persistence;
using Studio.App.UI;
using Studio.Contracts;
using Studio.Contracts.Ipc;
using Xunit;

namespace Studio.App.Tests;

/// <summary>
/// CỔNG 4 + 5 + 6 phía .NET 8: xoay vòng biến thể kịch bản nền (variant 0 -> interrupt -> variant 1),
/// đồng bộ ghim theo SPEECH_PROGRESS, thống kê SKU, chặn avatar ở cả DB & Engine, và vệ sinh tài nguyên UI.
/// </summary>
[Collection("engine")]
public class Gate4And5ComplianceTests
{
    private readonly EngineFixture _fx;
    public Gate4And5ComplianceTests(EngineFixture fx) => _fx = fx;

    [Fact]
    public async Task Gate4_variant_rotation_and_pin_timing_over_real_engine()
    {
        Assert.Null(_fx.SkipReason);
        await using var w = await TestWorld.CreateAsync();
        var sku = (await w.Repo.GetSkuByPinAsync(w.ShopId, 3))!;
        await w.Repo.UpsertProductScriptAsync(sku.Id, 0, "Biến thể không: áo polo cotton co giãn bốn chiều nè cả nhà.",
            "Biến thể không áo polo cotton co giãn bốn chiều nè cả nhà");
        await w.Repo.UpsertProductScriptAsync(sku.Id, 1, "Biến thể một: mã ba mặc đi làm hay đi chơi đều rất mát ạ.",
            "Biến thể một mã ba mặc đi làm hay đi chơi đều rất mát ạ");
        var scripts = await w.Repo.GetScriptsForSkuAsync(sku.Id);
        Assert.Equal(2, scripts.Count);

        var sink = Path.Combine(_fx.WorkDir, $"g4_rot_{Guid.NewGuid():N}.flv");
        await using var engine = await EngineProcessHost.StartAsync(new EngineLaunchOptions(
            _fx.PythonExe, _fx.EngineDir, "cpu", sink, _fx.WorkDir, null, TimeSpan.FromSeconds(40)));
        await using var hub = new EngineWebSocketHub(engine.Uri, engine.AuthToken,
            new EngineHandshakeInfo(1, EngineFixture.ShopUid, _fx.WorkDir));
        var events = new List<SpeechProgressEvent>();
        hub.SpeechProgress += e => { lock (events) events.Add(e); };
        await hub.ConnectAsync();

        var cdp = new FakeCdpSession();
        var bridge = new ShopeeCdpBridge(cdp, TimeProvider.System, new ActionThrottle(TimeProvider.System));
        await bridge.StartAsync();
        var pinTimes = new List<(DateTimeOffset At, string Js)>();
        cdp.EvaluateResult = js =>
        {
            if (js.Contains("nth-child")) lock (pinTimes) pinTimes.Add((DateTimeOffset.UtcNow, js));
            return "OK";
        };

        const string reply = """
            {"priority":"P0","filler_wav_id":"filler_check_size_01",
             "shopee_chat_reply":"@anh_minh_89 Dạ sai XL chuẩn nha, đen hết, ghi tàn còn 5 ạ",
             "pin_product_index":3,"broll_asset_key":"ghi_tan","show_size_chart":true,
             "spoken_tts_normalized":"Dạ anh Minh mặc sai ích lờ màu ghi tàn còn năm chiếc giá năm trăm chín mươi chín cành nha!"}
            """;
        var brain = new SalesBrainService(w.Repo, new ScriptedLlm(reply), w.Guard, hub, bridge, w.ShopId, w.SessionId);
        using var batcher = new CommentTriageBatcher(w.Guard, b => brain.HandleBatchAsync(b));
        await using var room = new LiveRoomCoordinator(w.Repo, hub, bridge, brain, batcher, w.ShopId);
        room.Wire();

        // Ràng buộc 1-Shop-1-Avatar ở tầng DB trước khi load
        await w.Repo.BindUniqueAvatarAsync(w.ShopId, "av_demo_from_video", _fx.AvpkgPath, EngineType.UltralightOnnx, null, new string('b', 64));
        var avatar = (await w.Repo.GetAvatarForShopAsync(w.ShopId))!;
        await room.LoadAvatarAsync(avatar, EngineFixture.ShopUid);

        // Chống giả mạo shop ở tầng Engine: cố nạp cùng .avpkg với expected_bound_shop_id giả sẽ bị từ chối
        var ex = await Assert.ThrowsAsync<EngineRejectedException>(() =>
            hub.SendAndWaitAckAsync(new LoadAvatarCommand
            {
                AvpkgPath = _fx.AvpkgPath, Engine = EngineType.UltralightOnnx, ExpectedBoundShopId = "shopee_vn_999",
            }));
        Assert.Equal(EngineErrorCode.AvpkgShopMismatch, ex.Code);

        await hub.SendAndWaitAckAsync(new PrecacheAudioCommand
        {
            CacheDir = "pcm_cache", Overwrite = false,
            Items = new() { new PrecacheItem { Kind = PrecacheKind.Filler, RefId = "filler_check_size_01", TextNormalized = "Dạ anh chị đợi em một nhịp nha!" } },
        });
        await room.StartBroadcastAsync(new StreamCredentials("rtmp://dry.run/live", "dry"), null);

        // Biến thể 0
        Assert.Equal(0, await room.RotateBaseScriptVariantAsync(sku.Id, 3, 0));
        await TestWait.UntilAsync(() => { lock (events) return events.Any(e => e.SentenceId == "pin3_v0_s1" && e.Phase == SpeechPhase.Started); },
            TimeSpan.FromSeconds(10));

        // Bình luận P0 xen giữa
        cdp.Raise("Network.webSocketFrameReceived", new JsonObject
        {
            ["response"] = new JsonObject
            {
                ["opcode"] = 1,
                ["payloadData"] = """{"msg_id":"w_rot","username":"anh_minh_89","content":"1m75 72kg có bụng thích mặc rộng lấy mã 3 màu đen"}""",
            },
        });

        await TestWait.UntilAsync(() => { lock (events) return events.Any(e => e.Source == SpeechSource.Interrupt && e.Phase == SpeechPhase.Started); },
            TimeSpan.FromSeconds(25));
        // Đổi sang biến thể 1 cho lượt nền kế tiếp
        Assert.Equal(1, await room.RotateBaseScriptVariantAsync(sku.Id, 3, 1));
        await TestWait.UntilAsync(() => { lock (events) return events.Any(e => e.SentenceId == "pin3_v1_s1" && e.Phase == SpeechPhase.Started); },
            TimeSpan.FromSeconds(25));
        // Thử Director Whisper
        await room.DirectorWhisperAsync("Cả nhà bấm giỏ hàng nhận mã giảm giá nha!");
        await TestWait.UntilAsync(() => { lock (events) return events.Any(e => e.Source == SpeechSource.DirectorWhisper && e.Phase == SpeechPhase.Finished); },
            TimeSpan.FromSeconds(15));

        lock (events)
        {
            var seq = events.Select(e => (e.Source, e.Phase, e.SentenceId)).ToList();
            var iV0Fin = seq.IndexOf((SpeechSource.BaseScript, SpeechPhase.Finished, "pin3_v0_s1"));
            var iFilSt = seq.IndexOf((SpeechSource.Filler, SpeechPhase.Started, "filler_check_size_01"));
            var iIntSt = seq.IndexOf((SpeechSource.Interrupt, SpeechPhase.Started, null));
            var iV1St = seq.IndexOf((SpeechSource.BaseScript, SpeechPhase.Started, "pin3_v1_s1"));
            Assert.True(iV0Fin >= 0 && iFilSt > iV0Fin && iIntSt > iFilSt && iV1St > iIntSt, "thứ tự chuyển câu sai");
        }
        await TestWait.UntilAsync(() => { lock (pinTimes) return pinTimes.Count >= 1; }, TimeSpan.FromSeconds(10));
        var analytics = await w.Repo.GetSkuAnalyticsAsync(w.ShopId);
        Assert.Contains(analytics, a => a.PinIndex == 3 && a.P0Count >= 1);

        await room.StopBroadcastAsync();
        await room.ShutdownEngineAsync();
        Assert.Equal(0, await engine.WaitForExitAsync(TimeSpan.FromSeconds(15)));
    }

    [Avalonia.Headless.XUnit.AvaloniaFact]
    public void Gate6_avalonia_ui_creates_and_disposes_cleanly_without_leak()
    {
        var db = Path.Combine(Path.GetTempPath(), $"avlive_ui_{Guid.NewGuid():N}", "studio.db");
        try
        {
            var paths = new AppPaths(Path.GetDirectoryName(db));
            var warmup = new Studio.App.UI.MainWindow(db, paths);
            warmup.Show();
            Avalonia.Threading.Dispatcher.UIThread.RunJobs();
            Assert.Contains("Zero-OBS", warmup.Title);
            warmup.Close();

            GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect();
            var before = Process.GetCurrentProcess().HandleCount;
            for (var i = 0; i < 4; i++)
            {
                var win = new Studio.App.UI.MainWindow(db, paths);
                win.Show();
                Avalonia.Threading.Dispatcher.UIThread.RunJobs();
                Assert.Contains("Zero-OBS", win.Title);
                win.Close();
            }
            GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect();
            Assert.InRange(Process.GetCurrentProcess().HandleCount - before, -50, 120);
        }
        finally
        {
            Microsoft.Data.Sqlite.SqliteConnection.ClearAllPools();
            try { Directory.Delete(Path.GetDirectoryName(db)!, true); } catch (IOException) { /* SQLite WAL */ }
        }
    }
}
