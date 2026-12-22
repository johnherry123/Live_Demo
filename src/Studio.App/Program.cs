using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using Avalonia;
using Studio.App.Infrastructure;
using Studio.Contracts;
using Studio.Contracts.Avpkg;
using Studio.Contracts.Database;
using Studio.Contracts.Ipc;
using Studio.Contracts.Json;
using Studio.Contracts.Llm;
using Studio.Contracts.Persistence;
using Studio.Contracts.Preview;

namespace Studio.App;

public static class Program
{
    private static readonly JsonSerializerOptions Pretty = new()
    {
        WriteIndented = true,
        TypeInfoResolver = new System.Text.Json.Serialization.Metadata.DefaultJsonTypeInfoResolver(),
    };

    internal static string? StartupDbPath { get; private set; }

    /// <summary>
    /// Điểm vào đa nền tảng (macOS &amp; Windows):
    ///   Studio.App [--ui] [--db &lt;đường dẫn&gt;]  mở ứng dụng Desktop Avalonia UI (mặc định khi chạy trực tiếp)
    ///   Studio.App --db &lt;đường dẫn&gt;           chỉ khởi tạo/migrate CSDL ở chế độ CLI
    ///   Studio.App --dump-contracts             in tên thuộc tính JSON của mọi hợp đồng IPC (cho tests/verify_all.py)
    ///   Studio.App --dump-preview-header        in hex header Preview SHM mẫu
    ///   Studio.App --emit-ipc-samples &lt;thư mục&gt;  ghi mẫu IPC do C# sinh ra để Python kiểm tra
    ///   Studio.App --validate-ipc &lt;thư mục&gt;      đọc mọi *.json bằng hợp đồng C#
    /// </summary>
    [STAThread]
    public static int Main(string[] args)
    {
        if (args.Length == 0)
            return RunDesktopUi(null, args);

        switch (args[0])
        {
            case "--dump-contracts": Console.WriteLine(DumpContracts()); return 0;
            case "--dump-preview-header":
                Console.WriteLine(Convert.ToHexString(new PreviewHeader(4, 2, 2, FrameSeq: 3, FramePtsMs: 120, LatestSlot: 1).Pack()).ToLowerInvariant());
                return 0;
            case "--emit-ipc-samples" when args.Length > 1: EmitSamples(args[1]); return 0;
            case "--validate-ipc" when args.Length > 1: return ValidateIpc(args[1]);
            case "--ui":
                return RunDesktopUi(args.Length >= 3 && args[1] == "--db" ? args[2] : null, args);
        }

        var paths = new AppPaths();
        var dbPath = paths.DatabasePath;
        for (var i = 0; i < args.Length; i++)
        {
            if (args[i] == "--db" && i + 1 < args.Length) dbPath = args[++i];
            else
            {
                Console.Error.WriteLine($"Tham số không hợp lệ: {args[i]}\nCách dùng: Studio.App [--ui] [--db <đường dẫn>]");
                return 2;
            }
        }

        try
        {
            using var conn = StudioDatabase.Open(dbPath, migrate: false);
            var applied = SqliteMigrator.Migrate(conn);
            using var cmd = conn.CreateCommand();
            cmd.CommandText = "SELECT COALESCE(MAX(version), 0) FROM schema_migrations";
            var version = Convert.ToInt32(cmd.ExecuteScalar());
            Console.WriteLine(applied.Count == 0
                ? $"[db] {dbPath}: schema v{version} (đã cập nhật)"
                : $"[db] {dbPath}: áp dụng migration {string.Join(", ", applied.Select(v => v.ToString("0000")))} -> schema v{version}");
            return 0;
        }
        catch (MigrationException ex)
        {
            Console.Error.WriteLine($"[db] LỖI MIGRATION: {ex.Message}");
            return 1;
        }
    }

    public static AppBuilder BuildAvaloniaApp() =>
        AppBuilder.Configure<App>()
            .UsePlatformDetect()
            .LogToTrace();

    private static int RunDesktopUi(string? customDbPath, string[] args)
    {
        StartupDbPath = string.IsNullOrWhiteSpace(customDbPath) ? null : customDbPath;
        BuildAvaloniaApp().StartWithClassicDesktopLifetime(args);
        return 0;
    }

    private static string DumpContracts()
    {
        var policy = JsonNamingPolicy.SnakeCaseLower;
        var root = new JsonObject();
        void Add(string key, Type t)
        {
            var names = new JsonArray();
            foreach (var p in t.GetProperties(BindingFlags.Public | BindingFlags.Instance))
            {
                if (p.GetCustomAttribute<System.Text.Json.Serialization.JsonIgnoreAttribute>() is not null) continue;
                if (p.GetIndexParameters().Length > 0 || p.Name == "EqualityContract") continue;
                var attr = p.GetCustomAttribute<System.Text.Json.Serialization.JsonPropertyNameAttribute>();
                names.Add(attr?.Name ?? policy.ConvertName(p.Name));
            }
            root[key] = names;
        }
        foreach (var (name, type) in IpcCommandConverter.Registry) Add(name, type);
        foreach (var (name, type) in IpcEventConverter.Registry) Add(name, type);
        foreach (var type in new[]
                 {
                     typeof(SceneOverlay), typeof(SizeChartTable), typeof(BaseSentence), typeof(PrecacheItem), typeof(PrecacheResultItem),
                     typeof(VideoSettings), typeof(AudioSettings), typeof(BgmSettings), typeof(ReconnectPolicy),
                     typeof(AvatarManifest), typeof(StateClip), typeof(VoiceProfile), typeof(FaceMeshGate), typeof(PackageIntegrity),
                     typeof(SalesReply), typeof(VariantStock), typeof(VariantsStock), typeof(SizeRule), typeof(SizeRules),
                     typeof(NumericRange), typeof(BrollEntry), typeof(BrollMap),
                 })
            Add("type:" + type.Name, type);
        return root.ToJsonString(Pretty);
    }

    private static int ValidateIpc(string dir)
    {
        var bad = 0;
        foreach (var f in Directory.EnumerateFiles(dir, "*.json").OrderBy(x => x, StringComparer.Ordinal))
        {
            try
            {
                var msg = IpcSerializer.DeserializeAny(File.ReadAllText(f));
                Console.WriteLine($"OK   {Path.GetFileName(f)} -> {msg.GetType().Name}");
            }
            catch (ContractViolationException ex)
            {
                bad++;
                Console.WriteLine($"FAIL {Path.GetFileName(f)}: {ex.Message}");
            }
        }
        return bad == 0 ? 0 : 1;
    }

    private static void EmitSamples(string dir)
    {
        Directory.CreateDirectory(dir);
        var overlay = new SceneOverlay { ActivePinIndex = 3, BrollMediaPath = "assets/sku_03/ghitan_closeup.mp4", ShowSizeChart = true, PriceBadgeText = "599.000đ", HighlightViewer = "@anh_minh_89" };
        IpcMessage[] samples =
        {
            new HandshakeCommand { ClientName = "Studio.App", ClientVersion = "0.2.0", AuthToken = new string('t', 43), ShopProfileId = 1, ShopeeUid = "shopee_vn_882910", DataRoot = "D:/data" },
            new LoadAvatarCommand { AvpkgPath = "D:/data/a.avpkg", Engine = EngineType.UltralightOnnx, ExpectedBoundShopId = "shopee_vn_882910" },
            new SetBaseScriptCommand { PinIndex = 3, Loop = true, ReplaceExisting = true, Sentences = new() { new BaseSentence { SentenceId = "s1", TextNormalized = "Chào cả nhà", EstDurationMs = 2000 } } },
            new StartBroadcastCommand { RtmpUrl = "rtmp://x.shopee.vn/live", StreamKey = "k", Video = VideoSettings.Default, Audio = AudioSettings.Default, Bgm = new BgmSettings { GainDb = -26 }, Reconnect = ReconnectPolicy.Default },
            new EnqueueInterruptSpeechCommand { TraceId = "cmt_20261222_00001", Priority = InterruptPriority.P0, FillerWavId = "filler_check_size_01", TtsTextNormalized = "Dạ anh Minh mặc sai ích lờ nha", AvatarState = AvatarState.SpeakingNormal, SceneOverlay = overlay },
            new UpdateSceneCommand { SceneOverlay = overlay },
            new DirectorWhisperCommand { TraceId = "whp_1", TtsTextNormalized = "Còn mười suất voucher", SceneOverlay = new SceneOverlay { ShowSizeChart = false } },
            new MicTakeoverCommand { Enabled = true, InputDeviceId = "default" },
            new SetBgmCommand { Path = "bgm.wav", GainDb = -26 },
            new PingCommand(),
            new ShutdownCommand { GraceMs = 1000 },
        };
        for (var i = 0; i < samples.Length; i++)
            File.WriteAllText(Path.Combine(dir, $"{i:00}_{samples[i].Kind}.json"), IpcSerializer.Serialize(samples[i]));
    }
}
