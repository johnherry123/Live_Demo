namespace Studio.App.Infrastructure;

/// <summary>
/// Bố cục thư mục dữ liệu trên cả Windows và macOS. Mỗi gian hàng có không gian riêng (cô lập Cookie/Proxy/asset):
///   Windows: %LOCALAPPDATA%\AiLiveCommerce\
///   macOS  : ~/Library/Application Support/AiLiveCommerce/ (qua LocalApplicationData trên .NET macOS)
/// </summary>
public sealed class AppPaths
{
    public string Root { get; }
    public string DatabasePath => Path.Combine(Root, "studio.db");

    public AppPaths(string? root = null) =>
        Root = root ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AiLiveCommerce");

    public ShopPaths ForShop(string shopeeUid)
    {
        if (!Studio.Contracts.Patterns.ShopUid.IsMatch(shopeeUid))
            throw new ArgumentException($"shopee_uid không hợp lệ: '{shopeeUid}'", nameof(shopeeUid));
        return new ShopPaths(Path.Combine(Root, "shops", shopeeUid));
    }

    /// <summary>Đường dẫn tệp ánh xạ bộ nhớ chia sẻ (dùng trên macOS/POSIX và dự phòng trên Windows).</summary>
    public static string GetShmFilePath(string shmName, string? dataRoot = null)
    {
        var dir = !string.IsNullOrWhiteSpace(dataRoot)
            ? Path.Combine(dataRoot, ".shm")
            : Path.Combine(Path.GetTempPath(), "avlive_shm");
        return Path.Combine(dir, shmName + ".shm");
    }

    /// <summary>Tìm thư mục gốc Monorepo (chứa AiLiveCommerce.sln hoặc src/Broadcast.Engine).</summary>
    public static string FindRepoRoot()
    {
        var env = Environment.GetEnvironmentVariable("AVLIVE_REPO_ROOT");
        if (!string.IsNullOrWhiteSpace(env) && Directory.Exists(Path.Combine(env, "src", "Broadcast.Engine")))
            return env;
        var cur = new DirectoryInfo(AppContext.BaseDirectory);
        while (cur is not null)
        {
            if (File.Exists(Path.Combine(cur.FullName, "AiLiveCommerce.sln")) ||
                Directory.Exists(Path.Combine(cur.FullName, "src", "Broadcast.Engine")))
                return cur.FullName;
            cur = cur.Parent;
        }
        return Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "..", "..", ".."));
    }

    /// <summary>Tìm trình thông dịch Python trong .venv (hỗ trợ cả Windows và macOS/Linux).</summary>
    public static string ResolveVenvPython(string? repoRoot = null)
    {
        var envPy = Environment.GetEnvironmentVariable("AVLIVE_PYTHON_EXE");
        if (!string.IsNullOrWhiteSpace(envPy) && File.Exists(envPy)) return envPy;

        var root = repoRoot ?? FindRepoRoot();
        if (OperatingSystem.IsWindows())
        {
            var winPy = Path.Combine(root, ".venv", "Scripts", "python.exe");
            if (File.Exists(winPy)) return winPy;
        }
        else
        {
            var appSupport = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "AiLiveCommerce", ".venv", "bin");
            foreach (var dir in new[] { Path.Combine(root, ".venv", "bin"), appSupport })
            {
                foreach (var name in new[] { "python3", "python" })
                {
                    var posixPy = Path.Combine(dir, name);
                    if (File.Exists(posixPy)) return posixPy;
                }
            }
        }
        return OperatingSystem.IsWindows() ? "python.exe" : "python3";
    }
}

public sealed record ShopPaths(string DataRoot)
{
    public string WebViewDataDir => Path.Combine(DataRoot, "browser_profile");
    public string AvatarsDir => Path.Combine(DataRoot, "avatars");
    public string PcmCacheDir => Path.Combine(DataRoot, "pcm_cache");
    public string AssetsDir => Path.Combine(DataRoot, "assets");

    public void EnsureCreated()
    {
        foreach (var d in new[] { WebViewDataDir, AvatarsDir, PcmCacheDir, AssetsDir }) Directory.CreateDirectory(d);
    }
}
