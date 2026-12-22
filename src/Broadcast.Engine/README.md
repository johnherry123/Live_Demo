# Broadcast.Engine (Process B)

Tiến trình Python 3.11 chạy vòng phát sóng 25 FPS. Xem `docs/ARCHITECTURE.md` (§1, §2) và `shared/contracts`.

## Chạy

```powershell
$env:AVLIVE_AUTH_TOKEN = "<chuỗi ngẫu nhiên >= 32 ký tự>"      # BẮT BUỘC (không nhận qua dòng lệnh)
cd src\Broadcast.Engine
..\..\.venv\Scripts\python -m broadcast_engine --host 127.0.0.1 --port 0 `
    [--profile auto|cpu|gpu] [--lipsync auto|baseline] [--tts auto|synthetic|vieneu] `
    [--dry-run-sink out.flv] [--assets-root DIR] [--cpu-scale 0.5] [--x264-preset veryfast]
```

stdout: đúng một dòng `{"event":"ENGINE_LISTENING","host":"127.0.0.1","port":N,"profile":"cpu|gpu","pid":P}`; log -> stderr;
thoát mã 0 khi nhận `SHUTDOWN`. `pid` là pid THẬT của Engine (venv `python.exe` trên Windows là launcher nên
`Process.Id` của tiến trình con do C# khởi chạy có thể khác).

## Profile

* `auto` thăm dò bằng cách mở thật encoder `h264_nvenc`; không được -> `cpu` (libx264, zerolatency, CBR-ish, GOP 2 s).
* `gpu` ép NVENC; nếu không có, `START_BROADCAST` bị `REJECTED (NVENC_UNAVAILABLE)`.
* `--dry-run-sink` ghi ra tệp cục bộ (không đụng mạng, bỏ qua `rtmp_url`/`stream_key`).

## Test / benchmark

```powershell
cd src\Broadcast.Engine; ..\..\.venv\Scripts\python -m pytest
..\..\.venv\Scripts\python tools\engine_benchmark.py --duration 25
..\..\.venv\Scripts\python tools\engine_make_avpkg.py --video <mp4> --out <dir.avpkg> --shop shopee_vn_882910
```
