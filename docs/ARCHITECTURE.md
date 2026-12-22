# Kiến trúc & Hợp đồng dữ liệu (macOS + Windows)

## 1. Cây thư mục Monorepo

```
Live_demo/
├─ AiLiveCommerce.sln
├─ Directory.Build.props                  # Nullable, TreatWarningsAsErrors, LangVersion 12
├─ docs/ARCHITECTURE.md
│
├─ shared/contracts/                      # NGUỒN SỰ THẬT DUY NHẤT giữa .NET và Python
│  ├─ sqlite/migrations/
│  │   ├─ 0001_core_schema.sql            # 5 bảng SRS §6.1 + live_sessions
│  │   ├─ 0002_runtime_support.sql        # filler_templates/audios, guardrail_keywords
│  │   └─ 0003_seed_defaults.sql          # filler Phụ lục C + từ cấm Guardrails
│  ├─ schemas/                            # JSON Schema draft 2020-12
│  │   ├─ avpkg-manifest.schema.json
│  │   ├─ ipc.schema.json                 # 13 command + 8 event
│  │   ├─ llm-sales-reply.schema.json
│  │   └─ db/{aliases,variants-stock,size-rules,broll-map}.schema.json
│  ├─ fixtures/                           # bộ dữ liệu golden dùng cho CẢ hai phía test
│  ├─ dotnet/Studio.Contracts/            # net8.0: DTO + validator + SqliteMigrator
│  └─ python/avlive_contracts/            # pydantic v2: DTO + validator + preview SHM path
│
├─ src/Studio.Core/                       # Core Library (net8.0 — không phụ thuộc OS/UI)
│  ├─ LiveRoomCoordinator.cs              # Điều phối phòng live + xoay vòng kịch bản + Whisper/Mic
│  ├─ Infrastructure/AppPaths.cs          # Đường dẫn chuẩn AppData (Win) / Application Support (macOS) + SHM file
│  ├─ Persistence/StudioRepository.cs     # SQLite single-writer (shops, avatars, SKUs, scripts, logs)
│  ├─ Cdp/ShopeeCdpBridge.cs              # Lắng nghe thụ động CDP + ActionThrottle + DomPruner
│  ├─ Cdp/ShopeePayloadInterpreter.cs     # Trích xuất bình luận, giỏ/tồn kho, RTMP/StreamKey
│  ├─ Cdp/ChromiumCdpSession.cs           # Khởi chạy Chrome/Edge CDP WebSocket cô lập profile/proxy (Win + macOS)
│  ├─ Brain/SalesBrainService.cs          # DeterministicSizeLookup + LLM + Output Guardrails + Q&A
│  ├─ Text/VietnameseSpeechNormalizer.cs  # Chuẩn hoá số/đơn vị TTS & lọc từ cấm đầu ra
│  ├─ Network/ProxyProber.cs              # Đo độ trễ TCP & cảnh báo SOCKS5 user:pass
│  ├─ Settings/ShopUiSettingsStore.cs     # Persona, Q&A, độ phân giải, lịch phát 24/7 theo shop
│  ├─ Ipc/EngineWebSocketHub.cs           # WS client + heartbeat + ACK + ProcessHost
│  └─ Preview/SharedMemoryPreviewReader.cs# Đọc SHM BGRA 9:16 seqlock (Windows named / macOS file-backed)
│
├─ src/Studio.App/                        # Process A — Desktop UI (.NET 8 + Avalonia UI 11, net8.0)
│  ├─ Program.cs / App.cs                 # Điểm vào Avalonia Desktop (--ui), DB (--db), hoặc contract check
│  └─ UI/                                 # MainWindow, AvatarStudioView, LiveRoomView, MultiShopView, SkuConfigDialogs
│
├─ src/Broadcast.Engine/                  # Process B (Python 3.11)
│  ├─ pyproject.toml
│  └─ broadcast_engine/
│      ├─ __init__.py                     # FPS=25, FRAME_INTERVAL_NS=40ms
│      ├─ __main__.py                     # CLI --host/--port/--profile/--dry-run-sink
│      ├─ engine.py                       # Orchestrator + vòng tick ưu tiên cao
│      ├─ pacing/monotonic_pacer.py       # MonotonicFramePacer 40ms + WindowsTimerResolution
│      ├─ audio/dual_queue.py             # DualAudioQueue + BaseScriptQueue + PriorityInterruptQueue
│      ├─ tts/{normalizer,engine,vieneu}.py
│      ├─ avpkg/{builder,loader,cursor,facemesh_gate,matting}.py
│      ├─ lipsync/{base,baseline,onnx_lip,registry}.py # TensorRT / CUDA / CoreML / CPU
│      ├─ compositing/{five_layer,broll,text_render}.py # Unicode font fallback Win + macOS
│      ├─ output/{ffmpeg_pusher,net_relay,relay_child,profile}.py # h264_nvenc / h264_videotoolbox / libx264
│      ├─ preview/shm_writer.py           # Windows named mmap & POSIX/macOS file-backed mmap
│      └─ ipc/controller.py               # WebSocket server 127.0.0.1 + Auth + Stats
│
├─ tools/
│  └─ package_macos_app.sh                # Đóng gói ZeroOBSLiveStudio.app (osx-arm64 / osx-x64)
│
└─ tests/
   ├─ Studio.Contracts.Tests/             # xUnit net8.0 (80 test)
   ├─ Studio.App.Tests/                   # xUnit + Avalonia.Headless.XUnit net8.0
   └─ verify_all.py                       # GATE-01..07 đa ngôn ngữ
```

## 2. Luồng IPC & Đa nền tảng

```mermaid
sequenceDiagram
    participant S as Studio.App (Avalonia + Studio.Core, WS client)
    participant E as Broadcast.Engine (Python, WS server 127.0.0.1)
    S->>E: HANDSHAKE (auth_token, shopee_uid, data_root)
    E-->>S: HANDSHAKE_OK (preview_shm_name, engines, nvenc)
    S->>E: LOAD_AVATAR / PRECACHE_AUDIO / SET_BASE_SCRIPT
    E-->>S: ACK + PRECACHE_RESULT
    S->>E: START_BROADCAST (rtmp_url, stream_key)
    loop mỗi 1-5 s
        E-->>S: ENGINE_STATE / ENGINE_STATS
    end
    S->>E: ENQUEUE_INTERRUPT_SPEECH (trace_id, filler_wav_id, scene_overlay)
    E-->>S: ACK, SPEECH_PROGRESS(FILLER STARTED), SPEECH_PROGRESS(INTERRUPT STARTED/FINISHED)
    E--)S: [Data Plane] SHM BGRA 9:16 (Win named mapping / macOS file-backed .shm)
```

* **Control Plane**: WebSocket text frame = 1 JSON object; C#→Python mang `command`, Python→C# mang `event`. Mọi lệnh ACK theo `msg_id`.
* **Data Plane**: Header 64 byte + 2 slot BGRA (seqlock). Trên Windows dùng `MemoryMappedFile` có tên kernel; trên macOS/POSIX (và dự phòng Windows) dùng tệp ánh xạ tại `<data_root>/.shm/<shm_name>.shm`.
* **Shopee CDP Bridge**: Khởi chạy Chrome/Edge độc lập với `--user-data-dir` riêng từng gian hàng và `--remote-debugging-port=0`, xử lý xác thực Proxy (`Fetch.enable` / `Fetch.authRequired`) trên WebSocket hai chiều, tương thích đồng nhất trên macOS và Windows.
* **Hardware Video & AI**: Windows dùng `TensorRT/CUDA` + `h264_nvenc` (tự dự phòng `CPU` + `libx264`); macOS dùng `CoreMLExecutionProvider` + `h264_videotoolbox` (tự dự phòng `CPU` + `libx264`).
* **Bảo mật**: `stream_key` và `auth_token` không bao giờ lưu vào DB hay log (`IpcSerializer.ToLogString` / `ipc.redact`).

## 3. Cơ chế chống lệch hợp đồng

| Lớp bảo vệ | Cách làm |
|---|---|
| JSON Schema là chuẩn | Mọi fixture phải hợp lệ với schema; mọi fixture *invalid* phải bị schema **và** cả hai phía code từ chối |
| Hai phía độc lập | pydantic (`extra="forbid"`) và System.Text.Json (`UnmappedMemberHandling.Disallow`, `required`) |
| Round-trip | fixture → model → JSON → so sánh chuẩn tắc (cả hai ngôn ngữ) |
| Wire enum | `[EnumMember]` tường minh; không dùng tên enum C# |
| Migrations | cùng thuật toán checksum (SHA-256, CRLF→LF); DB tạo bởi Python được C# nhận và ngược lại |
| Golden bytes | header Preview SHM có test cùng chuỗi hex ở C# & Python |

## 4. Quyết định thiết kế đáng chú ý (bổ sung so với SRS)

1. **IPC có header**: SRS §6.3 chỉ có payload; thêm `protocol_version`, `msg_id`, `sent_at_ms`, `trace_id`. Payload SRS nguyên văn vẫn hợp lệ khi được bọc header (có test).
2. **Python là WS server, C# là client**: `HANDSHAKE` mang `auth_token` ngẫu nhiên để tiến trình lạ trên localhost không điều khiển được Engine.
3. **Tách `Studio.Core` & Avalonia UI**: Toàn bộ logic nghiệp vụ (`SalesBrainService`, `StudioRepository`, `ShopeeCdpBridge`, `ChromiumCdpSession`, `EngineWebSocketHub`, `SharedMemoryPreviewReader`) biên dịch thuần `net8.0` không phụ thuộc WinForms/WebView2.
