# Báo cáo Kiểm định Phần cứng, Tích hợp Model Manager & Benchmark 60 Giây (`Broadcast.Engine`)

**Ngày kiểm định:** 2026-12-22  
**Mục tiêu:** Theo quy trình Công đoạn 2 (Nhóm 1) của `SRS_v3_AI_Live_Commerce_Shopee.docx`: kiểm tra phần cứng GPU/CPU máy trạm, xây dựng Model Manager tải/kiểm tra SHA-256 và warm-up trước khi mở RTMP, tích hợp đường suy luận ONNX/TensorRT khi có trọng số & runtime GPU, đồng thời chạy bài đo 60 giây liên tục ở `1080x1920 @ 25 FPS`.

---

## 1. Kết quả Probe Phần cứng & Môi trường Máy trạm Thực tế

Thực thi thực tế bằng `python -m broadcast_engine.hardware.probe` và `tools/hardware_benchmark.py` (lưu chi tiết tại [hardware_benchmark_60s.json](file:///d:/APPLICATION%20CODE/Live_demo/artifacts/hardware_benchmark_60s.json)):

| Thành phần | Giá trị đo được thực tế | Trạng thái / Ghi chú |
|---|---|---|
| **CPU** | 12 logical CPUs (`12th Gen Intel(R) Core(TM) i5-12400`) | Hoạt động bình thường |
| **RAM Hệ thống** | 16,152 MB tổng (~2,512–2,721 MB khả dụng lúc chạy benchmark) | Đủ chạy phiên live + mã hóa phần mềm |
| **Display Adapter** | `Intel(R) UHD Graphics 730` | GPU tích hợp (không có NVIDIA GPU rời) |
| **NVIDIA GPU / Driver** | Không có (`nvidia_gpu_name = null`, `nvidia-smi: NOT FOUND`) | Không khả dụng |
| **VRAM** | `null` | Không khả dụng |
| **CUDA / cuDNN** | `cuda_available = false`, `cudnn_version = null` | Chưa cài đặt |
| **TensorRT** | `tensorrt_available = false` (`tensorrt_version = null`) | Chưa cài đặt |
| **ONNX Runtime** | `onnxruntime_available = false`, `providers = []` | Chưa cài gói `onnxruntime` / `onnxruntime-gpu` |
| **FFmpeg `h264_nvenc`** | `nvenc_available = false` | `PermissionError: [Errno 1] Operation not permitted: 'avcodec_open2("h264_nvenc", {\'preset\': \'p1\'})'` |
| **VieNeu-TTS (`vieneu`)** | `vieneu_available = false` | Gói Python `vieneu` chưa cài đặt |

### Chế độ Đề xuất Tự động (`recommend_mode()`)
- **`recommended_runtime_mode`**: `cpu_baseline_libx264`
- **`recommended_engine`**: `ultralight_onnx` (fallback runtime sang `BaselineClipRenderer` vì thiếu `onnxruntime` và file trọng số)
- **`recommended_video_profile`**: `cpu` (`libx264` CBR + `aac` 44.1 kHz)
- Khi triển khai trên máy trạm có NVIDIA RTX / CUDA / TensorRT + ONNX Runtime GPU + `h264_nvenc` + trọng số đã xác thực SHA-256, [probe.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/hardware/probe.py) và [registry.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/lipsync/registry.py) tự động chọn thứ tự ưu tiên `Ditto TensorRT` -> `MuseTalk 1.5 FP16` -> `Ultralight ONNX`.

---

## 2. Kiến trúc Model Manager, SHA-256 & Pre-RTMP Warm-Up

Đã triển khai các module mới:
- [hardware/__init__.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/hardware/__init__.py) & [hardware/probe.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/hardware/probe.py): `HardwareReport`, `probe_hardware()`, `query_live_vram_used_mb()`, `recommend_mode()`, CLI `python -m broadcast_engine.hardware.probe`.
- [models/__init__.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/models/__init__.py) & [models/manager.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/models/manager.py):
  - `MODEL_REGISTRY` định nghĩa 5 mô hình: `birefnet`, `ultralight_onnx`, `musetalk_v15`, `ditto_trt`, `vieneu_tts`.
  - `ModelManager`: hỗ trợ tải stream với HTTP Range resume + tệp tạm `.part`, tính SHA-256 theo luồng và ném `ChecksumMismatchError` khi sai mã băm (`download_model`, `verify_model`, `verify_all`, `register_local_file`).
  - `warm_up_all(...)`: khởi động nóng trước khi mở RTMP cho Stage 1 matting, bộ trộn 5 lớp `FiveLayerCompositor`, bộ đệm `TTS`, và bộ đệm render lip-sync; kết hợp pre-warm tự động trong `BroadcastEngine.start()` và warm-up nhẹ 1 bước trong `BroadcastEngine.load_avatar()` để không làm khựng vòng tick 40 ms khi đổi avatar.
- [lipsync/onnx_lip.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/lipsync/onnx_lip.py) & [lipsync/registry.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/lipsync/registry.py):
  - `OnnxLipSessionConfig`, `select_execution_providers` (TensorRT FP16/INT8, CUDA EP, DirectML, CPU), `extract_mel_envelope`, `_aligned_buffer` căn lề 64-byte, và `OnnxNeuralLipRenderer` kèm thread `avlive-lip-audio` tách biệt khỏi luồng tick.

### Kiểm tra trạng thái Model Registry & Warm-Up thực tế
- `python -m broadcast_engine.models.manager verify`: Tất cả 5 mục (`birefnet`, `ultralight_onnx`, `musetalk_v15`, `ditto_trt`, `vieneu_tts`) báo `[MISSING]` trung thực tại `C:\Users\Admin\AppData\Local\AiLiveCommerce\models\...` (chưa tải trọng số từ mạng).
- `python -m broadcast_engine.models.manager warmup`: Hoàn tất trong `106.2 ms`, `RSS=89.0 MB` (`Matting=border_flood_fallback(11.6ms)`, `Compositor=39.3ms`, `TTS=SyntheticTts(4.6ms)`).
- Trong bài benchmark 60 giây (`tools/hardware_benchmark.py`): `standalone_warmup` hoàn tất `51.53 ms` (`RSS=93.2 MB`, `VRAM=null`) và pre-tick `warmup_total_ms = 3.93 ms` trong `BroadcastEngine`.

---

## 3. Tối ưu Vận hành Thời gian Thực (Đạt được trong Quá trình Tự kiểm & Tinh chỉnh)

1. **Sửa lỗi cắt ngắn 64-bit Win32 `HANDLE` và tắt `PowerThrottling` trên Windows 10/11**:
   - Phát hiện `ctypes.windll.kernel32` không khai báo `argtypes`/`restype = wintypes.HANDLE` làm cắt ngắn pseudo-handle `-1`/`-2`, khiến `GetPriorityClass`, `SetPriorityClass`, `SetThreadPriority` trả về `ERROR_INVALID_HANDLE (6)` và Windows 11 áp dụng `ExecutionSpeed` + `IgnoreTimerResolution` throttling lên tiến trình chạy nền.
   - Đã sửa bằng wrapper `WinDLL("kernel32", use_last_error=True)` chuẩn 64-bit tại [engine.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/engine.py), [monotonic_pacer.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/pacing/monotonic_pacer.py) và `_WinJob` trong [net_relay.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/output/net_relay.py).
2. **Giảm tranh chấp luồng OpenCV & cấp phát bộ đệm**:
   - Cố định `cv2.setNumThreads(2)` bên trong `BroadcastEngine._tick_loop()` (khôi phục lại giá trị cũ trong `finally`), kiểm tra nhanh 2 góc alpha trong `FiveLayerCompositor._blend_rgba` ([five_layer.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/compositing/five_layer.py)) để tránh quét `minMaxLoc` thừa mỗi khung.
   - Pre-fault từng trang 4 KB của bể khung hình `FFmpegNvencPusher._pool` khi `start()` và giới hạn `reformat_threads = 2` trên profile CPU ([ffmpeg_pusher.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/output/ffmpeg_pusher.py)).
3. **Tinh chỉnh mặc định encoder CPU**:
   - Giữ mặc định `x264_preset = "superfast"` trong `EngineConfig` ([engine.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/engine.py)) và `--x264-preset` ([__main__.py](file:///d:/APPLICATION%20CODE/Live_demo/src/Broadcast.Engine/broadcast_engine/__main__.py)) dựa trên kết quả auto-tuner trước khi sửa Win32 HANDLE để có biên dự phòng CPU rộng hơn khi chạy máy thật, trong khi cấu hình `balanced_1080p_veryfast` sau sửa cũng đã vượt ngưỡng 25 FPS ổn định.

---

## 4. Kết quả Benchmark Phần cứng 60 Giây (`1080x1920 @ 25 FPS`)

Lệnh thực thi hậu-chỉnh-sửa: `.\.venv\Scripts\python tools/hardware_benchmark.py --duration 60 --out artifacts/hardware_benchmark_60s.json` (Exit Code `0`, file dữ liệu: [hardware_benchmark_60s.json](file:///d:/APPLICATION%20CODE/Live_demo/artifacts/hardware_benchmark_60s.json)):

> [!NOTE]
> Vì máy trạm hiện tại không có GPU NVIDIA và chưa cài `vieneu` / `onnxruntime`, kết quả dưới đây đo **thực tế trên đường chạy CPU** (`BaselineClipRenderer` + `FiveLayerCompositor` + `SyntheticTts` giả lập độ dài câu tiếng Việt có giá tiền/size + `libx264` thật xuất FLV 1080x1920@25). Không có số liệu GPU hay VieNeu neural nào bị giả lập.

| Chỉ số đo đạc | Trước sửa Win32/CV2 (`veryfast` - bị Auto-Tuner loại) | Trước sửa Win32/CV2 (`superfast` - Auto-Tuner chọn) | Sau sửa Win32/CV2 (`balanced_1080p_veryfast` - PASS ngay Tier 1) |
|---|---|---|---|
| **Thời lượng đo liên tục** | ~60s (bị loại) | `60.36 s` | **`60.55 s`** |
| **Profile / Preset / Threads** | `cpu / veryfast / 4` | `cpu / superfast / 4` | **`cpu / veryfast / 4`** |
| **FPS trung bình / tối thiểu** | — | `25.000` / `25.000` | **`25.000`** / **`24.988`** |
| **Frame Lateness P50 / P99 / Max** | P99 `76.218 ms` | `0.0002` / `1.226` / `6.230 ms` | **`0.0002` / `4.919` / `7.598 ms`** |
| **Frames Skipped / Encoder Dropped** | — | `0` / `0` | **`0` / `0`** |
| **Lip-Sync Render Median / Max** | — | `0.023 ms` / `4.439 ms` | **`0.023 ms` / `4.068 ms`** |
| **5-Layer Compositor Median / P99 / Max** | Max `95.775 ms` | `4.344` / — / `20.322 ms` | **`4.560` / `23.201` / `24.134 ms`** |
| **Tick Work Max (< 40 ms ngân sách)** | `106.78 ms` (vượt ngưỡng) | `30.98 ms` | **`35.37 ms`** |
| **TTS TTFA Mean / Max (10 câu P0)** | — | `3.32 ms` / `9 ms` | **`5.58 ms` / `14 ms`** |
| **AV Sync Offset Abs Max** | — | `0.0 ms` | **`0.0 ms`** |
| **Bitrate đầu ra trung bình (`live` CBR)** | — | `4173.0 kbps` | **`4157.0 kbps`** |
| **CPU trung bình / Peak RSS / VRAM** | — | `94.2%` / `904.6 MB` / `null` | **`136.9%` (~11.4% máy) / `1066.9 MB` / `null`** |
| **Tệp FLV xuất ra** | — | `29.96 MB` | **`30.03 MB`** |

---

## 5. Tổng hợp Kiểm định Toàn hệ thống (Sau lần chỉnh sửa code cuối cùng)

Mọi bài kiểm tra đều được chạy thực tế trên Terminal sau lần sửa mã nguồn cuối cùng với Exit Code `0`:

| Hạng mục kiểm định | Lệnh đã chạy | Kết quả thực tế |
|---|---|---|
| **Quét mã giả / TODO / NotImplemented** | Python regex scan trên `src/`, `shared/`, `tests/`, `tools/` | `HYGIENE_HITS: 0` |
| **Khớp hợp đồng C# <-> Python (7 cổng)** | `.\.venv\Scripts\python tests\verify_all.py` | **7/7 gate đạt** (GATE-01 đến GATE-07) |
| **Bộ test `Broadcast.Engine` (Python)** | `..\..\.venv\Scripts\python -m pytest -q --tb=short` | **246 passed in 158.48s** (0 failed, 0 skipped; gồm `test_hardware_models.py`, `test_soak_gate4.py`, `test_network_isolation.py`, `test_pusher.py`, `test_pacer.py`, `test_compositor.py`, v.v.) |
| **Biên dịch nghiêm ngặt .NET 8 Release** | `dotnet build AiLiveCommerce.sln -c Release /warnaserror -nologo` | **Build succeeded: 0 Warning(s), 0 Error(s)** |
| **Unit Test `Studio.Contracts.Tests`** | `dotnet test tests/Studio.Contracts.Tests -c Release --no-build -nologo` | **80 passed, 0 failed, 0 skipped** |
| **Integration + Red-Team `Studio.App.Tests`** | `dotnet test tests/Studio.App.Tests -c Release --no-build -nologo` | **109 passed, 0 failed, 0 skipped** |
| **Hardware Probe & Model Warm-Up CLI** | `python -m broadcast_engine.hardware.probe` & `models.manager verify/warmup` | Exit Code `0` (Warm-up `106.2 ms`, `RSS=89.0 MB`) |
| **Benchmark phần cứng 60 giây** | `.\.venv\Scripts\python tools/hardware_benchmark.py --duration 60 --out artifacts/hardware_benchmark_60s.json` | **PASS** (`25.000 FPS`, `0 skipped`, `0 dropped`, `0.0 ms` AV sync) |
