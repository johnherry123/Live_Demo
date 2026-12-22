using System.Collections.Concurrent;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;

namespace Studio.App.Ipc;

public sealed record EngineLaunchOptions(
    string PythonExe,
    string WorkingDirectory,
    string Profile = "auto",
    string? DryRunSink = null,
    string? AssetsRoot = null,
    string? ExtraArguments = null,
    TimeSpan? StartupTimeout = null,
    string? BackgroundPath = null);

/// <summary>
/// Khởi chạy Broadcast.Engine (Python) như tiến trình con: sinh auth token ngẫu nhiên (truyền qua biến môi trường, KHÔNG qua dòng lệnh),
/// đọc dòng JSON ENGINE_LISTENING để biết cổng, và đảm bảo tiến trình con bị dọn khi Dispose.
/// </summary>
public sealed class EngineProcessHost : IAsyncDisposable
{
    private readonly Process _process;
    private readonly ConcurrentQueue<string> _stderrTail;
    private readonly Task _stdoutDrain;
    private readonly Task _stderrDrain;
    private bool _disposed;

    public int Port { get; }
    public string Profile { get; }
    public string AuthToken { get; }
    public int Pid => _process.Id;
    public Uri Uri => new($"ws://127.0.0.1:{Port}/");
    public bool HasExited => _process.HasExited;

    /// <summary>stderr gần nhất của Engine (nhật ký chẩn đoán, không chứa secret).</summary>
    public string RecentLog => string.Join(Environment.NewLine, _stderrTail);

    private EngineProcessHost(Process p, int port, string profile, string token, ConcurrentQueue<string> tail, Task stdout, Task stderr)
    {
        _process = p; Port = port; Profile = profile; AuthToken = token; _stderrTail = tail; _stdoutDrain = stdout; _stderrDrain = stderr;
    }

    public static string NewToken() =>
        Convert.ToBase64String(RandomNumberGenerator.GetBytes(32)).Replace('+', '-').Replace('/', '_').TrimEnd('=');

    public static async Task<EngineProcessHost> StartAsync(EngineLaunchOptions o, CancellationToken ct = default)
    {
        var token = NewToken();
        var args = $"-u -m broadcast_engine --host 127.0.0.1 --port 0 --profile {o.Profile}";
        if (o.DryRunSink is not null) args += $" --dry-run-sink \"{o.DryRunSink}\"";
        if (o.AssetsRoot is not null) args += $" --assets-root \"{o.AssetsRoot}\"";
        if (!string.IsNullOrWhiteSpace(o.BackgroundPath)) args += $" --background \"{o.BackgroundPath}\"";
        if (o.ExtraArguments is not null) args += " " + o.ExtraArguments;

        var psi = new ProcessStartInfo(o.PythonExe, args)
        {
            WorkingDirectory = o.WorkingDirectory,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
            StandardOutputEncoding = System.Text.Encoding.UTF8,
            StandardErrorEncoding = System.Text.Encoding.UTF8,
        };
        psi.Environment["AVLIVE_AUTH_TOKEN"] = token;
        psi.Environment["PYTHONIOENCODING"] = "utf-8";
        var contractsPy = Path.GetFullPath(Path.Combine(o.WorkingDirectory, "..", "..", "shared", "contracts", "python"));
        var existingPyPath = psi.Environment.TryGetValue("PYTHONPATH", out var prev) && !string.IsNullOrWhiteSpace(prev) ? prev : null;
        psi.Environment["PYTHONPATH"] = string.Join(Path.PathSeparator,
            new[] { contractsPy, o.WorkingDirectory, existingPyPath }.Where(x => !string.IsNullOrWhiteSpace(x)));

        var p = Process.Start(psi) ?? throw new InvalidOperationException("Không khởi chạy được tiến trình Python.");
        var tail = new ConcurrentQueue<string>();
        var stderrTask = DrainStderrAsync(p, tail);
        try
        {
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(o.StartupTimeout ?? TimeSpan.FromSeconds(30));

            string? line;
            try { line = await p.StandardOutput.ReadLineAsync(timeout.Token).ConfigureAwait(false); }
            catch (OperationCanceledException) when (!ct.IsCancellationRequested)
            {
                throw new TimeoutException($"Engine không báo ENGINE_LISTENING đúng hạn. stderr: {string.Join(" | ", tail)}");
            }
            if (line is null) throw new InvalidOperationException($"Engine thoát sớm. stderr: {string.Join(" | ", tail)}");

            using var doc = JsonDocument.Parse(line);
            var root = doc.RootElement;
            if (root.GetProperty("event").GetString() != "ENGINE_LISTENING")
                throw new InvalidOperationException($"Dòng khởi động không hợp lệ: {line}");
            var port = root.GetProperty("port").GetInt32();
            var profile = root.GetProperty("profile").GetString() ?? o.Profile;

            var stdoutTask = Task.Run(async () =>
            {
                try { while (await p.StandardOutput.ReadLineAsync().ConfigureAwait(false) is not null) { /* xả pipe stdout */ } }
                catch (IOException) { }
                catch (ObjectDisposedException) { }
            }, CancellationToken.None);
            return new EngineProcessHost(p, port, profile, token, tail, stdoutTask, stderrTask);
        }
        catch
        {
            KillQuietly(p);
            p.Dispose();
            throw;
        }
    }

    private static Task DrainStderrAsync(Process p, ConcurrentQueue<string> tail) => Task.Run(async () =>
    {
        try
        {
            while (await p.StandardError.ReadLineAsync().ConfigureAwait(false) is { } line)
            {
                tail.Enqueue(line);
                while (tail.Count > 200) tail.TryDequeue(out _);
            }
        }
        catch (IOException) { }
        catch (ObjectDisposedException) { }
    }, CancellationToken.None);

    /// <summary>Chờ tiến trình tự thoát (sau lệnh SHUTDOWN); quá hạn thì buộc dừng. Trả về exit code.</summary>
    public async Task<int> WaitForExitAsync(TimeSpan grace)
    {
        using var cts = new CancellationTokenSource(grace);
        try { await _process.WaitForExitAsync(cts.Token).ConfigureAwait(false); }
        catch (OperationCanceledException)
        {
            KillQuietly(_process);
            await _process.WaitForExitAsync().ConfigureAwait(false);
        }
        return _process.ExitCode;
    }

    private static void KillQuietly(Process p)
    {
        try { if (!p.HasExited) p.Kill(entireProcessTree: true); }
        catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception) { /* đã thoát */ }
    }

    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        _disposed = true;
        KillQuietly(_process);
        using (var cts = new CancellationTokenSource(TimeSpan.FromSeconds(5)))
        {
            try { await _process.WaitForExitAsync(cts.Token).ConfigureAwait(false); }
            catch (OperationCanceledException) { /* tiến trình ngoan cố: bỏ qua */ }
        }
        try { await Task.WhenAll(_stdoutDrain, _stderrDrain).WaitAsync(TimeSpan.FromSeconds(2)).ConfigureAwait(false); }
        catch (TimeoutException) { /* pipe còn mở do tiến trình cháu */ }
        _process.Dispose();
    }
}
