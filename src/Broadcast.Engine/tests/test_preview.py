from __future__ import annotations

import mmap
import threading
import time
import uuid
from pathlib import Path

import numpy as np
import pytest
from avlive_contracts.preview import PREVIEW_HEADER_SIZE, PreviewHeader, preview_shm_name

from broadcast_engine.preview import SharedPreviewWriter, read_preview_frame


def helpers_wait(pred, timeout: float = 5.0) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.005)
    return pred()


@pytest.fixture()
def name() -> str:
    return f"avlive_test_{uuid.uuid4().hex[:12]}"


def test_name_matches_contract() -> None:
    w = SharedPreviewWriter("shopee_vn_882910")
    try:
        assert w.name == preview_shm_name("shopee_vn_882910") == "avlive_preview_shopee_vn_882910"
    finally:
        w.close()


def test_roundtrip_via_second_mapping_handle(name: str) -> None:
    w = SharedPreviewWriter("shopee_vn_1", width=360, height=640, name=name)
    hdr0 = w.header
    reader = mmap.mmap(-1, hdr0.total_size, tagname=name)             # tay cầm thứ hai tới CÙNG mapping có tên
    try:
        assert read_preview_frame(reader) is None                      # chưa có khung (frame_seq = 0)
        h = PreviewHeader.unpack(reader[:PREVIEW_HEADER_SIZE])
        assert (h.width, h.height, h.slot_count, h.pixel_format, h.frame_seq) == (360, 640, 2, 1, 0)
        assert hdr0.total_size == 64 + 2 * 360 * 640 * 4

        for seq in range(1, 6):
            frame = np.full((640, 360, 4), seq * 10, dtype=np.uint8)
            frame[0, 0] = (1, 2, 3, 255)
            w.write_frame(frame, pts_ms=seq * 40)
            got = read_preview_frame(reader)
            assert got is not None
            hdr, data = got
            assert hdr.frame_seq == seq and hdr.frame_pts_ms == seq * 40
            assert hdr.latest_slot == seq % 2                          # luân phiên 2 slot (double buffer)
            assert data.shape == (640, 360, 4) and data[5, 5, 0] == seq * 10 and tuple(data[0, 0]) == (1, 2, 3, 255)
    finally:
        reader.close()
        w.close()


def test_seqlock_no_torn_frames_under_concurrent_writes(name: str) -> None:
    w = SharedPreviewWriter("shopee_vn_1", width=64, height=64, name=name)
    reader = mmap.mmap(-1, w.header.total_size, tagname=name)
    stop = threading.Event()

    def writer() -> None:
        i = 0
        while not stop.is_set():
            i += 1
            slot = w.begin_frame()
            slot[:] = i % 251 + 1
            w.commit(i)
            time.sleep(0.002)          # 500 khung/s: nhanh hơn thực tế 25 fps hàng chục lần

    t = threading.Thread(target=writer)
    t.start()
    try:
        assert helpers_wait(lambda: w.frame_seq >= 3)           # đợi writer thực sự phát khung đầu tiên
        ok = torn = 0
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            got = read_preview_frame(reader, max_retries=8)
            if got is None:
                continue
            _, data = got
            if np.unique(data).size == 1:
                ok += 1
            else:
                torn += 1
            time.sleep(0.0003)
        assert torn == 0 and ok > 50, (ok, torn)
    finally:
        stop.set()
        t.join()
        reader.close()
        w.close()


def test_close_is_idempotent_and_rejects_further_writes(name: str) -> None:
    w = SharedPreviewWriter("shopee_vn_1", width=32, height=32, name=name)
    w.close()
    w.close()
    with pytest.raises(RuntimeError):
        w.begin_frame()


def test_file_backed_shm_works_for_macos_and_posix(tmp_path: Path, name: str) -> None:  # type: ignore[name-defined]
    w = SharedPreviewWriter("shopee_vn_mac", width=32, height=32, name=name, data_root=tmp_path, file_backed=True)
    assert w.shm_path is not None and w.shm_path.is_file()
    try:
        with open(w.shm_path, "rb") as f:
            reader = mmap.mmap(f.fileno(), w.header.total_size, access=mmap.ACCESS_READ)
            try:
                assert read_preview_frame(reader) is None
                frame = np.full((32, 32, 4), 77, dtype=np.uint8)
                w.write_frame(frame, pts_ms=40)
                got = read_preview_frame(reader)
                assert got is not None and got[0].frame_seq == 1 and int(got[1][0, 0, 0]) == 77
            finally:
                reader.close()
    finally:
        w.close()
