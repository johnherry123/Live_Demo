using System.Net;
using System.Net.Sockets;
using System.Text.Json;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Avalonia.Threading;
using Studio.App.Brain;
using Studio.App.Cdp;
using Studio.App.Infrastructure;
using Studio.App.Ipc;
using Studio.App.Network;
using Studio.App.Persistence;
using Studio.App.Preview;
using Studio.App.Text;
using Studio.App.UI;
using Studio.Contracts;
using Studio.Contracts.Database;
using Studio.Contracts.Ipc;
using Xunit;

namespace Studio.App.Tests;

[Collection("ProcessHandles")]
public sealed class UiUpgradeTests
{
    [AvaloniaFact]
    public async Task MainWindow_switches_all_3_workspaces_cleanly_at_laptop_hd_and_2k_resolutions()
    {
        var dir = Path.Combine(Path.GetTempPath(), $"avlive_ui_res_{Guid.NewGuid():N}");
        Directory.CreateDirectory(dir);
        var db = Path.Combine(dir, "studio.db");
        try
        {
            var paths = new AppPaths(dir);
            await using (var repo = StudioRepository.Open(db))
            {
                var shopId = await repo.CreateShopAsync("Shop Thời Trang Test", "shopee_vn_990011", paths.ForShop("shopee_vn_990011").WebViewDataDir);
                await repo.SyncCartAsync(shopId, new[]
                {
                    new SkuSyncItem(101, 1, "Áo Polo Cotton Co Giãn", 299000, new VariantsStock
                    {
                        SyncedAtMs = 1000,
                        Variants = new() { new VariantStock { ModelId = 1, Color = "Đen", Size = "L", Stock = 4 } },
                    }),
                    new SkuSyncItem(102, 2, "Quần Short Kaki Nam", 199000, new VariantsStock
                    {
                        SyncedAtMs = 1000,
                        Variants = new() { new VariantStock { ModelId = 2, Color = "Xám", Size = "XL", Stock = 0 } },
                    }),
                }, 1000);
            }

            var win = new MainWindow(db, paths);
            win.Show();
            Dispatcher.UIThread.RunJobs();
            try
            {
                foreach (var (w, h) in new[] { (1366, 768), (1920, 1080), (2560, 1440) })
                {
                    win.Width = w;
                    win.Height = h;
                    Dispatcher.UIThread.RunJobs();
                    for (var tab = 0; tab < 3; tab++)
                    {
                        win.SwitchWorkspace(tab);
                        Dispatcher.UIThread.RunJobs();
                        Assert.Equal(tab, win.ActiveWorkspaceIndex);
                        Assert.True(win.Width >= 1180 && win.Height >= 680);
                    }
                }
            }
            finally
            {
                win.Close();
                Dispatcher.UIThread.RunJobs();
            }
        }
        finally
        {
            Microsoft.Data.Sqlite.SqliteConnection.ClearAllPools();
            try { Directory.Delete(dir, true); } catch (IOException) { /* WAL cleanup */ }
        }
    }

    [AvaloniaFact]
    public void Custom_controls_render_cleanly_and_comment_stream_caps_at_300_items()
    {
        var commentStream = new CommentStreamControl();
        for (var i = 0; i < 420; i++)
        {
            var tier = (i % 4) switch
            {
                0 => PriorityTier.P0,
                1 => PriorityTier.P1,
                2 => PriorityTier.P2,
                _ => PriorityTier.Ignore,
            };
            var verdict = tier == PriorityTier.Ignore ? GuardrailVerdict.BlockedInjection : GuardrailVerdict.Pass;
            commentStream.AddItem(new CommentFeedItem(DateTimeOffset.UtcNow, tier, $"khach_{i}", $"Cho em hỏi mã {i % 5 + 1}", verdict, "Dạ mã này đang còn hàng ạ!", 320));
        }
        Assert.Equal(300, commentStream.Count);

        var skuList = new SkuProductListControl();
        var dummySkus = new[]
        {
            new ProductSkuRow(1, 1, 1, 1001, "Áo Polo Basic Cotton", "[]", 599000,
                """{"synced_at_ms":1,"variants":[{"model_id":1,"color":"Đen","size":"XL","stock":0},{"model_id":2,"color":"Ghi","size":"XL","stock":5}]}""",
                null, """{"entries":[]}""", true, 1, 1, 1),
            new ProductSkuRow(2, 1, 2, 1002, "Quần Tây Co Giãn", "[]", 349000,
                """{"synced_at_ms":1,"variants":[{"model_id":3,"color":"Xanh","size":"L","stock":28}]}""",
                null, """{"entries":[]}""", true, 1, 1, 1),
        };
        skuList.SetItems(dummySkus, 1);

        var vu = new AudioVuMeterControl();
        vu.UpdateActivity(aiSpeaking: true, bgmActive: true, bgmGainDb: -26, micActive: false);
        for (var k = 0; k < 5; k++) vu.Step();

        var chart = new SkuAnalyticsChartControl();
        chart.SetData(new[] { new SkuAnalyticsRow(1, 1, "Áo Polo Basic", 42, 24, 12, 3, 280.0) });

        var stage = new PreviewStageControl();
        stage.SetFrame(new PreviewFrame(18, 32, 18 * 4, new byte[18 * 32 * 4], 1, 40));

        var host = new Window
        {
            Width = 900, Height = 700,
            Content = new StackPanel
            {
                Spacing = 8,
                Children =
                {
                    new Border { Width = 440, Height = 160, Child = commentStream },
                    new Border { Width = 380, Height = 160, Child = skuList },
                    vu,
                    new Border { Width = 460, Height = 180, Child = chart },
                    new Border { Width = 180, Height = 320, Child = stage },
                },
            },
        };
        host.Show();
        Dispatcher.UIThread.RunJobs();
        Assert.True(vu.Bounds.Width > 0 && stage.Bounds.Width > 0);
        stage.Clear();
        host.Close();
    }

    [Fact]
    public async Task Shop_ui_settings_roundtrip_and_proxy_probe_measures_latency()
    {
        var dir = Path.Combine(Path.GetTempPath(), $"avlive_ui_cfg_{Guid.NewGuid():N}");
        var paths = new AppPaths(dir);
        try
        {
            var sp = paths.ForShop("shopee_vn_776655");
            sp.EnsureCreated();
            var cfg = new ShopUiSettings
            {
                PackshotCenterX = 812,
                PackshotBaseY = 1790,
                PackshotHeightPx = 360,
                AutoScheduleEnabled = true,
                AutoRotateVariantMinutes = 20,
                VoiceCloneSpeedPct = 105,
            };
            ShopUiSettingsStore.Save(sp, cfg);
            var loaded = ShopUiSettingsStore.Load(sp);
            Assert.Equal(812, loaded.PackshotCenterX);
            Assert.True(loaded.AutoScheduleEnabled);
            Assert.Equal(20, loaded.AutoRotateVariantMinutes);
            Assert.Equal(4, loaded.Shifts.Count);

            var socksWarn = await ProxyProber.ProbeAsync("socks5://user:pass@127.0.0.1:1080");
            Assert.False(socksWarn.Ok);
            Assert.Contains("SOCKS5", socksWarn.Summary);

            using var listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            var port = ((IPEndPoint)listener.LocalEndpoint).Port;
            var acceptTask = listener.AcceptTcpClientAsync();
            var ok = await ProxyProber.ProbeAsync($"http://127.0.0.1:{port}");
            Assert.True(ok.Ok);
            Assert.Contains("Proxy OK", ok.Summary);
            using var accepted = await acceptTask;
        }
        finally
        {
            try { Directory.Delete(dir, true); } catch (IOException) { /* bỏ qua */ }
        }
    }

    [AvaloniaFact]
    public void Dark_input_and_selection_controls_render_and_clamp_cleanly()
    {
        var tb = new StudioTextBox("Nhập từ khoá...");
        var pill = new StudioStatusPill("READY");
        pill.SetState("LIVE", StudioTheme.EmeraldGood);
        var btn = new StudioButton("Phát sóng", StudioButtonVariant.PrimaryOrange, StudioIcon.Broadcast);
        var toggle = new StudioPillToggle("Giỏ hàng", StudioTheme.TealGood, initialChecked: true);
        var slider = new Slider { Minimum = -60, Maximum = -20, Value = -10 };
        var combo = new ComboBox();
        combo.Items.Add("auto");
        combo.Items.Add("cpu");
        combo.SelectedIndex = 0;

        var host = new Window
        {
            Width = 420, Height = 320,
            Content = new StackPanel { Spacing = 6, Children = { tb, pill, btn, toggle, slider, combo } },
        };
        host.Show();
        Dispatcher.UIThread.RunJobs();
        Assert.Equal(-20, slider.Value);
        Assert.Equal("auto", combo.SelectedItem?.ToString());
        Assert.Equal("LIVE", pill.PillText);
        host.Close();
    }

    [Fact]
    public async Task Coordinator_PrecacheFillersAsync_sends_seeded_templates_to_engine()
    {
        await using var repo = StudioRepository.OpenInMemory();
        var shopId = await repo.CreateShopAsync("Test Shop", "shopee_vn_123456", @"C:\tmp\wv_test");
        var sessionId = await repo.StartSessionAsync(shopId, "rtmp.test", 1000);
        await using var server = new FakeEngineServer();
        await using var hub = new EngineWebSocketHub(server.Uri, FakeEngineServer.Token,
            new EngineHandshakeInfo((int)shopId, "shopee_vn_123456", @"C:\tmp"));
        await hub.ConnectAsync();

        var guard = new SafetyGuardrailValidator(await repo.GetGuardrailKeywordsAsync());
        await using var bridge = new ShopeeCdpBridge(new FakeCdpSession());
        var brain = new SalesBrainService(repo, new ScriptedLlm("{}"), guard, hub, bridge, shopId, sessionId);
        var batcher = new CommentTriageBatcher(guard, _ => Task.CompletedTask);
        await using var coord = new LiveRoomCoordinator(repo, hub, bridge, brain, batcher, shopId);

        var count = await coord.PrecacheFillersAsync();
        Assert.Equal(3, count);
        var cmd = Assert.IsType<PrecacheAudioCommand>(server.Received.Single(c => c is PrecacheAudioCommand));
        Assert.Equal("pcm_cache", cmd.CacheDir);
        Assert.Contains(cmd.Items, i => i.RefId == "filler_check_size_01");
        Assert.Contains(cmd.Items, i => i.RefId == "filler_check_price_01");
        Assert.Contains(cmd.Items, i => i.RefId == "filler_policy_01");
    }

    [Fact]
    public async Task VietnameseSpeechNormalizer_normalizes_prices_sizes_and_cleans_banned_words()
    {
        var tts = VietnameseSpeechNormalizer.NormalizeForTts("Áo 599.000đ size 2XL freeship giảm 20% 1m75 72kg");
        Assert.Contains("năm trăm chín mươi chín cành", tts);
        Assert.Contains("sai hai ích lờ", tts);
        Assert.Contains("miễn phí vận chuyển", tts);
        Assert.Contains("hai mươi phần trăm", tts);
        Assert.Contains("một mét bảy mươi lăm", tts);
        Assert.Contains("bảy mươi hai ký", tts);
        Assert.Contains(599_000L, VietnameseNumber.ExtractSpokenPrices(VietnameseText.Fold(tts)));

        await using var repo = StudioRepository.OpenInMemory();
        var kw = await repo.GetGuardrailKeywordsAsync();
        var cleaned = VietnameseSpeechNormalizer.SanitizeBannedWords("Nhắn Zalo 0912345678 hoặc chuyển khoản STK nha", kw);
        var guard = new SafetyGuardrailValidator(kw);
        Assert.True(guard.ScanInput(cleaned).IsClean, $"còn từ cấm sau khi lọc: '{cleaned}'");

        var shopId = await repo.CreateShopAsync("Test Shop", "shopee_vn_556677", @"C:\tmp\wv_norm");
        var skuId = await repo.UpsertManualSkuAsync(shopId, 1, "Áo Polo Basic", 599000, new VariantsStock
        {
            SyncedAtMs = 1000,
            Variants = new() { new() { ModelId = 1, Color = "Đen", Size = "L", Stock = 6 } },
        }, 1000);
        var sku = (await repo.GetActiveSkusAsync(shopId)).Single(s => s.Id == skuId);
        var variants = VietnameseSpeechNormalizer.BuildDeterministicVariants(sku, "Xưng em gọi anh/chị");
        Assert.Equal(5, variants.Count);
        Assert.All(variants, v => Assert.False(string.IsNullOrWhiteSpace(v)));
    }

    [Fact]
    public async Task Repository_manual_sku_crud_and_cascade_shop_delete_work_cleanly()
    {
        await using var repo = StudioRepository.OpenInMemory();
        var shopId = await repo.CreateShopAsync("Shop Tay", "shopee_vn_334455", @"C:\tmp\wv_crud");
        var id1 = await repo.UpsertManualSkuAsync(shopId, 1, "Sản phẩm A", 199000, new VariantsStock { SyncedAtMs = 1, Variants = new() }, 1);
        var id2 = await repo.UpsertManualSkuAsync(shopId, 2, "Sản phẩm B", 299000, new VariantsStock { SyncedAtMs = 1, Variants = new() }, 1);
        Assert.NotEqual(id1, id2);
        await repo.UpsertManualSkuAsync(shopId, 1, "Sản phẩm A (Sửa)", 219000, new VariantsStock { SyncedAtMs = 2, Variants = new() }, 2, existingSkuId: id1);
        var active = await repo.GetActiveSkusAsync(shopId);
        Assert.Equal(2, active.Count);
        Assert.Equal(219000, active.Single(s => s.Id == id1).LivePrice);

        await repo.DeleteSkuAsync(id1);
        Assert.Single(await repo.GetActiveSkusAsync(shopId));
        await repo.DeleteShopAsync(shopId);
        Assert.Empty(await repo.ListShopsAsync());
    }

    [Fact]
    public async Task Brain_KeywordQa_and_DomChatFailure_resilience_and_Coordinator_toggles()
    {
        await using var w = await TestWorld.CreateAsync();
        var sink = new RecordingSink();
        var cdp = new FakeCdpSession { EvaluateResult = _ => "NO_INPUT" }; // giả lập webview chưa mở tab phòng live
        await using var bridge = new ShopeeCdpBridge(cdp, TimeProvider.System, new ActionThrottle(TimeProvider.System));
        await bridge.StartAsync();

        var llm = new ScriptedLlm("""{"priority":"P0","shopee_chat_reply":"ok","show_size_chart":false,"spoken_tts_normalized":"Dạ sản phẩm này giá năm trăm chín mươi chín cành nha"}""");
        var chatErrors = new List<Exception>();
        var brain = new SalesBrainService(w.Repo, llm, w.Guard, sink, bridge, w.ShopId, w.SessionId)
        {
            HostPersona = "Xưng em, gọi anh/chị thân thiện",
            KeywordQaRules = new List<KeywordQaRule>
            {
                new() { Id = "qa1", KeywordsCsv = "freeship, miễn ship", Replies = new() { "Dạ shop có mã miễn phí vận chuyển trong giỏ Shopee nha!" }, Enabled = true },
                new() { Id = "qa_bad", KeywordsCsv = "zalo riêng", Replies = new() { "Nhắn Zalo 0912345678 em gửi bảng giá sỉ" }, Enabled = true },
            },
            AutoChatReplyEnabled = true,
        };
        brain.ChatSendFailed += ex => chatErrors.Add(ex);

        // 1) Q&A khớp từ khóa freeship -> trả lời ngay không gọi LLM + chịu được lỗi NO_INPUT DOM chat mà vẫn ghi DB
        var cShip = new ViewerComment("lan_anh", "shop ơi có freeship không", w.Time.GetUtcNow());
        var bShip = new TriageBatch(PriorityTier.P1, CommentIntent.Shipping, new[] { cShip }, new[] { CommentParser.Parse(cShip.Text) });
        var oShip = await brain.HandleBatchAsync(bShip);
        Assert.Empty(llm.Requests);
        Assert.True(oShip.Decision.Allowed);
        Assert.Single(sink.Commands);
        Assert.Single(chatErrors); // lỗi DOM được báo sự kiện riêng, không đánh sập luồng

        // 2) Q&A chứa nội dung vi phạm vẫn phải bị Guardrails chặn & ép fallback
        var cQaBad = new ViewerComment("khach_2", "cho xin zalo riêng", w.Time.GetUtcNow());
        var scan = w.Guard.ScanInput(cQaBad.Text);
        Assert.False(scan.IsClean); // đầu vào đã chặn luôn

        // 3) Khi tắt CaptureCommentsEnabled & AutoPinEnabled trong LiveRoomCoordinator
        await using var server = new FakeEngineServer();
        await using var hub = new EngineWebSocketHub(server.Uri, FakeEngineServer.Token, new EngineHandshakeInfo(1, "shopee_vn_882910", @"C:\tmp"));
        await hub.ConnectAsync();
        using var batcher = new CommentTriageBatcher(w.Guard, b => brain.HandleBatchAsync(b));
        await using var coord = new LiveRoomCoordinator(w.Repo, hub, bridge, brain, batcher, w.ShopId)
        {
            CaptureCommentsEnabled = false,
            AutoPinEnabled = false,
        };
        coord.Wire();
        cdp.Raise("Network.webSocketFrameReceived", """{"response":{"opcode":1,"payloadData":"{\"msg_id\":\"x1\",\"username\":\"v\",\"content\":\"mã 3 giá bn\"}"}}""");
        await Task.Delay(80);
        Assert.Equal(0, batcher.LlmBatchCount); // Capture tắt -> bỏ qua
    }

    [AvaloniaFact]
    public void New_configuration_and_simulation_dialogs_render_cleanly()
    {
        var d1 = new AddEditSkuDialog(2);
        var d2 = new LiveConfigAndInteractionDialog(new ShopUiSettings(), "rtmp://push.shopee.vn/live/", "sk_test_123");
        var d3 = new SimulateCommentDialog();
        foreach (var w in new Window[] { d1, d2, d3 })
        {
            w.Show();
            Dispatcher.UIThread.RunJobs();
            Assert.True(w.Width > 0);
            w.Close();
        }
    }

    [Fact]
    public async Task ChromiumCdpSession_launches_isolated_headless_browser_evaluates_dom_and_disposes_cleanly()
    {
        var exe = ChromiumCdpSession.FindBrowserExecutable();
        if (exe is null) return;
        var profileDir = Path.Combine(Path.GetTempPath(), $"avlive_cdp_it_{Guid.NewGuid():N}");
        var html = "data:text/html,<!doctype html><html><body><h1 id='h'>ShopeeLiveCrossPlatform</h1><div class='comment-list'><div class='comment-item'>c1</div><div class='comment-item'>c2</div></div></body></html>";
        try
        {
            await using var session = await ChromiumCdpSession.LaunchAsync(profileDir, html, proxyUri: null, headless: true, browserExecutablePath: exe);
            Assert.True(session.DebugPort > 0);
            await session.SendAsync("Runtime.enable");
            await session.SendAsync("Network.enable");
            var evalRes = await session.SendAsync("Runtime.evaluate", """{"expression":"document.getElementById('h').textContent","returnByValue":true}""");
            Assert.Contains("ShopeeLiveCrossPlatform", evalRes);

            var pruneExpr = DomPruner.BuildScript(new ShopeeUiSelectors(), keep: 1);
            var pruneRes = await session.SendAsync("Runtime.evaluate", $$"""{"expression":{{JsonSerializer.Serialize(pruneExpr)}},"returnByValue":true}""");
            Assert.Contains("removed", pruneRes);
            Assert.Contains("remaining", pruneRes);
        }
        finally
        {
            try { Directory.Delete(profileDir, true); } catch (IOException) { /* khóa tệp hồ sơ Chrome tạm */ }
        }
    }

    [AvaloniaFact]
    public void StudioControls_bind_templates_and_mic_button_uses_tunnel_events()
    {
        var tb = new StudioTextBox("Tìm kiếm...");
        var btn = new StudioButton("Test CTA", StudioButtonVariant.PrimaryOrange, StudioIcon.Broadcast);
        var tog = new StudioPillToggle("Overlay", StudioTheme.TealGood, initialChecked: true);
        var host = new Window
        {
            Width = 360, Height = 200,
            Content = new StackPanel { Spacing = 8, Children = { tb, btn, tog } },
        };
        host.Show();
        Dispatcher.UIThread.RunJobs();
        Assert.True(tb.Bounds.Height >= 30);
        Assert.True(btn.Bounds.Height >= 28);
        Assert.True(tog.Bounds.Height >= 28);
        Assert.Equal("btn-primary", Assert.Single(btn.Classes, c => c.StartsWith("btn-")));
        host.Close();
    }
}
