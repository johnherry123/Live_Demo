# Next-Gen Zero-OBS AI Live Commerce — Shopee VN (macOS + Windows)

Monorepo Dual-Process bám sát kiến trúc `SRS_v3_AI_Live_Commerce_Shopee.docx`, chạy bản địa (native) trên cả **macOS (Apple Silicon / Intel)** và **Windows (NVIDIA NVENC / CPU)**. Tài liệu chi tiết: [ARCHITECTURE.md](docs/ARCHITECTURE.md), [SELF_AUDIT_REPORT.md](docs/SELF_AUDIT_REPORT.md), [HARDWARE_BENCHMARK_REPORT.md](docs/HARDWARE_BENCHMARK_REPORT.md).

| Tiến trình | Thư mục | Công nghệ đa nền tảng |
|---|---|---|
| A — Control Studio & Shopee Bridge | `src/Studio.App` + `src/Studio.Core` | .NET 8 + Avalonia UI 11 (`net8.0`) + Chrome/Edge CDP WebSocket (`ChromiumCdpSession`) + `Microsoft.Data.Sqlite` |
| B — Local AI & Broadcast Engine | `src/Broadcast.Engine` | Python 3.11 + ONNX Runtime (`TensorRT` / `CUDA` / `CoreML` / `CPU`) + PyAV/FFmpeg (`h264_nvenc` / `h264_videotoolbox` / `libx264`) |
| Hợp đồng dùng chung | `shared/contracts` | SQLite migrations, JSON Schema 2020-12, C# (`Studio.Contracts`), Python (`avlive_contracts`) |

## Trạng thái Triển khai

- [x] **Pha 1** — Monorepo, SQLite migrations (`0001`–`0003`), toàn bộ Data Contracts C#/Python
- [x] **Pha 2** — `Broadcast.Engine`: `MonotonicFramePacer` 25 FPS, `DualAudioQueue`, `FiveLayerCompositor`, `FFmpegNvencPusher` (NVENC / Apple VideoToolbox / fallback `libx264`), Preview SHM (Windows kernel `mmap` & macOS/POSIX file-backed `mmap`), `ModelManager` SHA-256 & Warm-up, `OnnxNeuralLipRenderer`
- [x] **Pha 3** — `ShopeeCdpBridge` + `ChromiumCdpSession` (Chrome/Edge CDP WebSocket thụ động, cô lập `--user-data-dir` & Proxy Auth cho từng shop trên cả macOS/Windows, `ActionThrottle`, `DomPruner` 10 phút)
- [x] **Pha 4** — `SalesBrainService` (`DeterministicSizeLookup`, `CommentTriageBatcher`, `GeminiLlmClient`, `SafetyGuardrailValidator`, `LiveRoomCoordinator`, `VietnameseSpeechNormalizer`)
- [x] **Giao diện Studio Đa Nền Tảng (Avalonia UI 11)** — `MainWindow` 3 không gian: `AvatarStudioView` (Wizard 4 bước + ghép packshot khoá pixel), `LiveRoomView` (3 cột, Pre-cache Filler, xoay biến thể, Dry-Run cục bộ, Whisper & Cướp Mic), `MultiShopView` (đa shop, `ProxyProber` TCP/SOCKS5, lịch 24/7, biểu đồ SKU)

## Khởi chạy & Kiểm thử

### Windows (PowerShell)

```powershell
# 1. Mở ứng dụng Desktop Studio (Avalonia)
dotnet run --project src/Studio.App -c Release

# 2. Kiểm định Build Release (.NET 8) & Toàn bộ Unit/Integration Tests
dotnet build AiLiveCommerce.sln -c Release /warnaserror
dotnet test tests/Studio.Contracts.Tests -c Release --no-build
dotnet test tests/Studio.App.Tests -c Release --no-build

# 3. Kiểm định chéo đa ngôn ngữ & Engine Python
.\.venv\Scripts\python tests\verify_all.py
$env:PYTHONPATH="shared\contracts\python;src\Broadcast.Engine"
.\.venv\Scripts\python -m pytest shared\contracts\python\tests src\Broadcast.Engine\tests -q
```

### macOS (Apple Silicon / Intel)

```bash
# Yêu cầu: .NET 8 SDK, Python 3.11, FFmpeg (brew install ffmpeg), Google Chrome / Edge
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e shared/contracts/python -e src/Broadcast.Engine

# Chạy trực tiếp hoặc đóng gói thành ZeroOBSLiveStudio.app
dotnet run --project src/Studio.App -c Release
./tools/package_macos_app.sh --rid osx-arm64
open dist/macos/ZeroOBSLiveStudio.app
```
