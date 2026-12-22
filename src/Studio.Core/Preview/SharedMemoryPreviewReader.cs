using System.Buffers;
using System.IO.MemoryMappedFiles;
using Studio.App.Infrastructure;
using Studio.Contracts.Preview;

namespace Studio.App.Preview;

public sealed record PreviewFrame(int Width, int Height, int Stride, byte[] BgraPixels, ulong FrameSeq, ulong FramePtsMs);

/// <summary>
/// Data Plane đa nền tảng (Windows + macOS): đọc khung Preview 9:16 do Python ghi vào bộ nhớ chia sẻ
/// (64-byte header + N slot BGRA, giao thức seqlock chống xé hình).
/// • Windows: mở kernel named mapping (MemoryMappedFile.OpenExisting) hoặc fallback file-backed nếu cần.
/// • macOS/Linux: mở ánh xạ tệp file-backed dùng chung đường dẫn xác định (AppPaths.GetShmFilePath).
/// </summary>
public sealed unsafe class SharedMemoryPreviewReader : IDisposable
{
    private readonly MemoryMappedFile _mmf;
    private readonly MemoryMappedViewAccessor _view;
    private readonly byte* _base;
    private readonly long _capacity;
    private ulong _lastSeq;
    private bool _disposed;

    public SharedMemoryPreviewReader(string name, string? dataRoot = null)
    {
        _mmf = OpenMapping(name, dataRoot);
        try
        {
            _view = _mmf.CreateViewAccessor(0, 0, MemoryMappedFileAccess.Read);
            _capacity = _view.Capacity;
            byte* p = null;
            _view.SafeMemoryMappedViewHandle.AcquirePointer(ref p);
            _base = p + _view.PointerOffset;
        }
        catch
        {
            _view?.Dispose();
            _mmf.Dispose();
            throw;
        }
    }

    private static MemoryMappedFile OpenMapping(string name, string? dataRoot)
    {
        if (OperatingSystem.IsWindows())
        {
            try
            {
                return MemoryMappedFile.OpenExisting(name, MemoryMappedFileRights.Read);
            }
            catch (FileNotFoundException)
            {
                var shmPath = AppPaths.GetShmFilePath(name, dataRoot);
                if (!File.Exists(shmPath)) throw;
            }
        }
        var path = AppPaths.GetShmFilePath(name, dataRoot);
        if (!File.Exists(path))
            throw new FileNotFoundException($"Không thấy tệp Preview SHM tại {path}", path);
        var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        return MemoryMappedFile.CreateFromFile(fs, null, 0, MemoryMappedFileAccess.Read, HandleInheritability.None, leaveOpen: false);
    }

    public static bool Exists(string name, string? dataRoot = null)
    {
        if (OperatingSystem.IsWindows())
        {
            try
            {
                using var _ = MemoryMappedFile.OpenExisting(name, MemoryMappedFileRights.Read);
                return true;
            }
            catch (FileNotFoundException)
            {
                // Thử tiếp tệp dùng chung
            }
        }
        return File.Exists(AppPaths.GetShmFilePath(name, dataRoot));
    }

    public PreviewHeader ReadHeader()
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        return PreviewHeader.Unpack(new ReadOnlySpan<byte>(_base, PreviewHeader.HeaderSize));
    }

    public bool TryReadHeader(out PreviewHeader header)
    {
        try { header = ReadHeader(); return true; }
        catch (InvalidDataException) { header = default; return false; }
    }

    /// <summary>
    /// Đọc khung hình mới nhất ở định dạng BGRA8 nguyên bản (zero-dependency GDI+, chạy giống nhau trên Windows &amp; macOS).
    /// Tái sử dụng mảng <paramref name="reusableBuffer"/> nếu đủ kích thước để không phát sinh GC khi chạy 25 FPS.
    /// </summary>
    public PreviewFrame? TryReadNextFrame(ref byte[]? reusableBuffer)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        for (var attempt = 0; attempt < 3; attempt++)
        {
            if (!TryReadHeader(out var h)) return null;
            Thread.MemoryBarrier();
            if (h.FrameSeq == 0 || h.FrameSeq == _lastSeq) return null;
            var offset = h.SlotOffset(h.LatestSlot);
            if ((long)h.TotalSize > _capacity || (long)(offset + h.SlotSize) > _capacity)
                throw new InvalidDataException("Header preview vượt quá kích thước mapping.");

            var needed = (int)h.SlotSize;
            if (reusableBuffer is null || reusableBuffer.Length < needed)
                reusableBuffer = new byte[needed];

            fixed (byte* dstBase = reusableBuffer)
            {
                var src = _base + offset;
                Buffer.MemoryCopy(src, dstBase, reusableBuffer.Length, needed);
            }

            Thread.MemoryBarrier();
            if (!TryReadHeader(out var after)) return null;
            if (after.FrameSeq - h.FrameSeq < h.SlotCount - 1)
            {
                _lastSeq = h.FrameSeq;
                return new PreviewFrame((int)h.Width, (int)h.Height, (int)h.Stride, reusableBuffer, h.FrameSeq, h.FramePtsMs);
            }
        }
        return null;
    }

    public PreviewFrame? TryReadNextFrame()
    {
        byte[]? buf = null;
        return TryReadNextFrame(ref buf);
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        _view.SafeMemoryMappedViewHandle.ReleasePointer();
        _view.Dispose();
        _mmf.Dispose();
    }
}
