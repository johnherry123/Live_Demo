"""SharedPreviewWriter — Data Plane preview 9:16 đa nền tảng (Windows named mapping + macOS/POSIX file-backed mmap).

Giao thức (xem ``avlive_contracts.preview``): header 64 byte + ``slot_count`` slot BGRA. Ghi vào slot KHÔNG phải
``latest_slot``, rồi publish theo thứ tự: ``latest_slot`` -> ``frame_pts_ms`` -> ``frame_seq`` (CUỐI CÙNG).
"""
from __future__ import annotations

import logging
import mmap
import os
import struct
import sys
from pathlib import Path
from typing import BinaryIO

import numpy as np
from avlive_contracts.preview import (PREVIEW_HEADER_SIZE, PreviewHeader, preview_shm_file_path, preview_shm_name)

log = logging.getLogger("broadcast_engine.preview")

_U64 = struct.Struct("<Q")
_U32 = struct.Struct("<I")
_OFF_SEQ, _OFF_PTS, _OFF_LATEST = 40, 48, 56


class SharedPreviewWriter:
    def __init__(self, shopee_uid: str, width: int = 360, height: int = 640, slot_count: int = 2,
                 name: str | None = None, *, data_root: str | Path | None = None,
                 file_backed: bool | None = None) -> None:
        self.name = name or preview_shm_name(shopee_uid)
        self.header = PreviewHeader(width=width, height=height, slot_count=slot_count)
        use_file = (sys.platform != "win32") if file_backed is None else file_backed
        self._file: BinaryIO | None = None
        self.shm_path: Path | None = None

        if use_file:
            path = preview_shm_file_path(self.name, data_root)
            path.parent.mkdir(parents=True, exist_ok=True)
            f = open(path, "w+b")  # noqa: SIM115
            f.truncate(self.header.total_size)
            f.flush()
            self._file = f
            self.shm_path = path
            self._mm: mmap.mmap | None = mmap.mmap(f.fileno(), self.header.total_size, access=mmap.ACCESS_WRITE)
        else:
            self._mm = mmap.mmap(-1, self.header.total_size, tagname=self.name)

        self._mm[0:PREVIEW_HEADER_SIZE] = self.header.pack()
        self._slots = [
            np.frombuffer(self._mm, dtype=np.uint8, count=self.header.slot_size,
                          offset=self.header.slot_offset(i)).reshape(height, width, 4)
            for i in range(slot_count)
        ]
        self._seq = 0
        self._latest = 0
        self._writing = -1

    @property
    def width(self) -> int:
        return self.header.width

    @property
    def height(self) -> int:
        return self.header.height

    @property
    def frame_seq(self) -> int:
        return self._seq

    def begin_frame(self) -> np.ndarray:
        """Trả view ghi được (H,W,4) của slot không-phải-latest; gọi ``commit`` sau khi ghi xong."""
        if self._mm is None:
            raise RuntimeError("writer đã đóng")
        self._writing = (self._latest + 1) % self.header.slot_count
        return self._slots[self._writing]

    def commit(self, pts_ms: int) -> None:
        mm = self._mm
        if mm is None or self._writing < 0:
            return
        slot = self._writing
        _U32.pack_into(mm, _OFF_LATEST, slot)          # 1) slot hoàn chỉnh mới nhất
        _U64.pack_into(mm, _OFF_PTS, max(0, pts_ms))   # 2) pts
        self._seq += 1
        _U64.pack_into(mm, _OFF_SEQ, self._seq)        # 3) frame_seq GHI CUỐI CÙNG
        self._latest = slot
        self._writing = -1

    def write_frame(self, bgra: np.ndarray, pts_ms: int) -> None:
        np.copyto(self.begin_frame(), bgra)
        self.commit(pts_ms)

    def close(self) -> None:
        mm, self._mm = self._mm, None
        self._slots = []
        if mm is not None:
            try:
                mm.close()
            except BufferError:
                log.warning("mmap preview còn view đang dùng; sẽ giải phóng khi GC")
        f, self._file = self._file, None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass
        p, self.shm_path = self.shm_path, None
        if p is not None:
            try:
                if os.path.exists(p):
                    os.unlink(p)
            except OSError:
                pass


def read_preview_frame(mm: mmap.mmap, max_retries: int = 8) -> tuple[PreviewHeader, np.ndarray] | None:
    """Phía reader tham chiếu (dùng trong test): seqlock đọc-sao chép-đọc lại."""
    for _ in range(max_retries):
        hdr = PreviewHeader.unpack(mm[:PREVIEW_HEADER_SIZE])
        s1 = hdr.frame_seq
        if s1 == 0:
            return None
        off = hdr.slot_offset(hdr.latest_slot)
        data = bytes(mm[off:off + hdr.slot_size])
        s2 = PreviewHeader.unpack(mm[:PREVIEW_HEADER_SIZE]).frame_seq
        if s2 - s1 >= hdr.slot_count - 1:
            continue
        return hdr, np.frombuffer(data, dtype=np.uint8).reshape(hdr.height, hdr.width, 4)
    return None
