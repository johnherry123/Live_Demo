"use client";

import React, { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { getRegionPreset, SHOPEE_REGIONS } from "@/lib/regions";
import type { PlatformType, ShopConnection, StreamTargetInput } from "@/lib/types";

const PLATFORM_PRESETS: Record<PlatformType, { label: string; defaultUrl: string }> = {
  shopee: { label: "Shopee Live", defaultUrl: "" },
  tiktok: { label: "TikTok Shop Live", defaultUrl: "rtmp://push.tiktokv.com/live/" },
  facebook: { label: "Facebook Fanpage", defaultUrl: "rtmps://live-api-s.facebook.com:443/rtmp/" },
  youtube: { label: "YouTube Live", defaultUrl: "rtmp://a.rtmp.youtube.com/live2" },
};

export function StreamWizardModal({
  open,
  shops,
  onClose,
  onCreate,
}: {
  open: boolean;
  shops: ShopConnection[];
  onClose: () => void;
  onCreate: (payload: {
    name: string;
    shop_id: string;
    region: string;
    resolution: string;
    auto_schedule_enabled: boolean;
    schedule_start_hm: string;
    schedule_end_hm: string;
    targets: StreamTargetInput[];
    dry_run: boolean;
    ai_mode: string;
  }) => Promise<void>;
}) {
  const [name, setName] = useState("Luồng Live Flash Sale 24/7");
  const [shopId, setShopId] = useState(shops[0]?.id ?? "");
  const [region, setRegion] = useState(shops[0]?.region ?? "VN");
  const [aiMode, setAiMode] = useState<"video_only" | "video_hybrid" | "ai_voice">("video_hybrid");
  const [resolution, setResolution] = useState("720x1280");
  const [autoSched, setAutoSched] = useState(false);
  const [startHm, setStartHm] = useState("09:00");
  const [endHm, setEndHm] = useState("23:00");
  const [dryRun, setDryRun] = useState(true);
  const [selectedPlatforms, setSelectedPlatforms] = useState<PlatformType[]>(["shopee"]);
  const [keys, setKeys] = useState<Record<PlatformType, string>>({
    shopee: "",
    tiktok: "",
    facebook: "",
    youtube: "",
  });
  const [urls, setUrls] = useState<Record<PlatformType, string>>({
    shopee: PLATFORM_PRESETS.shopee.defaultUrl,
    tiktok: PLATFORM_PRESETS.tiktok.defaultUrl,
    facebook: PLATFORM_PRESETS.facebook.defaultUrl,
    youtube: PLATFORM_PRESETS.youtube.defaultUrl,
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      if (!shopId && shops[0]) {
        setShopId(shops[0].id);
        setRegion(shops[0].region || "VN");
      }
      setTimeout(() => inputRef.current?.focus(), 30);
    }
  }, [open, shops, shopId]);

  const handleRegionChange = (nextRegion: string) => {
    setRegion(nextRegion);
  };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const togglePlat = (p: PlatformType) => {
    setSelectedPlatforms((prev) => (prev.includes(p) ? (prev.length > 1 ? prev.filter((x) => x !== p) : prev) : [...prev, p]));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !shopId) {
      setErr("Vui lòng nhập tên luồng và chọn gian hàng.");
      return;
    }
    setBusy(true);
    setErr("");
    try {
      const preset = getRegionPreset(region);
      const targets: StreamTargetInput[] = (Object.keys(PLATFORM_PRESETS) as PlatformType[]).map((p) => ({
        platform: p,
        label: p === "shopee" ? `Shopee Live ${preset.code}` : PLATFORM_PRESETS[p].label,
        rtmp_url: urls[p],
        stream_key: keys[p],
        enabled: selectedPlatforms.includes(p),
      }));
      await onCreate({
        name: name.trim(),
        shop_id: shopId,
        region,
        resolution,
        auto_schedule_enabled: autoSched,
        schedule_start_hm: startHm,
        schedule_end_hm: endHm,
        targets,
        dry_run: dryRun,
        ai_mode: aiMode,
      });
      onClose();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Không thể tạo luồng live");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="wizard-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[1px]"
    >
      <div className="max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-2xl border border-[#E5E5E0] bg-white p-6 shadow-2xl">
        <div className="flex items-center justify-between border-b border-[#E5E5E0] pb-3.5">
          <div>
            <h2 id="wizard-title" className="text-[17px] font-bold text-[#141413]">
              Tạo Luồng Live 24/7 mới
            </h2>
            <p className="text-[12px] text-[#78716C]">Thiết lập nguồn Shop, đa đích phát RTMP và lịch tự động lên sóng.</p>
          </div>
          <button
            type="button"
            aria-label="Đóng hộp thoại"
            onClick={onClose}
            className="cursor-pointer rounded-lg p-1.5 text-[#57534E] hover:bg-[#F5F5F4]"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-[12.5px] font-semibold text-[#44403C]">
              Tên Luồng Live
              <input
                ref={inputRef}
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="mt-1 w-full rounded-xl border border-[#D6D3CD] px-3 py-2 text-[13px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#E0141B]"
                placeholder="VD: Luồng Shopee SG Tối 20h"
              />
            </label>
            <label className="block text-[12.5px] font-semibold text-[#44403C]">
              Gian hàng áp dụng
              <select
                value={shopId}
                onChange={(e) => {
                  const id = e.target.value;
                  setShopId(id);
                  const found = shops.find((s) => s.id === id);
                  if (found?.region) handleRegionChange(found.region);
                }}
                className="mt-1 w-full rounded-xl border border-[#D6D3CD] bg-white px-3 py-2 text-[13px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#E0141B]"
              >
                {shops.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.shop_name} ({s.platform.toUpperCase()} • {s.region || "VN"})
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="grid gap-3 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3 sm:grid-cols-2">
            <label className="block text-[12px] font-semibold text-[#44403C]">
              Thị trường Shopee (Múi giờ, Tiền tệ & Giọng AI)
              <select
                value={region}
                onChange={(e) => handleRegionChange(e.target.value)}
                className="mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12.5px]"
              >
                {SHOPEE_REGIONS.map((r) => (
                  <option key={r.code} value={r.code}>
                    {r.label} — {r.currency} ({r.tzLabel})
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-[12px] font-semibold text-[#44403C]">
              Chế độ Âm thanh Live
              <select
                value={aiMode}
                onChange={(e) => setAiMode(e.target.value as "video_only" | "video_hybrid" | "ai_voice")}
                className="mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12.5px]"
              >
                <option value="video_hybrid">Video + Giọng AI đọc & trả lời ({region})</option>
                <option value="video_only">Treo Video quay sẵn + Giữ nguyên tiếng gốc</option>
                <option value="ai_voice">Chỉ Giọng AI + Nhạc nền</option>
              </select>
            </label>
          </div>

          <div>
            <div className="mb-2 text-[12.5px] font-semibold text-[#44403C]">Đích phát sóng đồng thời (Multi-RTMP)</div>
            <div className="flex flex-wrap gap-2">
              {(Object.keys(PLATFORM_PRESETS) as PlatformType[]).map((p) => {
                const active = selectedPlatforms.includes(p);
                return (
                  <button
                    key={p}
                    type="button"
                    onClick={() => togglePlat(p)}
                    className={`cursor-pointer rounded-xl border px-3 py-1.5 text-[12.5px] font-semibold transition ${
                      active
                        ? "border-[#E0141B] bg-[#FEF2F2] text-[#E0141B]"
                        : "border-[#E5E5E0] bg-white text-[#57534E] hover:bg-[#F5F5F4]"
                    }`}
                  >
                    {PLATFORM_PRESETS[p].label}
                  </button>
                );
              })}
            </div>

            <div className="mt-3 space-y-2.5">
              {selectedPlatforms.map((p) => (
                <div key={p} className="grid gap-2 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3 sm:grid-cols-2">
                  <label className="text-[11.5px] font-semibold text-[#57534E]">
                    RTMP URL ({PLATFORM_PRESETS[p].label})
                    <input
                      value={urls[p]}
                      onChange={(e) => setUrls((u) => ({ ...u, [p]: e.target.value }))}
                      placeholder={
                        p === "shopee" && getRegionPreset(region).shopeePortalUrl
                          ? `Dán URL từ ${getRegionPreset(region).shopeePortalUrl}`
                          : "Dán RTMP Server URL..."
                      }
                      className="font-mono-num mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px]"
                    />
                  </label>
                  <label className="text-[11.5px] font-semibold text-[#57534E]">
                    Stream Key (hoặc để trống nếu URL đã kèm key)
                    <input
                      type="password"
                      value={keys[p]}
                      onChange={(e) => setKeys((k) => ({ ...k, [p]: e.target.value }))}
                      placeholder="Dán Stream Key từ Shopee Creator..."
                      className="font-mono-num mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px]"
                    />
                  </label>
                </div>
              ))}
            </div>
          </div>

          <div className="grid gap-3 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3 sm:grid-cols-3">
            <label className="text-[12px] font-semibold text-[#44403C]">
              Độ phân giải 9:16
              <select
                value={resolution}
                onChange={(e) => setResolution(e.target.value)}
                className="mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12.5px]"
              >
                <option value="720x1280">720×1280 (Chuẩn VPS nhẹ)</option>
                <option value="1080x1920">1080×1920 Full HD</option>
              </select>
            </label>
            <label className="text-[12px] font-semibold text-[#44403C]">
              Giờ bắt đầu
              <input
                type="time"
                value={startHm}
                onChange={(e) => setStartHm(e.target.value)}
                className="font-mono-num mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12.5px]"
              />
            </label>
            <label className="text-[12px] font-semibold text-[#44403C]">
              Giờ kết thúc
              <input
                type="time"
                value={endHm}
                onChange={(e) => setEndHm(e.target.value)}
                className="font-mono-num mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12.5px]"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="flex cursor-pointer items-center gap-2 text-[12.5px] font-medium text-[#44403C]">
              <input
                type="checkbox"
                checked={autoSched}
                onChange={(e) => setAutoSched(e.target.checked)}
                className="h-4 w-4 accent-[#E0141B]"
              />
              Tự động lên/xuống sóng theo lịch
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-[12.5px] font-medium text-[#44403C]">
              <input
                type="checkbox"
                checked={dryRun}
                onChange={(e) => setDryRun(e.target.checked)}
                className="h-4 w-4 accent-[#E0141B]"
              />
              Bắt đầu ở chế độ Chạy thử (Dry-Run)
            </label>
          </div>

          {err && <div className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12.5px] font-medium text-red-700">{err}</div>}

          <div className="flex items-center justify-end gap-2.5 border-t border-[#E5E5E0] pt-4">
            <button
              type="button"
              onClick={onClose}
              className="cursor-pointer rounded-xl border border-[#D6D3CD] bg-white px-4 py-2 text-[13px] font-semibold text-[#44403C] hover:bg-[#F5F5F4]"
            >
              Huỷ
            </button>
            <button
              type="submit"
              disabled={busy}
              className="cursor-pointer rounded-xl bg-[#E0141B] px-5 py-2 text-[13px] font-bold text-white shadow-sm hover:bg-[#C21117] disabled:opacity-60"
            >
              {busy ? "Đang tạo..." : "Tạo Luồng Live"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
