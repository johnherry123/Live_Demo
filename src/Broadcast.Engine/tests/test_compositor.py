from __future__ import annotations

import time
from pathlib import Path

import cv2
import numpy as np
import pytest

import helpers
from broadcast_engine.compositing import FiveLayerCompositor, LABEL_TEXT
from broadcast_engine.compositing.broll import BRollPlayer
from broadcast_engine.compositing.text_render import ChartCache, load_font, render_pill, render_size_chart
from broadcast_engine.lipsync.base import RenderedFrame

H, W = 1920, 1080


def mc_frame(rect=(200, 300, 800, 1500), rgb=(200, 100, 50), alpha=255) -> RenderedFrame:
    a = np.zeros((H, W, 4), dtype=np.uint8)
    x0, y0, x1, y1 = rect
    a[y0:y1, x0:x1] = (*rgb, alpha)
    return RenderedFrame(a, rect)


def bgr(rgb: tuple[int, int, int]) -> np.ndarray:
    return np.array(rgb[::-1], dtype=np.int16)


@pytest.fixture()
def comp():
    c = FiveLayerCompositor()
    yield c
    c.close()


def close(px: np.ndarray, expected: np.ndarray, tol: int = 2) -> bool:
    return bool(np.all(np.abs(px.astype(np.int16) - expected) <= tol))


def test_output_geometry_and_background_only(comp) -> None:
    out = comp.compose(None)
    assert out.shape == (1920, 1080, 3) and out.dtype == np.uint8
    assert (comp.width, comp.height) == (1080, 1920)
    assert np.array_equal(out[900, 500], comp._bg[900, 500])           # lớp 1: nền
    assert not np.array_equal(out[10, 10], out[1900, 10])              # gradient dọc


def test_mc_opaque_and_semi_transparent_blend(comp) -> None:
    bg = comp._bg
    out = comp.compose(mc_frame())
    assert close(out[900, 500], bgr((200, 100, 50)))                    # đục: đúng màu MC (BGR)
    assert np.array_equal(out[900, 100], bg[900, 100])                  # ngoài vùng alpha: nguyên nền
    out = comp.compose(mc_frame(alpha=128))
    exp = (bg[900, 500].astype(np.int32) * 127 + bgr((200, 100, 50)).astype(np.int32) * 128) // 255
    assert close(out[900, 500], exp, tol=2)                             # alpha 128: trộn đúng công thức


def test_layer_order_overlays_above_mc_and_label_always_on(comp) -> None:
    # MC phủ kín toàn khung -> thẻ giá, thanh trạng thái, nhãn phải nằm TRÊN MC
    full = mc_frame(rect=(0, 0, 1080, 1920), rgb=(10, 200, 10))
    comp.set_scene(helpers.scene(price_badge_text="599.000đ", highlight_viewer="@anh_minh_89"))
    out = comp.compose(full)
    lab = comp._label
    roi = out[lab.y:lab.y + lab.sprite.height, lab.x:lab.x + lab.sprite.width]
    assert (roi.min(axis=2) > 200).any()                               # chữ trắng của nhãn nằm trên MC xanh
    assert not close(out[lab.y + 2, lab.x + lab.sprite.width // 2], bgr((10, 200, 10)), tol=30)
    badge = comp._scene.badge
    assert badge is not None
    broi = out[badge.y:badge.y + badge.sprite.height, badge.x:badge.x + badge.sprite.width]
    red = (broi[..., 2] > 180) & (broi[..., 1] < 90)                    # nền đỏ của thẻ giá (BGR: R cao)
    assert red.mean() > 0.4
    viewer = comp._scene.viewer
    assert viewer is not None
    vroi = out[viewer.y:viewer.y + viewer.sprite.height, viewer.x:viewer.x + viewer.sprite.width]
    assert (vroi.min(axis=2) > 200).any() and (vroi.max(axis=2) < 80).mean() > 0.2   # chữ trắng trên nền tối
    # nhãn vẫn bật khi không có scene
    comp.set_scene(None)
    out = comp.compose(None)
    roi = out[lab.y:lab.y + lab.sprite.height, lab.x:lab.x + lab.sprite.width]
    assert (roi.min(axis=2) > 200).any()
    assert LABEL_TEXT == "AI-generated Content"


def test_label_present_in_every_scene_state(comp, tmp_path: Path) -> None:
    img = np.zeros((300, 300, 3), np.uint8)
    img[:] = (0, 160, 0)
    p = tmp_path / "broll.png"
    cv2.imwrite(str(p), img)
    scenes = [None, helpers.scene(show_size_chart=True, size_chart=_chart()), helpers.scene(broll_media_path=str(p)),
              helpers.scene(price_badge_text="1.299.000đ")]
    lab = comp._label
    for sc in scenes:
        comp.set_scene(sc)
        out = comp.compose(mc_frame())
        roi = out[lab.y:lab.y + lab.sprite.height, lab.x:lab.x + lab.sprite.width]
        assert (roi.min(axis=2) > 200).sum() > 30, sc


def _chart():  # type: ignore[no-untyped-def]
    from avlive_contracts.ipc import SizeChartTable

    return SizeChartTable(title="Bảng size áo polo", headers=["Size", "Cao (cm)", "Nặng (kg)"],
                          rows=[["L", "165-174", "60-67"], ["XL", "170-178", "68-76"]], highlight_row_index=1)


def test_broll_image_panel_and_pip_layout(comp, tmp_path: Path) -> None:
    img = np.zeros((400, 400, 3), np.uint8)
    img[:] = (0, 160, 0)                                               # BGR xanh lá
    p = tmp_path / "broll.png"
    cv2.imwrite(str(p), img)
    comp.set_scene(helpers.scene(broll_media_path=str(p)))
    assert comp.panel_kind == "broll"
    mc = mc_frame(rect=(0, 0, 1080, 1920), rgb=(250, 0, 0))             # MC toàn khung đỏ
    out = comp.compose(mc)
    px, py, pw, ph = comp._panel
    assert close(out[py + ph // 2, px + pw // 2], np.array([0, 160, 0]), tol=2)   # lớp 2 hiện ra (MC đã co về PiP)
    ox, oy = comp._pip_off
    assert close(out[oy + 100, ox + 100], bgr((250, 0, 0)))                         # lớp 3: MC thu nhỏ ở góc
    assert not close(out[py + ph // 2, px + 20], bgr((250, 0, 0)), tol=30)         # MC không còn phủ toàn khung
    assert 0.39 < comp._pip_scale < 0.41


def test_size_chart_panel_with_vietnamese_diacritics(comp) -> None:
    comp.set_scene(helpers.scene(show_size_chart=True, size_chart=_chart()))
    assert comp.panel_kind == "chart"
    out = comp.compose(None)
    px, py, pw, ph = comp._panel
    panel = out[py:py + ph, px:px + pw]
    dark = (panel.max(axis=2) < 90).sum()
    assert dark > 500                                                   # có chữ tối trên nền sáng
    assert (panel.min(axis=2) > 235).mean() > 0.3                       # nền bảng sáng
    f = load_font(60, False)
    assert f.getbbox("ả")[1] < f.getbbox("a")[1]                        # font có glyph dấu hỏi (cao hơn 'a' thường)
    assert f.getbbox("Ệ")[3] > f.getbbox("E")[3] or f.getbbox("Ệ")[1] < f.getbbox("E")[1]


def test_chart_and_sprite_caches_by_content(comp) -> None:
    c = ChartCache()
    t = _chart().model_dump(exclude_none=True)
    a = c.get(t, 400, 300)
    b = c.get(dict(t), 400, 300)
    assert a is b and c.builds == 1
    t2 = dict(t, highlight_row_index=0)
    assert c.get(t2, 400, 300) is not a and c.builds == 2
    before = comp._sprites.builds
    comp.set_scene(helpers.scene(price_badge_text="599.000đ"))
    mid = comp._sprites.builds
    comp.set_scene(helpers.scene(price_badge_text="599.000đ"))
    assert mid == before + 1 and comp._sprites.builds == mid          # cùng nội dung -> không dựng lại bitmap


def test_pill_sprite_premultiplied_is_consistent() -> None:
    sp = render_pill("Đang tư vấn cho @minh", 40, bold=True)
    assert sp.premult.shape[:2] == sp.inv3.shape[:2] == sp.alpha.shape
    assert np.array_equal(sp.inv3[..., 0], 255 - sp.alpha)
    assert (sp.premult <= sp.alpha[..., None]).all()                   # premult <= alpha


def test_preview_downscale_bgra(comp) -> None:
    out = comp.compose(mc_frame())
    dst = np.zeros((640, 360, 4), np.uint8)
    comp.write_preview(dst)
    assert (dst[..., 3] == 255).all()
    small = cv2.resize(out, (360, 640), interpolation=cv2.INTER_AREA)
    assert np.abs(dst[..., :3].astype(int) - small.astype(int)).max() <= 1


def test_scale_half_renders_540x960(tmp_path: Path) -> None:
    c = FiveLayerCompositor(scale=0.5)
    try:
        out = c.compose(mc_frame())
        assert out.shape == (960, 540, 3)
        assert close(out[450, 250], bgr((200, 100, 50)))              # MC được co 0.5 và đặt đúng chỗ
        lab = c._label
        roi = out[lab.y:lab.y + lab.sprite.height, lab.x:lab.x + lab.sprite.width]
        assert (roi.min(axis=2) > 200).any()
    finally:
        c.close()


def test_broll_video_loops_and_resamples_to_25fps(tmp_path: Path) -> None:
    import av

    path = tmp_path / "clip.mp4"
    with av.open(str(path), "w") as c:
        s = c.add_stream("libx264", rate=30)
        s.width, s.height, s.pix_fmt = 320, 240, "yuv420p"
        for i in range(30):                                               # 1 s @30 fps; sáng dần theo khung
            f = av.VideoFrame.from_ndarray(np.full((240, 320, 3), i * 8, np.uint8), format="bgr24")
            for p in s.encode(f):
                c.mux(p)
        for p in s.encode(None):
            c.mux(p)
    pl = BRollPlayer(path, 200, 300)
    pl.start()
    try:
        seen = []
        t0 = time.monotonic()
        while len(seen) < 80 and time.monotonic() - t0 < 5:
            fr = pl.next_frame()
            if fr is not None:
                assert fr.shape == (300, 200, 3)
                seen.append(int(fr[150, 100, 0]))
            time.sleep(0.005)
        vals = sorted(set(seen))
        assert len(vals) >= 10                                            # có nhiều khung khác nhau (đang giải mã thật)
        assert any(b < a for a, b in zip(seen, seen[1:]))                 # đã lặp vòng (độ sáng quay lại thấp)
        assert pl.frames_decoded >= 25
    finally:
        pl.stop()
    assert pl._thread is None


def test_broll_missing_file_is_ignored_by_scene(comp, tmp_path: Path) -> None:
    comp.set_scene(helpers.scene(broll_media_path=str(tmp_path / "nope.mp4")))
    assert comp.panel_kind is None                                       # không crash, không panel


def test_compose_speed_full_hd(comp) -> None:
    """Đo ms/khung ở 1080x1920 với MC lớn (hộp bao ~ 480x1500) + scene đầy đủ. Trần rộng; số đo in ra."""
    comp.set_scene(helpers.scene(price_badge_text="599.000đ", highlight_viewer="@anh_minh_89"))
    mc = mc_frame(rect=(280, 330, 800, 1830), alpha=255)
    mc.rgba[400:1700, 300:700, 3] = 180                                  # có vùng bán trong suốt
    for _ in range(10):
        comp.compose(mc)
    ms = []
    for _ in range(150):
        t = time.perf_counter()
        comp.compose(mc)
        ms.append((time.perf_counter() - t) * 1000)
    med, p99 = float(np.median(ms)), float(np.percentile(ms, 99))
    print(f"\n[compositor 1080x1920 full-body] median={med:.2f}ms p99={p99:.2f}ms (mục tiêu <= 15 ms)")
    assert med < 40.0
    # PiP + panel
    comp.set_scene(helpers.scene(show_size_chart=True, size_chart=_chart(), price_badge_text="599.000đ"))
    ms2 = []
    for _ in range(100):
        t = time.perf_counter()
        comp.compose(mc)
        ms2.append((time.perf_counter() - t) * 1000)
    print(f"[compositor 1080x1920 PiP+chart] median={float(np.median(ms2)):.2f}ms p99={float(np.percentile(ms2, 99)):.2f}ms")
    assert float(np.median(ms2)) < 40.0


def test_no_large_allocations_in_hot_path(comp) -> None:
    import tracemalloc

    mc = mc_frame(rect=(280, 330, 800, 1830))
    comp.set_scene(helpers.scene(price_badge_text="599.000đ", highlight_viewer="@minh"))
    for _ in range(5):
        comp.compose(mc)
    tracemalloc.start()
    snap0 = tracemalloc.take_snapshot()
    for _ in range(20):
        comp.compose(mc)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    del snap0
    assert peak < 512 * 1024, f"đường nóng cấp phát tối đa {peak} byte (không được cấp phát mảng lớn)"
