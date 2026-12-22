using System.Buffers.Binary;

namespace Studio.Contracts.Preview;

/// <summary>
/// Data Plane: header của MemoryMappedFile chứa khung Preview 9:16 (Python ghi, .NET đọc).
/// Layout little-endian 64 byte — xem avlive_contracts/preview.py để biết bảng offset đầy đủ.
/// </summary>
public readonly record struct PreviewHeader(
    uint Width, uint Height, uint SlotCount = 2, uint PixelFormat = PreviewHeader.PixelFormatBgra8,
    ulong FrameSeq = 0, ulong FramePtsMs = 0, uint LatestSlot = 0)
{
    public const uint Magic = 0x56505641; // 'A','V','P','V'
    public const uint Version = 1;
    public const int HeaderSize = 64;
    public const uint PixelFormatBgra8 = 1;

    public uint Stride => Width * 4;
    public ulong SlotSize => (ulong)Stride * Height;
    public ulong TotalSize => HeaderSize + SlotSize * SlotCount;

    public static string ShmName(string shopeeUid) => $"avlive_preview_{shopeeUid}";

    public ulong SlotOffset(uint slot) =>
        slot < SlotCount ? HeaderSize + (ulong)slot * SlotSize : throw new ArgumentOutOfRangeException(nameof(slot));

    public void Pack(Span<byte> dest)
    {
        if (dest.Length < HeaderSize) throw new ArgumentException("buffer ngắn hơn header", nameof(dest));
        if (Width == 0 || Height == 0 || SlotCount < 2) throw new InvalidOperationException("kích thước/slot_count không hợp lệ");
        dest[..HeaderSize].Clear();
        BinaryPrimitives.WriteUInt32LittleEndian(dest[0..], Magic);
        BinaryPrimitives.WriteUInt32LittleEndian(dest[4..], Version);
        BinaryPrimitives.WriteUInt32LittleEndian(dest[8..], Width);
        BinaryPrimitives.WriteUInt32LittleEndian(dest[12..], Height);
        BinaryPrimitives.WriteUInt32LittleEndian(dest[16..], PixelFormat);
        BinaryPrimitives.WriteUInt32LittleEndian(dest[20..], Stride);
        BinaryPrimitives.WriteUInt32LittleEndian(dest[24..], SlotCount);
        BinaryPrimitives.WriteUInt64LittleEndian(dest[32..], SlotSize);
        BinaryPrimitives.WriteUInt64LittleEndian(dest[40..], FrameSeq);
        BinaryPrimitives.WriteUInt64LittleEndian(dest[48..], FramePtsMs);
        BinaryPrimitives.WriteUInt32LittleEndian(dest[56..], LatestSlot);
    }

    public byte[] Pack()
    {
        var buf = new byte[HeaderSize];
        Pack(buf);
        return buf;
    }

    public static PreviewHeader Unpack(ReadOnlySpan<byte> src)
    {
        if (src.Length < HeaderSize) throw new ArgumentException("buffer ngắn hơn header", nameof(src));
        if (BinaryPrimitives.ReadUInt32LittleEndian(src[0..]) != Magic) throw new InvalidDataException("sai magic");
        var version = BinaryPrimitives.ReadUInt32LittleEndian(src[4..]);
        if (version != Version) throw new InvalidDataException($"phiên bản preview không hỗ trợ: {version}");
        var h = new PreviewHeader(
            BinaryPrimitives.ReadUInt32LittleEndian(src[8..]),
            BinaryPrimitives.ReadUInt32LittleEndian(src[12..]),
            BinaryPrimitives.ReadUInt32LittleEndian(src[24..]),
            BinaryPrimitives.ReadUInt32LittleEndian(src[16..]),
            BinaryPrimitives.ReadUInt64LittleEndian(src[40..]),
            BinaryPrimitives.ReadUInt64LittleEndian(src[48..]),
            BinaryPrimitives.ReadUInt32LittleEndian(src[56..]));
        if (h.Width == 0 || h.Height == 0 || h.SlotCount < 2 || h.PixelFormat != PixelFormatBgra8 || h.LatestSlot >= h.SlotCount)
            throw new InvalidDataException("header preview có trường hình học/slot không hợp lệ");
        if (BinaryPrimitives.ReadUInt32LittleEndian(src[20..]) != h.Stride
            || BinaryPrimitives.ReadUInt64LittleEndian(src[32..]) != h.SlotSize)
            throw new InvalidDataException("stride/slot_size không nhất quán");
        return h;
    }
}
