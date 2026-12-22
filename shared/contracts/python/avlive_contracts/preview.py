"""Data Plane: bộ nhớ chia sẻ (MemoryMappedFile) truyền khung hình Preview 9:16 sang .NET.

Layout (little-endian), header 64 byte, sau đó `slot_count` slot liên tiếp:

    off  size  field
      0   u32  magic          = 0x56505641 ('A','V','P','V')
      4   u32  version        = 1
      8   u32  width
     12   u32  height
     16   u32  pixel_format   = 1 (BGRA8, 4 byte/pixel)
     20   u32  stride         (byte / hàng; = width*4)
     24   u32  slot_count     (>= 2: double buffer)
     28   u32  reserved
     32   u64  slot_size      (= stride*height)
     40   u64  frame_seq      (đếm tăng đơn điệu; GHI SAU CÙNG sau khi slot đã hoàn tất)
     48   u64  frame_pts_ms   (PTS khung mới nhất, ms kể từ START_BROADCAST)
     56   u32  latest_slot    (slot chứa khung hoàn chỉnh mới nhất)
     60   u32  reserved
     64   ...  slot[0], slot[1], ...

Giao thức seqlock phía reader: đọc `frame_seq` (s1) -> sao chép slot `latest_slot` -> đọc lại (s2);
nếu `s2 - s1 >= slot_count - 1` slot có thể đã bị ghi đè -> bỏ khung & thử lại.
Tên mapping: `avlive_preview_{shopee_uid}` (HANDSHAKE_OK.preview_shm_name).
"""
from __future__ import annotations

import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

PREVIEW_MAGIC = 0x56505641
PREVIEW_VERSION = 1
PREVIEW_HEADER_SIZE = 64
PIXEL_FORMAT_BGRA8 = 1
_STRUCT = struct.Struct("<IIIIIIIIQQQII")  # 13 trường = 64 byte
assert _STRUCT.size == PREVIEW_HEADER_SIZE


def preview_shm_name(shopee_uid: str) -> str:
    return f"avlive_preview_{shopee_uid}"


def preview_shm_file_path(name: str, data_root: str | Path | None = None) -> Path:
    """Đường dẫn tệp ánh xạ bộ nhớ chia sẻ (POSIX/macOS và dự phòng Windows), khớp AppPaths.GetShmFilePath bên C#."""
    base = Path(data_root) / ".shm" if data_root else Path(tempfile.gettempdir()) / "avlive_shm"
    return base / f"{name}.shm"


@dataclass(frozen=True, slots=True)
class PreviewHeader:
    width: int
    height: int
    slot_count: int = 2
    pixel_format: int = PIXEL_FORMAT_BGRA8
    frame_seq: int = 0
    frame_pts_ms: int = 0
    latest_slot: int = 0

    @property
    def stride(self) -> int:
        return self.width * 4

    @property
    def slot_size(self) -> int:
        return self.stride * self.height

    @property
    def total_size(self) -> int:
        return PREVIEW_HEADER_SIZE + self.slot_size * self.slot_count

    def slot_offset(self, slot: int) -> int:
        if not 0 <= slot < self.slot_count:
            raise IndexError("slot ngoài phạm vi")
        return PREVIEW_HEADER_SIZE + slot * self.slot_size

    def pack(self) -> bytes:
        if self.width <= 0 or self.height <= 0 or self.slot_count < 2:
            raise ValueError("kích thước/slot_count không hợp lệ")
        return _STRUCT.pack(PREVIEW_MAGIC, PREVIEW_VERSION, self.width, self.height, self.pixel_format,
                            self.stride, self.slot_count, 0, self.slot_size, self.frame_seq,
                            self.frame_pts_ms, self.latest_slot, 0)

    @staticmethod
    def unpack(buf: bytes | memoryview) -> "PreviewHeader":
        if len(buf) < PREVIEW_HEADER_SIZE:
            raise ValueError("buffer ngắn hơn header")
        (magic, version, width, height, pix, stride, slots, _r0, slot_size,
         seq, pts, latest, _r1) = _STRUCT.unpack_from(buf, 0)
        if magic != PREVIEW_MAGIC:
            raise ValueError("sai magic")
        if version != PREVIEW_VERSION:
            raise ValueError(f"phiên bản preview không hỗ trợ: {version}")
        h = PreviewHeader(width, height, slots, pix, seq, pts, latest)
        if stride != h.stride or slot_size != h.slot_size:
            raise ValueError("stride/slot_size không nhất quán")
        return h
