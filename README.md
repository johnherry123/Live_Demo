# Bystream Center — Web App + Server 24/7 Livestream Studio

Kiến trúc **Web Dashboard (Next.js App Router)** + **Streaming Server (Python FastAPI + PyAV/FFmpeg 24/7)** mô phỏng trực tiếp mô hình điều phối `center.bystream.io/luong-live`. Tắt trình duyệt hoặc tắt máy tính cá nhân, luồng phát trên Server/VPS vẫn chạy liên tục 24/7.

## 4 Phân hệ Chính

1. **`/luong-live` — Điều phối Luồng live**: Tạo và chạy nhiều luồng live 24/7 cùng lúc, cấu hình đa đích RTMP (**Shopee, TikTok Shop, Facebook, YouTube**), chế độ Chạy thử (Dry-Run) an toàn, tự động lên/xuống sóng theo khung giờ VN, xem Monitor 9:16 trực tiếp từ Server (`25 FPS`).
2. **`/studio` — Studio & Máy cắt cảnh**: Quản lý nhiều cảnh quay (`CẢNH 1 / 2 / 3`), **tách phông xanh & thay Background**, chèn **Banner xuyên suốt chọn 4 góc hiển thị**, phát **Video TVC Promo** xen kẽ, và bảng quy tắc **Video Reply 0ms / AI Voice (`edge-tts`)**.
3. **`/san-pham` — AI Product Engine**: Thêm/xoá sản phẩm, cập nhật tồn kho biến thể ngay trong lúc đang live, **Ghim lên Live 1-Click**, bảng Size chiều cao/cân nặng & gợi ý màu thay thế khi hết hàng, tự sinh 5 kịch bản sạch từ cấm.
4. **`/ket-noi` — Kết nối Đa sàn & Hộp Bình luận Hợp nhất**: Quản lý đa gian hàng + Proxy, gom bình luận đa sàn, lọc **Guardrails** (chặn Prompt Injection, SĐT, Zalo, chuyển khoản ngoài sàn) và thống kê doanh thu/đơn hàng.

## Chạy cục bộ (Windows / macOS / Linux)

```powershell
# Windows:
.\start_dev.ps1
```

```bash
# macOS / Linux:
chmod +x start_dev.sh && ./start_dev.sh
```

Mở trình duyệt vào `http://localhost:3000/luong-live`.

## Triển khai VPS 24/7 bằng Docker

```bash
docker compose up -d --build
```
