using System.Diagnostics;
using System.IO.MemoryMappedFiles;
using System.Net;
using System.Net.WebSockets;
using System.Text;
using Studio.App.Infrastructure;
using Studio.App.Ipc;
using Studio.App.Persistence;
using Studio.App.Preview;
using Studio.Contracts;
using Studio.Contracts.Ipc;
using Studio.Contracts.Preview;
using Xunit;

namespace Studio.App.Tests;

/// <summary>Engine giả (WebSocket server tối thiểu) để kiểm thử Hub độc lập với Python.</summary>
internal sealed class FakeEngineServer : IAsyncDisposable
{
    private readonly HttpListener _listener = new();
    private readonly CancellationTokenSource _cts = new();
    private readonly Task _loop;
    public const string Token = "tok_0123456789abcdef0123456789abcdef";
    public int Port { get; }
    public List<IpcCommand> Received { get; } = new();
    public bool DropAfterHandshake { get; set; }

    public FakeEngineServer()
    {
        Port = FreePort();
        _listener.Prefixes.Add($"http://127.0.0.1:{Port}/");
        _listener.Start();
        _loop = Task.Run(AcceptLoopAsync);
    }

    private static int FreePort()
    {
        var l = new System.Net.Sockets.TcpListener(IPAddress.Loopback, 0);
        l.Start();
        var p = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        return p;
    }

    public Uri Uri => new($"ws://127.0.0.1:{Port}/");

    private async Task AcceptLoopAsync()
    {
        try
        {
            while (!_cts.IsCancellationRequested)
            {
                var ctx = await _listener.GetContextAsync().ConfigureAwait(false);
                if (!ctx.Request.IsWebSocketRequest) { ctx.Response.StatusCode = 400; ctx.Response.Close(); continue; }
                var ws = (await ctx.AcceptWebSocketAsync(null).ConfigureAwait(false)).WebSocket;
                _ = Task.Run(() => ServeAsync(ws));
            }
        }
        catch (Exception ex) when (ex is HttpListenerException or ObjectDisposedException or OperationCanceledException) { }
    }

    private async Task ServeAsync(WebSocket ws)
    {
        var buf = new byte[64 * 1024];
        try
        {
            while (ws.State == WebSocketState.Open && !_cts.IsCancellationRequested)
            {
                var r = await ws.ReceiveAsync(buf, _cts.Token).ConfigureAwait(false);
                if (r.MessageType == WebSocketMessageType.Close) break;
                var cmd = IpcSerializer.DeserializeCommand(Encoding.UTF8.GetString(buf, 0, r.Count));
                lock (Received) Received.Add(cmd);
                if (cmd is HandshakeCommand h)
                {
                    if (h.AuthToken != Token) { await ws.CloseAsync(WebSocketCloseStatus.PolicyViolation, "auth", _cts.Token); return; }
                    await Send(ws, new HandshakeOkEvent
                    {
                        EngineVersion = "fake", NvencAvailable = false, AvailableEngines = new() { EngineType.UltralightOnnx },
                        PreviewShmName = PreviewHeader.ShmName(h.ShopeeUid), GpuName = "fake",
                    });
                    if (DropAfterHandshake) { ws.Abort(); return; }
                    continue;
                }
                var reject = cmd is LoadAvatarCommand l && l.AvpkgPath.Contains("bad");
                await Send(ws, new AckEvent
                {
                    AckMsgId = cmd.MsgId, TraceId = cmd.TraceId, Status = reject ? AckStatus.Rejected : AckStatus.Ok,
                    ErrorCode = reject ? EngineErrorCode.AvpkgShopMismatch : null, Detail = reject ? "sai shop" : null,
                });
                if (cmd is PingCommand p) await Send(ws, new PongEvent { PingMsgId = p.MsgId });
                if (cmd is EnqueueInterruptSpeechCommand e)
                    await Send(ws, new SpeechProgressEvent
                    {
                        TraceId = e.TraceId, Source = SpeechSource.Interrupt, Phase = SpeechPhase.Started,
                        PinIndex = e.SceneOverlay.ActivePinIndex, LatencyMs = 640,
                    });
            }
        }
        catch (Exception ex) when (ex is WebSocketException or OperationCanceledException or ObjectDisposedException) { }
        finally { ws.Dispose(); }
    }

    private static Task Send(WebSocket ws, IpcEvent e) =>
        ws.SendAsync(IpcSerializer.SerializeToUtf8(e), WebSocketMessageType.Text, true, CancellationToken.None);

    public async ValueTask DisposeAsync()
    {
        await _cts.CancelAsync();
        _listener.Close();
        try { await _loop.WaitAsync(TimeSpan.FromSeconds(3)); } catch (TimeoutException) { }
        _cts.Dispose();
    }
}

[Collection("ProcessHandles")]
public class HubTests
{
    private static EngineHandshakeInfo Info => new(1, "shopee_vn_882910", "D:/data");

    [Fact]
    public async Task Handshake_ack_events_and_clean_dispose()
    {
        await using var server = new FakeEngineServer();
        await using var hub = new EngineWebSocketHub(server.Uri, FakeEngineServer.Token, Info) { HeartbeatInterval = TimeSpan.FromMilliseconds(200) };
        var ok = await hub.ConnectAsync();
        Assert.Equal("avlive_preview_shopee_vn_882910", ok.PreviewShmName);
        Assert.True(hub.IsConnected);

        var ack = await hub.SendAndWaitAckAsync(new SetBgmCommand { GainDb = -26 });
        Assert.Equal(AckStatus.Ok, ack.Status);

        var progress = hub.WaitForAsync<SpeechProgressEvent>(e => e.Phase == SpeechPhase.Started, TimeSpan.FromSeconds(3));
        await hub.SendAsync(new EnqueueInterruptSpeechCommand
        {
            TraceId = "cmt_1", Priority = InterruptPriority.P0, TtsTextNormalized = "xin chào", AvatarState = AvatarState.SpeakingNormal,
            SceneOverlay = new SceneOverlay { ShowSizeChart = false, ActivePinIndex = 3 },
        });
        var sp = await progress;
        Assert.Equal((SpeechSource.Interrupt, 3), (sp.Source, sp.PinIndex));

        await Task.Delay(700);                              // vài nhịp heartbeat
        Assert.True(hub.LastRoundTripMs > 0 && hub.LastRoundTripMs < 500, $"RTT {hub.LastRoundTripMs} ms");
        Assert.Contains(server.Received, c => c is PingCommand);
    }

    [Fact]
    public async Task Rejected_command_raises_typed_exception()
    {
        await using var server = new FakeEngineServer();
        await using var hub = new EngineWebSocketHub(server.Uri, FakeEngineServer.Token, Info);
        await hub.ConnectAsync();
        var ex = await Assert.ThrowsAsync<EngineRejectedException>(() => hub.SendAndWaitAckAsync(
            new LoadAvatarCommand { AvpkgPath = "D:/bad.avpkg", Engine = EngineType.UltralightOnnx, ExpectedBoundShopId = "shopee_vn_1" }));
        Assert.Equal(EngineErrorCode.AvpkgShopMismatch, ex.Code);
    }

    [Fact]
    public async Task Wrong_token_fails_fast_without_leaking_the_connection()
    {
        await using var server = new FakeEngineServer();
        await using var hub = new EngineWebSocketHub(server.Uri, "wrong_token_wrong_token_wrong_token_00", Info);
        await Assert.ThrowsAnyAsync<Exception>(() => hub.ConnectAsync());
        Assert.False(hub.IsConnected);
    }

    [Fact]
    public async Task Invalid_outgoing_command_is_refused_before_hitting_the_wire()
    {
        await using var server = new FakeEngineServer();
        await using var hub = new EngineWebSocketHub(server.Uri, FakeEngineServer.Token, Info);
        await hub.ConnectAsync();
        await Assert.ThrowsAsync<ContractViolationException>(() => hub.SendAsync(new SetBgmCommand { GainDb = -3 }));
    }

    [Fact]
    public async Task Disconnect_is_signalled_and_pending_acks_fail()
    {
        await using var server = new FakeEngineServer { DropAfterHandshake = true };
        await using var hub = new EngineWebSocketHub(server.Uri, FakeEngineServer.Token, Info);
        var dropped = new TaskCompletionSource();
        hub.Disconnected += _ => dropped.TrySetResult();
        await hub.ConnectAsync();
        await dropped.Task.WaitAsync(TimeSpan.FromSeconds(5));
        await Assert.ThrowsAnyAsync<Exception>(() => hub.SendAndWaitAckAsync(new PingCommand(), default, TimeSpan.FromSeconds(1)));
    }

    [Fact]
    public async Task Repeated_connect_dispose_cycles_do_not_leak_threads_or_handles()
    {
        await using var server = new FakeEngineServer();
        GC.Collect(); GC.WaitForPendingFinalizers();
        var baseThreads = Process.GetCurrentProcess().Threads.Count;
        var baseHandles = Process.GetCurrentProcess().HandleCount;
        for (var i = 0; i < 25; i++)
        {
            await using var hub = new EngineWebSocketHub(server.Uri, FakeEngineServer.Token, Info);
            await hub.ConnectAsync();
            await hub.SendAndWaitAckAsync(new PingCommand());
        }
        await Task.Delay(500);
        GC.Collect(); GC.WaitForPendingFinalizers();
        Assert.InRange(Process.GetCurrentProcess().Threads.Count - baseThreads, -5, 12);
        Assert.InRange(Process.GetCurrentProcess().HandleCount - baseHandles, -50, 150);
    }
}

[Collection("ProcessHandles")]
public class PreviewReaderTests
{
    private static (MemoryMappedFile Mmf, FileStream? Fs) CreateMapping(string name, PreviewHeader h, string? forceFileRoot = null)
    {
        if (forceFileRoot is not null || !OperatingSystem.IsWindows())
        {
            var path = AppPaths.GetShmFilePath(name, forceFileRoot);
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            var fs = new FileStream(path, FileMode.Create, FileAccess.ReadWrite, FileShare.ReadWrite | FileShare.Delete);
            fs.SetLength((long)h.TotalSize);
            return (MemoryMappedFile.CreateFromFile(fs, null, (long)h.TotalSize, MemoryMappedFileAccess.ReadWrite, HandleInheritability.None, leaveOpen: true), fs);
        }
        return (MemoryMappedFile.CreateNew(name, (long)h.TotalSize), null);
    }

    private static void WriteFrame(MemoryMappedFile mmf, PreviewHeader h, byte b, ulong seq)
    {
        using var v = mmf.CreateViewAccessor(0, (long)h.TotalSize);
        var slot = (uint)(seq % h.SlotCount);
        var pixels = new byte[h.SlotSize];
        for (var i = 0; i < pixels.Length; i += 4) { pixels[i] = b; pixels[i + 1] = (byte)(b + 1); pixels[i + 2] = (byte)(b + 2); pixels[i + 3] = 255; }
        v.WriteArray((long)h.SlotOffset(slot), pixels, 0, pixels.Length);
        v.WriteArray(0, (h with { FrameSeq = seq, FramePtsMs = seq * 40, LatestSlot = slot }).Pack(), 0, 64);
    }

    [Fact]
    public void Reads_valid_frame_only_once_per_frame_and_returns_null_before_first_frame()
    {
        var name = $"avlive_test_{Guid.NewGuid():N}";
        var h = new PreviewHeader(36, 64, 2);
        var (mmf, fs) = CreateMapping(name, h);
        try
        {
            using (var v = mmf.CreateViewAccessor()) v.WriteArray(0, h.Pack(), 0, 64);       // header khởi tạo, chưa có khung

            using var reader = new SharedMemoryPreviewReader(name);
            Assert.Null(reader.TryReadNextFrame());

            WriteFrame(mmf, h, 10, 1);
            var f1 = reader.TryReadNextFrame();
            Assert.NotNull(f1);
            Assert.Equal((36, 64), (f1!.Width, f1.Height));
            var idx = (5 * f1.Stride) + (5 * 4);
            Assert.Equal((10, 11, 12, 255), (f1.BgraPixels[idx], f1.BgraPixels[idx + 1], f1.BgraPixels[idx + 2], f1.BgraPixels[idx + 3]));
            Assert.Null(reader.TryReadNextFrame());                        // chưa có khung mới

            WriteFrame(mmf, h, 50, 2);
            var f2 = reader.TryReadNextFrame();
            Assert.NotNull(f2);
            Assert.Equal(50, f2!.BgraPixels[0]);
        }
        finally { mmf.Dispose(); fs?.Dispose(); }
    }

    [Fact]
    public void Reads_file_backed_shm_frame_cleanly_for_macos_and_posix()
    {
        var root = Path.Combine(Path.GetTempPath(), $"avlive_shm_root_{Guid.NewGuid():N}");
        var name = $"avlive_posix_{Guid.NewGuid():N}";
        var h = new PreviewHeader(36, 64, 2);
        var (mmf, fs) = CreateMapping(name, h, forceFileRoot: root);
        try
        {
            using (var v = mmf.CreateViewAccessor()) v.WriteArray(0, h.Pack(), 0, 64);
            Assert.True(SharedMemoryPreviewReader.Exists(name, root));
            using var reader = new SharedMemoryPreviewReader(name, root);
            WriteFrame(mmf, h, 77, 1);
            var frame = reader.TryReadNextFrame();
            Assert.NotNull(frame);
            Assert.Equal((77, 78, 79, 255), (frame!.BgraPixels[0], frame.BgraPixels[1], frame.BgraPixels[2], frame.BgraPixels[3]));
        }
        finally
        {
            mmf.Dispose(); fs?.Dispose();
            try { Directory.Delete(root, true); } catch (IOException) { }
        }
    }

    [Fact]
    public void Missing_mapping_is_reported_and_uninitialised_mapping_is_not_a_crash()
    {
        Assert.False(SharedMemoryPreviewReader.Exists("avlive_does_not_exist_" + Guid.NewGuid().ToString("N")));
        var name = $"avlive_test_{Guid.NewGuid():N}";
        var (mmf, fs) = CreateMapping(name, new PreviewHeader(16, 16, 2)); // size >= 4096
        try
        {
            using (var v = mmf.CreateViewAccessor()) v.WriteArray(0, new byte[64], 0, 64); // toàn số 0 = Engine chưa ghi header
            using var reader = new SharedMemoryPreviewReader(name);
            Assert.Null(reader.TryReadNextFrame());
        }
        finally { mmf.Dispose(); fs?.Dispose(); }
    }

    [Fact]
    public void Disposed_reader_throws_and_many_reads_reusing_buffer_do_not_leak_handles()
    {
        var name = $"avlive_test_{Guid.NewGuid():N}";
        var h = new PreviewHeader(36, 64, 2);
        var (mmf, fs) = CreateMapping(name, h);
        try
        {
            var reader = new SharedMemoryPreviewReader(name);
            byte[]? scratch = null;
            GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect();
            var before = Process.GetCurrentProcess().HandleCount;
            for (ulong i = 1; i <= 300; i++)
            {
                WriteFrame(mmf, h, (byte)(i % 200), i);
                var f = reader.TryReadNextFrame(ref scratch);
                Assert.NotNull(f);
            }
            GC.Collect(); GC.WaitForPendingFinalizers();
            Assert.InRange(Process.GetCurrentProcess().HandleCount - before, -50, 60);
            reader.Dispose();
            Assert.Throws<ObjectDisposedException>(() => reader.TryReadNextFrame());
        }
        finally { mmf.Dispose(); fs?.Dispose(); }
    }

    [Fact]
    public async Task Preview_header_rejects_corrupt_geometry_and_concurrent_seqlock_has_zero_tearing()
    {
        var bad = new PreviewHeader(36, 64, 2).Pack();
        bad[8] = bad[9] = bad[10] = bad[11] = 0; // Width = 0
        Assert.Throws<InvalidDataException>(() => PreviewHeader.Unpack(bad));

        var badSlot = new PreviewHeader(36, 64, 2, LatestSlot: 5).Pack();
        Assert.Throws<InvalidDataException>(() => PreviewHeader.Unpack(badSlot));

        var name = $"avlive_tear_{Guid.NewGuid():N}";
        var h = new PreviewHeader(48, 48, 2);
        var (mmf, fs) = CreateMapping(name, h);
        using (var v = mmf.CreateViewAccessor()) v.WriteArray(0, h.Pack(), 0, 64);
        using var reader = new SharedMemoryPreviewReader(name);
        using var stop = new CancellationTokenSource();
        var writerTask = Task.Run(() =>
        {
            using var v = mmf.CreateViewAccessor(0, (long)h.TotalSize);
            var pixels = new byte[h.SlotSize];
            ulong seq = 0;
            while (!stop.IsCancellationRequested)
            {
                seq++;
                var slot = (uint)(seq % h.SlotCount);
                byte val = (byte)((seq % 200) + 1);
                for (var i = 0; i < pixels.Length; i += 4)
                {
                    pixels[i] = val; pixels[i + 1] = val; pixels[i + 2] = val; pixels[i + 3] = 255;
                }
                v.WriteArray((long)h.SlotOffset(slot), pixels, 0, pixels.Length);
                Thread.MemoryBarrier();
                v.WriteArray(0, (h with { FrameSeq = seq, FramePtsMs = seq * 40, LatestSlot = slot }).Pack(), 0, 64);
            }
        });

        try
        {
            var reads = 0;
            var torn = 0;
            var deadline = DateTime.UtcNow.AddMilliseconds(800);
            while (DateTime.UtcNow < deadline || reads < 40)
            {
                var f = reader.TryReadNextFrame();
                if (f is null) { Thread.Sleep(1); continue; }
                reads++;
                var lastIdx = (f.Height - 1) * f.Stride + (f.Width - 1) * 4;
                if (f.BgraPixels[0] != f.BgraPixels[lastIdx] || f.BgraPixels[1] != f.BgraPixels[lastIdx + 1]) torn++;
            }
            Assert.True(reads >= 40, $"chỉ đọc được {reads} khung");
            Assert.Equal(0, torn);
        }
        finally
        {
            stop.Cancel();
            await writerTask;
            mmf.Dispose();
            fs?.Dispose();
        }
    }
}

public class RepositoryResourceTests
{
    [Fact]
    public async Task Repository_disposes_connection_and_rejects_use_afterwards()
    {
        var repo = StudioRepository.OpenInMemory();
        await repo.CreateShopAsync("s", "shopee_vn_1", "p1");
        await repo.DisposeAsync();
        await Assert.ThrowsAsync<ObjectDisposedException>(() => repo.ListShopsAsync());
    }

    [Fact]
    public async Task Concurrent_access_is_serialised_safely()
    {
        await using var w = await TestWorld.CreateAsync();
        var tasks = Enumerable.Range(0, 60).Select(i => w.Repo.InsertCommentAsync(w.SessionId, $"cmt_par_{i}", "v", "t", Contracts.PriorityTier.P2, 1));
        await Task.WhenAll(tasks);
        Assert.Equal(60, (await w.Repo.GetCommentsAsync(w.SessionId)).Count);
    }

    [Fact]
    public async Task Cart_sync_upserts_preserves_seller_config_and_deactivates_missing_items()
    {
        await using var w = await TestWorld.CreateAsync();
        var before = (await w.Repo.GetSkuByPinAsync(w.ShopId, 3))!;
        var newStock = new Contracts.Database.VariantsStock { SyncedAtMs = 5, Variants = new() { new Contracts.Database.VariantStock { ModelId = 1, Color = "Đen", Size = "XL", Stock = 7 } } };

        await w.Repo.SyncCartAsync(w.ShopId, new[] { new SkuSyncItem(1001, 1, "Áo polo basic v2", 549000, newStock) }, 1_800_000_000_000);

        Assert.Null(await w.Repo.GetSkuByPinAsync(w.ShopId, 3));                 // pin đã đổi sang 1
        var after = (await w.Repo.GetSkuByPinAsync(w.ShopId, 1))!;
        Assert.Equal(before.Id, after.Id);                                       // cùng bản ghi (upsert)
        Assert.Equal(549000, after.LivePrice);
        Assert.Equal(7, after.VariantsStock.Variants[0].Stock);
        Assert.NotNull(after.SizeRulesJson);                                     // cấu hình seller được giữ
        Assert.Single(await w.Repo.GetActiveSkusAsync(w.ShopId));                // item 1002 bị vô hiệu hoá
    }
}
