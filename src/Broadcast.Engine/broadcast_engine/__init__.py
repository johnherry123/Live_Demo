"""Broadcast.Engine — Process B (Python 3.11): vòng lặp phát sóng 25 FPS thời gian thực."""

__version__ = "0.2.0"

#: Chu kỳ khung hình bất biến của vòng phát sóng: 25 FPS = 40 ms/frame (SRS FR-S2.3.1).
FRAME_INTERVAL_NS = 40_000_000
FPS = 25

#: PCM nội bộ: 44.1 kHz mono int16. Mỗi tick lấy đúng 1764 mẫu = 40 ms.
PCM_SAMPLE_RATE = 44100
SAMPLES_PER_TICK = PCM_SAMPLE_RATE // FPS  # 1764

#: Canvas phát sóng theo hợp đồng (VideoSettings).
CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920
