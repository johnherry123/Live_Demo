using System.Diagnostics;
using System.Text.Json;
using Studio.App.Brain;
using Studio.App.Cdp;
using Studio.App.Infrastructure;
using Studio.App.Ipc;
using Studio.App.Persistence;
using Studio.App.Preview;
using Studio.Contracts;
using Studio.Contracts.Ipc;
using Studio.Contracts.Preview;
using Xunit;
using System.Text.Json.Nodes;
using Microsoft.Extensions.Time.Testing;

namespace Studio.App.Tests;

/// <summary>Dựng 1 gói .avpkg thật (~500 MB, 60 khung/state) một lần cho toàn bộ test tích hợp rồi xoá.</summary>
public sealed class EngineFixture : IAsyncLifetime
{
    public const string ShopUid = "shopee_vn_882910";
    public string WorkDir { get; } = Path.Combine(Path.GetTempPath(), "avlive_it_" + Guid.NewGuid().ToString("N")[..8]);
    public string AvpkgPath => Path.Combine(WorkDir, "av.avpkg");
    public string PythonExe { get; } = AppPaths.ResolveVenvPython(TestPaths.RepoRoot);
    public string EngineDir { get; } = Path.Combine(TestPaths.RepoRoot, "src", "Broadcast.Engine");
    public string SourceVideo { get; } = Path.Combine(TestPaths.RepoRoot, "assets", "video", "_synthetic_test", "synthetic_raw.mp4");
    public string? SkipReason { get; private set; }

    public async Task InitializeAsync()
    {
        Directory.CreateDirectory(WorkDir);
        if (!File.Exists(PythonExe)) { SkipReason = $"thiếu {PythonExe}"; return; }
        if (!File.Exists(SourceVideo)) { SkipReason = $"thiếu {SourceVideo}"; return; }
        var psi = new ProcessStartInfo(PythonExe,
            $"\"{Path.Combine(TestPaths.RepoRoot, "tools", "engine_make_avpkg.py")}\" --video \"{SourceVideo}\" --out \"{AvpkgPath}\" --shop {ShopUid} --frames 60")
        {
            RedirectStandardError = true, RedirectStandardOutput = true, UseShellExecute = false, CreateNoWindow = true,
        };
        using var p = Process.Start(psi)!;
        var err = await p.StandardError.ReadToEndAsync();
        await p.WaitForExitAsync();
        if (p.ExitCode != 0) throw new InvalidOperationException("Không dựng được .avpkg: " + err);
    }

    public Task DisposeAsync()
    {
        try { Directory.Delete(WorkDir, true); } catch (IOException) { /* WAL/handle còn giữ: dọn sau */ }
        return Task.CompletedTask;
    }
}

[CollectionDefinition("engine")]
public sealed class EngineCollection : ICollectionFixture<EngineFixture> { }

/// <summary>CỔNG 4 + 5 — tích hợp đầu cuối với Broadcast.Engine THẬT (Python, CPU, dry-run sink).</summary>
[Collection("engine")]
public class EngineIntegrationTests
{
    private readonly EngineFixture _fx;
    public EngineIntegrationTests(EngineFixture fx) => _fx = fx;

    private static string OutDir()
    {
        var d = Path.Combine(TestPaths.RepoRoot, "artifacts");
        Directory.CreateDirectory(d);
        return d;
    }

    private Task<EngineProcessHost> StartEngineAsync(bool dryRun, string? extra = null) =>
        EngineProcessHost.StartAsync(new EngineLaunchOptions(_fx.PythonExe, _fx.EngineDir, "cpu",
            dryRun ? Path.Combine(_fx.WorkDir, $"out_{Guid.NewGuid():N}.flv") : null, _fx.WorkDir, extra, TimeSpan.FromSeconds(40)));

    private static EngineHandshakeInfo Info(string dataRoot) => new(1, EngineFixture.ShopUid, dataRoot);

    private static List<BaseSentence> Sentences() => new()
    {
        new BaseSentence { SentenceId = "pin3_s1", TextNormalized = "Chào cả nhà, em giới thiệu mã số ba áo polo basic nè.", EstDurationMs = 3500 },
        new BaseSentence { SentenceId = "pin3_s2", TextNormalized = "Chất cotton co giãn bốn chiều, mặc cả ngày không bí nha.", EstDurationMs = 3500 },
        new BaseSentence { SentenceId = "pin3_s3", TextNormalized = "Anh chị bấm vào giỏ hàng săn voucher giúp em nhé.", EstDurationMs = 3500 },
    };

    [Fact]
    public async Task Gate4_end_to_end_sequence_over_real_websocket_and_shared_memory()
    {
        Assert.Null(_fx.SkipReason);
        await using var engine = await StartEngineAsync(dryRun: true);
        await using var hub = new EngineWebSocketHub(engine.Uri, engine.AuthToken, Info(_fx.WorkDir)) { HeartbeatInterval = TimeSpan.FromMilliseconds(500) };
        var stats = new List<EngineStatsEvent>();
        var speech = new List<SpeechProgressEvent>();
        var errors = new List<EngineErrorEvent>();
        hub.StatsReceived += s => { lock (stats) stats.Add(s); };
        hub.SpeechProgress += s => { lock (speech) speech.Add(s); };
        hub.EngineError += e => { lock (errors) errors.Add(e); };

        var sw = Stopwatch.StartNew();
        var ok = await hub.ConnectAsync();
        var handshakeMs = sw.Elapsed.TotalMilliseconds;
        Assert.Equal(PreviewHeader.ShmName(EngineFixture.ShopUid), ok.PreviewShmName);

        // 1) LOAD_AVATAR  2) (SYNC_BASE_PLAYLIST) SET_BASE_SCRIPT  3) START_BROADCAST (dry-run sink)
        await hub.SendAndWaitAckAsync(new LoadAvatarCommand { AvpkgPath = _fx.AvpkgPath, Engine = EngineType.UltralightOnnx, ExpectedBoundShopId = EngineFixture.ShopUid },
            default, TimeSpan.FromSeconds(60));
        var precache = hub.WaitForAsync<PrecacheResultEvent>(r => r.BatchDone, TimeSpan.FromSeconds(30));
        await hub.SendAndWaitAckAsync(new PrecacheAudioCommand
        {
            CacheDir = "pcm_cache", Overwrite = false,
            Items = new() { new PrecacheItem { Kind = PrecacheKind.Filler, RefId = "filler_check_size_01", TextNormalized = "Dạ anh chị đợi em một nhịp em lên mã này liền nha!" } },
        });
        Assert.True((await precache).Results.All(r => r.Ok));
        await hub.SendAndWaitAckAsync(new SetBaseScriptCommand { PinIndex = 3, Loop = true, ReplaceExisting = true, Sentences = Sentences() });
        await hub.SendAndWaitAckAsync(new StartBroadcastCommand
        {
            RtmpUrl = "rtmp://dry.run/live", StreamKey = "dry_run_key", Video = VideoSettings.Default, Audio = AudioSettings.Default,
            Bgm = new BgmSettings { GainDb = -26 }, Reconnect = ReconnectPolicy.Default,
        }, default, TimeSpan.FromSeconds(30));

        using var reader = await OpenPreviewAsync(ok.PreviewShmName, _fx.WorkDir);

        // 4) sau 2 giây bắn ngắt lời P0 (pin 3)
        await Task.Delay(2000);
        var started = hub.WaitForAsync<SpeechProgressEvent>(e => e.Source == SpeechSource.Interrupt && e.Phase == SpeechPhase.Started, TimeSpan.FromSeconds(25));
        var sendAt = Stopwatch.StartNew();
        var ack = await hub.SendAndWaitAckAsync(new EnqueueInterruptSpeechCommand
        {
            TraceId = "cmt_20261222_00918", Priority = InterruptPriority.P0, FillerWavId = "filler_check_size_01",
            TtsTextNormalized = "Dạ anh Minh cao một mét bảy lăm nặng bảy mươi hai ký mặc sai ích lờ là chuẩn đẹp luôn nha!",
            AvatarState = AvatarState.SpeakingNormal,
            SceneOverlay = new SceneOverlay { ActivePinIndex = 3, ShowSizeChart = false, PriceBadgeText = "599.000đ", HighlightViewer = "@anh_minh_89" },
        });
        var ackMs = sendAt.Elapsed.TotalMilliseconds;
        var sp = await started;

        Assert.Equal(AckStatus.Ok, ack.Status);
        Assert.Equal(SpeechSource.Interrupt, sp.Source);
        Assert.Equal(3, sp.PinIndex);                        // ON_SPEECH_STARTED(source=INTERRUPT, pin_index=3)

        // 5) nhịp tim + preview trong ~8 giây tổng
        await Task.Delay(Math.Max(0, 8000 - (int)sw.ElapsedMilliseconds));
        EngineStatsEvent last;
        lock (stats) last = stats.Last();
        Assert.Equal(0, last.FramesDropped);                 // ON_ENGINE_HEARTBEAT: dropped_frames == 0
        Assert.InRange(last.FpsActual, 24.0, 26.0);
        Assert.Empty(errors);

        var frame = ReadAnyFrame(reader);
        Assert.NotNull(frame);                                  // TryReadNextFrame() != null
        Assert.True(frame!.Width > 0 && frame.Height > 0);
        Assert.True(HasContent(frame), "ảnh preview toàn một màu: compositor không vẽ gì");
        var fillerStarted = speech.Any(s => s.Source == SpeechSource.Filler && s.Phase == SpeechPhase.Started);

        await hub.SendAndWaitAckAsync(new StopBroadcastCommand { Reason = "test" });
        await hub.SendAndWaitAckAsync(new ShutdownCommand { GraceMs = 2000 });
        var exit = await engine.WaitForExitAsync(TimeSpan.FromSeconds(15));
        Assert.Equal(0, exit);

        EngineStatsEvent[] snapshot;
        lock (stats) snapshot = stats.ToArray();
        File.WriteAllText(Path.Combine(OutDir(), "gate4_metrics.json"), JsonSerializer.Serialize(new
        {
            profile = engine.Profile,
            handshake_ms = Math.Round(handshakeMs, 1),
            interrupt_ack_ms = Math.Round(ackMs, 1),
            heartbeat_rtt_ms = Math.Round(hub.LastRoundTripMs, 2),
            speech_started_latency_ms = sp.LatencyMs,
            filler_started = fillerStarted,
            preview = new { frame.Width, frame.Height },
            stats_samples = snapshot.Length,
            fps_actual = snapshot.Select(s => s.FpsActual).Where(f => f > 0).DefaultIfEmpty(0).Average(),
            frame_drift_ms_p99_max = snapshot.Select(s => s.FrameDriftMsP99).DefaultIfEmpty(0).Max(),
            frames_dropped_max = snapshot.Select(s => s.FramesDropped).DefaultIfEmpty(0).Max(),
            nvenc_bitrate_kbps_last = last.NvencBitrateKbps,
            engine_exit_code = exit,
        }, new JsonSerializerOptions { WriteIndented = true }));
    }

    private static async Task<SharedMemoryPreviewReader> OpenPreviewAsync(string name, string dataRoot)
    {
        var deadline = DateTime.UtcNow.AddSeconds(10);
        while (!SharedMemoryPreviewReader.Exists(name, dataRoot))
        {
            if (DateTime.UtcNow > deadline) throw new TimeoutException($"Mapping {name} không xuất hiện.");
            await Task.Delay(100);
        }
        return new SharedMemoryPreviewReader(name, dataRoot);
    }

    private static PreviewFrame? ReadAnyFrame(SharedMemoryPreviewReader reader)
    {
        var deadline = DateTime.UtcNow.AddSeconds(5);
        while (DateTime.UtcNow < deadline)
        {
            var f = reader.TryReadNextFrame();
            if (f is not null) return f;
            Thread.Sleep(20);
        }
        return null;
    }

    private static bool HasContent(PreviewFrame frame)
    {
        var px = frame.BgraPixels;
        if (px.Length < 4) return false;
        byte b0 = px[0], g0 = px[1], r0 = px[2], a0 = px[3];
        for (var y = 0; y < frame.Height; y += 16)
        {
            var rowStart = y * frame.Stride;
            for (var x = 0; x < frame.Width; x += 16)
            {
                var i = rowStart + x * 4;
                if (i + 3 >= px.Length) continue;
                if (px[i] != b0 || px[i + 1] != g0 || px[i + 2] != r0 || px[i + 3] != a0) return true;
            }
        }
        return false;
    }

    [Fact]
    public async Task Gate4b_full_pipeline_comment_to_voice_with_real_engine()
    {
        Assert.Null(_fx.SkipReason);
        await using var w = await TestWorld.CreateAsync();
        await using var engine = await StartEngineAsync(dryRun: true);
        await using var hub = new EngineWebSocketHub(engine.Uri, engine.AuthToken, Info(_fx.WorkDir));
        var ok = await hub.ConnectAsync();
        await hub.SendAndWaitAckAsync(new LoadAvatarCommand { AvpkgPath = _fx.AvpkgPath, Engine = EngineType.UltralightOnnx, ExpectedBoundShopId = EngineFixture.ShopUid },
            default, TimeSpan.FromSeconds(60));
        await hub.SendAndWaitAckAsync(new SetBaseScriptCommand { PinIndex = 3, Loop = true, ReplaceExisting = true, Sentences = Sentences() });
        await hub.SendAndWaitAckAsync(new StartBroadcastCommand
        {
            RtmpUrl = "rtmp://dry.run/live", StreamKey = "k", Video = VideoSettings.Default, Audio = AudioSettings.Default,
            Bgm = new BgmSettings { GainDb = -26 }, Reconnect = ReconnectPolicy.Default,
        }, default, TimeSpan.FromSeconds(30));

        // Shopee giả (CDP) + LLM giả có kịch bản; mọi thứ còn lại là thật: SQLite, batcher, guardrails, IPC, Engine
        var cdp = new FakeCdpSession();
        var realTime = TimeProvider.System;
        var bridge = new ShopeeCdpBridge(cdp, realTime, new ActionThrottle(realTime));
        await bridge.StartAsync();
        const string reply = """
            {"priority":"P0","filler_wav_id":null,"shopee_chat_reply":"@anh_minh_89 Dạ sai XL chuẩn nha, đen hết, ghi tàn còn 5 ạ",
             "pin_product_index":3,"broll_asset_key":null,"show_size_chart":true,
             "spoken_tts_normalized":"Dạ anh Minh cao một mét bảy lăm nặng bảy mươi hai ký mặc sai ích lờ là chuẩn nha! Màu đen hết rồi, em gợi ý màu ghi tàn còn năm chiếc giá năm trăm chín mươi chín cành, anh bấm vào giỏ hàng săn voucher nhé!"}
            """;
        var chatsSent = new List<string>();
        var pins = new List<string>();
        cdp.EvaluateResult = js =>
        {
            if (js.Contains("btn.click")) lock (chatsSent) chatsSent.Add(js);
            if (js.Contains("nth-child")) lock (pins) pins.Add(js);
            return "OK";
        };
        var llm = new ScriptedLlm(reply);
        var brain = new SalesBrainService(w.Repo, llm, w.Guard, hub, bridge, w.ShopId, w.SessionId);
        using var batcher = new CommentTriageBatcher(w.Guard, b => brain.HandleBatchAsync(b));
        await using var room = new LiveRoomCoordinator(w.Repo, hub, bridge, brain, batcher, w.ShopId);
        room.Wire();

        var speechStarted = hub.WaitForAsync<SpeechProgressEvent>(e => e.Source == SpeechSource.Interrupt && e.Phase == SpeechPhase.Started, TimeSpan.FromSeconds(40));
        var t0 = Stopwatch.StartNew();
        // bình luận đến qua khung WebSocket của Shopee (CDP)
        cdp.Raise("Network.webSocketFrameReceived", new JsonObject
        {
            ["response"] = new JsonObject
            {
                ["opcode"] = 1,
                ["payloadData"] = """{"msg_id":"w1","username":"anh_minh_89","content":"1m75 72kg bụng hơi bia mặc mã 3 màu đen"}""",
            },
        });
        var started = await speechStarted;
        var commentToVoiceMs = t0.Elapsed.TotalMilliseconds;

        Assert.Equal(3, started.PinIndex);
        Assert.StartsWith("cmt_", started.TraceId);
        await Task.Delay(300);
        Assert.Single(llm.Requests);                                         // 1 bình luận P0 → đúng 1 lần gọi LLM
        await TestWait.UntilAsync(() => { lock (chatsSent) return chatsSent.Count == 1; }, TimeSpan.FromSeconds(15));   // chat qua throttle
        await TestWait.UntilAsync(() => { lock (pins) return pins.Count >= 1; }, TimeSpan.FromSeconds(15));            // tự ghim mã 3
        var rows = await w.Repo.GetCommentsAsync(w.SessionId);
        Assert.Equal(GuardrailVerdict.Pass, Assert.Single(rows).GuardrailVerdict);

        await hub.SendAndWaitAckAsync(new ShutdownCommand { GraceMs = 1000 });
        Assert.Equal(0, await engine.WaitForExitAsync(TimeSpan.FromSeconds(15)));
        File.WriteAllText(Path.Combine(OutDir(), "gate4b_metrics.json"), JsonSerializer.Serialize(new
        {
            comment_to_engine_speech_started_ms = Math.Round(commentToVoiceMs, 1),
            engine_reported_latency_ms = started.LatencyMs,
            llm_calls = llm.Requests.Count,
            ok.EngineVersion,
        }, new JsonSerializerOptions { WriteIndented = true }));
    }

    // ------------------------------------------------------------------ CỔNG 5
    [Fact]
    public async Task Gate5_unreachable_rtmp_keeps_the_realtime_loop_alive_and_reports_reconnects()
    {
        Assert.Null(_fx.SkipReason);
        await using var engine = await StartEngineAsync(dryRun: false);
        await using var hub = new EngineWebSocketHub(engine.Uri, engine.AuthToken, Info(_fx.WorkDir));
        var states = new List<EngineStateEvent>();
        var stats = new List<EngineStatsEvent>();
        hub.EventReceived += e =>
        {
            if (e is EngineStateEvent s) lock (states) states.Add(s);
            if (e is EngineStatsEvent st) lock (stats) stats.Add(st);
        };
        await hub.ConnectAsync();
        await hub.SendAndWaitAckAsync(new LoadAvatarCommand { AvpkgPath = _fx.AvpkgPath, Engine = EngineType.UltralightOnnx, ExpectedBoundShopId = EngineFixture.ShopUid },
            default, TimeSpan.FromSeconds(60));
        // cổng 1 không có ai nghe → kết nối bị từ chối liên tục
        try
        {
            await hub.SendAndWaitAckAsync(new StartBroadcastCommand
            {
                RtmpUrl = "rtmp://127.0.0.1:1/live", StreamKey = "never_logged_key_123", Video = VideoSettings.Default, Audio = AudioSettings.Default,
                Bgm = new BgmSettings { GainDb = -26 }, Reconnect = new ReconnectPolicy { MinDelayS = 1, MaxDelayS = 3, MaxAttempts = 3 },
            }, default, TimeSpan.FromSeconds(30));
        }
        catch (EngineRejectedException) { /* chấp nhận: Engine từ chối ngay khi không kết nối được */ }

        await Task.Delay(7000);
        lock (stats)
        {
            Assert.NotEmpty(stats);
            // vòng 25 FPS KHÔNG đứng dù đầu ra hỏng: mọi mẫu fps_actual (sau mẫu đầu) vẫn ~25
            Assert.All(stats.Skip(1), s => Assert.InRange(s.FpsActual, 22.0, 27.0));
        }
        lock (states) Assert.Contains(states, s => s.BroadcastState is BroadcastState.Reconnecting or BroadcastState.Failed or BroadcastState.Starting);
        Assert.DoesNotContain("never_logged_key_123", engine.RecentLog);          // stream key không rò vào stderr

        await hub.SendAndWaitAckAsync(new ShutdownCommand { GraceMs = 1000 });
        Assert.Equal(0, await engine.WaitForExitAsync(TimeSpan.FromSeconds(15)));
    }

    [Fact]
    public async Task Gate5_engine_cleanup_leaves_no_orphan_process_after_dispose()
    {
        Assert.Null(_fx.SkipReason);
        int pid;
        await using (var engine = await StartEngineAsync(dryRun: true))
        {
            pid = engine.Pid;
            await using var hub = new EngineWebSocketHub(engine.Uri, engine.AuthToken, Info(_fx.WorkDir));
            await hub.ConnectAsync();
            // thoát đột ngột: KHÔNG gửi SHUTDOWN → DisposeAsync của host phải dọn cả cây tiến trình
        }
        await Task.Delay(500);
        Assert.False(Process.GetProcesses().Any(p => p.Id == pid), "tiến trình Engine còn sót");
    }
}

public static class TestWait
{
    public static async Task UntilAsync(Func<bool> condition, TimeSpan timeout)
    {
        var end = DateTime.UtcNow + timeout;
        while (!condition())
        {
            if (DateTime.UtcNow > end) throw new TimeoutException("Điều kiện chờ không đạt.");
            await Task.Delay(50);
        }
    }
}
