"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Clapperboard,
  Film,
  Image as ImageIcon,
  Layers,
  MessageSquareCode,
  Play,
  Plus,
  Save,
  Sparkles,
  Trash2,
  Upload,
  Volume2,
} from "lucide-react";
import { api } from "@/lib/api";
import { getRegionPreset, SHOPEE_REGIONS, VOICE_OPTIONS } from "@/lib/regions";
import type {
  BackgroundMode,
  BannerPosition,
  LiveStreamChannel,
  MediaAssetItem,
  ProductItem,
  ReplyMode,
  SceneItem,
  VideoReplyRule,
} from "@/lib/types";
import { LiveMonitorPlayer } from "@/components/LiveMonitorPlayer";
import { FalAvatarPanel } from "@/components/FalAvatarPanel";

const POSITIONS: { id: BannerPosition; label: string }[] = [
  { id: "top-left", label: "Trên Trái" },
  { id: "top-right", label: "Trên Phải" },
  { id: "bottom-left", label: "Dưới Trái" },
  { id: "bottom-right", label: "Dưới Phải" },
];

export default function StudioPage() {
  const [streams, setStreams] = useState<LiveStreamChannel[]>([]);
  const [streamId, setStreamId] = useState("");
  const [media, setMedia] = useState<MediaAssetItem[]>([]);
  const [products, setProducts] = useState<ProductItem[]>([]);
  const [rules, setRules] = useState<VideoReplyRule[]>([]);
  const [snapNonce, setSnapNonce] = useState(0);
  const [notice, setNotice] = useState("");

  // Rule creator form
  const [newRuleName, setNewRuleName] = useState("");
  const [newRuleKw, setNewRuleKw] = useState("");
  const [newRuleMode, setNewRuleMode] = useState<ReplyMode>("video_reply");
  const [newRuleClip, setNewRuleClip] = useState("");
  const [newRuleSpoken, setNewRuleSpoken] = useState("");
  const [newRuleChat, setNewRuleChat] = useState("");

  const loadData = useCallback(async () => {
    const [st, lib] = await Promise.all([api.listStreams(), api.listMedia()]);
    setStreams(st);
    setMedia(lib);
    const chosenId = streamId && st.some((x) => x.id === streamId) ? streamId : st[0]?.id ?? "";
    setStreamId(chosenId);
    const chosen = st.find((x) => x.id === chosenId);
    if (chosen) {
      const [prods, rls] = await Promise.all([api.listProducts(chosen.shop_id), api.listReplyRules(chosen.shop_id)]);
      setProducts(prods);
      setRules(rls);
      const firstVideo = lib.find((m) => m.kind === "video");
      if (!newRuleClip && firstVideo) setNewRuleClip(firstVideo.path);
    }
  }, [streamId, newRuleClip]);

  useEffect(() => {
    loadData().catch(() => {});
  }, [loadData]);

  const active = streams.find((x) => x.id === streamId) ?? null;

  const updateLocalStream = (updater: (s: LiveStreamChannel) => LiveStreamChannel) => {
    if (!active) return;
    setStreams((prev) => prev.map((x) => (x.id === active.id ? updater(x) : x)));
  };

  const showToast = (msg: string) => {
    setNotice(msg);
    setSnapNonce((n) => n + 1);
    setTimeout(() => setNotice(""), 3500);
  };

  const persistStudio = async (s: LiveStreamChannel, label: string) => {
    const updated = await api.patchStream(s.id, {
      region: s.region,
      scenes: s.scenes,
      active_scene_id: s.active_scene_id,
      auto_rotate_sec: s.auto_rotate_sec,
      banner: s.banner,
      tvc: s.tvc,
      ai_host: s.ai_host,
    });
    setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
    showToast(label);
  };

  const handleUploadFile = async (e: React.ChangeEvent<HTMLInputElement>, onDone: (item: MediaAssetItem) => void) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const item = await api.uploadMedia(f);
    setMedia((prev) => [item, ...prev]);
    onDone(item);
    showToast(`Đã tải lên '${item.name}' (${item.size_kb} KB)`);
  };

  if (!active) {
    return <div className="py-12 text-center text-sm text-[#78716C]">Đang tải dữ liệu Studio...</div>;
  }

  const videoAssets = media.filter((m) => m.kind === "video");
  const audioAssets = media.filter((m) => m.kind === "audio");
  const allVisualAssets = media.filter((m) => m.kind === "video" || m.kind === "image");
  const imageAssets = media.filter((m) => m.kind === "image");

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-bold tracking-tight text-[#141413]">Studio & Máy cắt cảnh</h1>
          <p className="text-[13px] text-[#57534E]">
            Chuyển cảnh CẢNH 1 / 2 / 3, tách phông xanh, đặt Banner 4 góc, chèn TVC & cấu hình Video Reply trả lời khách 0ms.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <span className="text-[12px] font-semibold text-[#57534E]">Luồng đang chỉnh:</span>
          <select
            value={active.id}
            onChange={(e) => setStreamId(e.target.value)}
            className="rounded-xl border border-[#D6D3CD] bg-white px-3 py-2 text-[13px] font-semibold text-[#141413]"
          >
            {streams.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[#D6D3CD] bg-white px-3 py-2 text-[12.5px] font-semibold hover:bg-[#F5F5F4]">
            <Upload className="h-3.5 w-3.5 text-[#E0141B]" />
            Tải Video / Ảnh / Nhạc
            <input type="file" accept=".mp4,.mov,.webm,.mkv,.png,.jpg,.jpeg,.webp,.mp3,.wav,.m4a" className="hidden" onChange={(e) => handleUploadFile(e, () => {})} />
          </label>
        </div>
      </div>

      {notice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-[13px] font-medium text-emerald-800">{notice}</div>
      )}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left Studio Controls */}
        <div className="space-y-5 lg:col-span-7">
          {/* 1. Máy cắt cảnh & Background Green-Screen */}
          <section className="rounded-2xl border border-[#E5E5E0] bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#F0EFEA] pb-3">
              <div>
                <div className="flex items-center gap-2">
                  <Clapperboard className="h-4 w-4 text-[#E0141B]" />
                  <h2 className="text-[15px] font-bold text-[#141413]">Máy cắt cảnh & Thay Background (Phông xanh)</h2>
                </div>
                <p className="mt-0.5 text-[11.5px] text-[#78716C]">
                  Hỗ trợ tải Video MP4 người thật quay sẵn hoặc dùng Ảnh chân dung (AI tự chớp mắt, gật đầu & nhép môi 25 FPS).
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    const nextIdx = active.scenes.length + 1;
                    const newScene: SceneItem = {
                      id: `sc_${Date.now()}`,
                      name: `CẢNH ${nextIdx}`,
                      title: `Cảnh quay ${nextIdx}`,
                      kind: "host_loop",
                      media_path: allVisualAssets[0]?.path ?? "",
                      duration_sec: 15,
                      background_mode: "original",
                      chroma_bg_path: imageAssets[0]?.path ?? "",
                      order_index: active.scenes.length,
                    };
                    updateLocalStream((s) => ({ ...s, scenes: [...s.scenes, newScene] }));
                  }}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#D6D3CD] px-2.5 py-1 text-[12px] font-semibold hover:bg-[#F5F5F4]"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Thêm Cảnh
                </button>
                <button
                  type="button"
                  onClick={() => persistStudio(active, "Đã lưu danh sách Cảnh & chuyển lên Server!")}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[#E0141B] px-3 py-1.5 text-[12px] font-bold text-white hover:bg-[#C21117]"
                >
                  <Save className="h-3.5 w-3.5" />
                  Lưu Cảnh
                </button>
              </div>
            </div>

            <div className="mt-4 space-y-3">
              {active.scenes.map((sc, idx) => {
                const isAct = sc.id === active.active_scene_id;
                return (
                  <div
                    key={sc.id}
                    className={`rounded-xl border p-3.5 ${isAct ? "border-[#E0141B] bg-[#FEF2F2]/40" : "border-[#E5E5E0] bg-[#FAF9F7]"}`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className={`rounded-md px-2 py-0.5 text-[11px] font-bold ${isAct ? "bg-[#E0141B] text-white" : "bg-white text-[#44403C] ring-1 ring-[#E5E5E0]"}`}>
                          {sc.name}
                        </span>
                        <input
                          value={sc.title}
                          onChange={(e) =>
                            updateLocalStream((s) => ({
                              ...s,
                              scenes: s.scenes.map((item, i) => (i === idx ? { ...item, title: e.target.value } : item)),
                            }))
                          }
                          className="rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1 text-[12.5px] font-semibold"
                        />
                      </div>

                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={async () => {
                            await persistStudio(active, `Đã chuyển ngay sang ${sc.name}`);
                            const updated = await api.switchScene(active.id, sc.id);
                            setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
                            setSnapNonce((n) => n + 1);
                          }}
                          className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[#141413] px-2.5 py-1 text-[11.5px] font-bold text-white hover:bg-black"
                        >
                          <Play className="h-3 w-3" />
                          Cắt sang cảnh này
                        </button>
                        {active.scenes.length > 1 && (
                          <button
                            type="button"
                            aria-label="Xoá cảnh"
                            onClick={() =>
                              updateLocalStream((s) => ({ ...s, scenes: s.scenes.filter((_, i) => i !== idx) }))
                            }
                            className="cursor-pointer rounded-lg p-1 text-[#78716C] hover:bg-red-50 hover:text-red-600"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="mt-3 grid gap-2.5 sm:grid-cols-3">
                      <label className="text-[11.5px] font-semibold text-[#57534E]">
                        Video / Ảnh gốc cảnh
                        <select
                          value={sc.media_path}
                          onChange={(e) =>
                            updateLocalStream((s) => ({
                              ...s,
                              scenes: s.scenes.map((item, i) => (i === idx ? { ...item, media_path: e.target.value } : item)),
                            }))
                          }
                          className="mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2 py-1.5 text-[12px]"
                        >
                          {allVisualAssets.map((m) => (
                            <option key={m.path} value={m.path}>
                              [{m.kind === "video" ? "MP4" : "IMG"}] {m.name}
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="text-[11.5px] font-semibold text-[#57534E]">
                        Tự ghim Sản phẩm khi cắt cảnh
                        <select
                          value={sc.auto_pin_product_id ?? ""}
                          onChange={(e) =>
                            updateLocalStream((s) => ({
                              ...s,
                              scenes: s.scenes.map((item, i) =>
                                i === idx ? { ...item, auto_pin_product_id: e.target.value || null } : item,
                              ),
                            }))
                          }
                          className="mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2 py-1.5 text-[12px]"
                        >
                          <option value="">Giữ nguyên ghim hiện tại</option>
                          {products.map((p) => (
                            <option key={p.id} value={p.id}>
                              MÃ {String(p.pin_index).padStart(2, "0")} • {p.name}
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="text-[11.5px] font-semibold text-[#57534E]">
                        Tách phông xanh & Đổi nền
                        <select
                          value={sc.background_mode}
                          onChange={(e) =>
                            updateLocalStream((s) => ({
                              ...s,
                              scenes: s.scenes.map((item, i) =>
                                i === idx ? { ...item, background_mode: e.target.value as BackgroundMode } : item,
                              ),
                            }))
                          }
                          className="mt-1 w-full rounded-lg border border-[#D6D3CD] bg-white px-2 py-1.5 text-[12px]"
                        >
                          <option value="original">Giữ nền gốc</option>
                          <option value="chroma_green">Tách phông xanh & Thay nền Studio</option>
                        </select>
                      </label>
                    </div>

                    {sc.background_mode === "chroma_green" && (
                      <div className="mt-2.5 flex items-center gap-2">
                        <ImageIcon className="h-3.5 w-3.5 text-[#57534E]" />
                        <span className="text-[11.5px] font-semibold text-[#57534E]">Ảnh Background thay thế:</span>
                        <select
                          value={sc.chroma_bg_path}
                          onChange={(e) =>
                            updateLocalStream((s) => ({
                              ...s,
                              scenes: s.scenes.map((item, i) => (i === idx ? { ...item, chroma_bg_path: e.target.value } : item)),
                            }))
                          }
                          className="rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1 text-[12px]"
                        >
                          {imageAssets.map((m) => (
                            <option key={m.path} value={m.path}>
                              {m.name}
                            </option>
                          ))}
                        </select>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </section>

          {/* 2. Banner Xuyên Suốt + 4-Corner Selector & Video TVC */}
          <div className="grid gap-5 md:grid-cols-2">
            {/* Banner 4 góc */}
            <section className="rounded-2xl border border-[#E5E5E0] bg-white p-5">
              <div className="flex items-center justify-between border-b border-[#F0EFEA] pb-3">
                <div className="flex items-center gap-2">
                  <Layers className="h-4 w-4 text-[#E0141B]" />
                  <h2 className="text-[14.5px] font-bold">Banner xuyên suốt</h2>
                </div>
                <label className="flex cursor-pointer items-center gap-1.5 text-[12px] font-semibold">
                  <input
                    type="checkbox"
                    checked={active.banner.enabled}
                    onChange={(e) => updateLocalStream((s) => ({ ...s, banner: { ...s.banner, enabled: e.target.checked } }))}
                    className="h-4 w-4 accent-[#E0141B]"
                  />
                  Hiển thị
                </label>
              </div>

              <div className="mt-3 space-y-2.5">
                <input
                  value={active.banner.text}
                  onChange={(e) => updateLocalStream((s) => ({ ...s, banner: { ...s.banner, text: e.target.value } }))}
                  placeholder="Tiêu đề Banner (VD: ƯU ĐÃI HÔM NAY SALE 50%)"
                  className="w-full rounded-xl border border-[#D6D3CD] px-3 py-1.5 text-[12.5px] font-semibold"
                />
                <input
                  value={active.banner.subtext}
                  onChange={(e) => updateLocalStream((s) => ({ ...s, banner: { ...s.banner, subtext: e.target.value } }))}
                  placeholder="Dòng phụ..."
                  className="w-full rounded-xl border border-[#D6D3CD] px-3 py-1.5 text-[12px]"
                />
                <div>
                  <div className="mb-1.5 text-[11.5px] font-semibold text-[#57534E]">Vị trí hiển thị (4 góc khung hình)</div>
                  <div className="grid grid-cols-2 gap-1.5">
                    {POSITIONS.map((pos) => {
                      const sel = active.banner.position === pos.id;
                      return (
                        <button
                          key={pos.id}
                          type="button"
                          onClick={() =>
                            updateLocalStream((s) => ({ ...s, banner: { ...s.banner, position: pos.id } }))
                          }
                          className={`cursor-pointer rounded-lg border px-2.5 py-1.5 text-[11.5px] font-semibold ${
                            sel ? "border-[#E0141B] bg-[#FEF2F2] text-[#E0141B]" : "border-[#E5E5E0] bg-[#FAF9F7] text-[#57534E]"
                          }`}
                        >
                          {pos.label}
                        </button>
                      );
                    })}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => persistStudio(active, "Đã áp dụng Banner lên luồng Live!")}
                  className="w-full cursor-pointer rounded-xl bg-[#E0141B] py-2 text-[12.5px] font-bold text-white hover:bg-[#C21117]"
                >
                  Cập nhật Banner
                </button>
              </div>
            </section>

            {/* Video TVC */}
            <section className="rounded-2xl border border-[#E5E5E0] bg-white p-5">
              <div className="flex items-center justify-between border-b border-[#F0EFEA] pb-3">
                <div className="flex items-center gap-2">
                  <Film className="h-4 w-4 text-[#E0141B]" />
                  <h2 className="text-[14.5px] font-bold">Phát Video TVC Promo</h2>
                </div>
                <label className="flex cursor-pointer items-center gap-1.5 text-[12px] font-semibold">
                  <input
                    type="checkbox"
                    checked={active.tvc.enabled}
                    onChange={(e) => updateLocalStream((s) => ({ ...s, tvc: { ...s.tvc, enabled: e.target.checked } }))}
                    className="h-4 w-4 accent-[#E0141B]"
                  />
                  Bật
                </label>
              </div>

              <div className="mt-3 space-y-2.5">
                <label className="block text-[11.5px] font-semibold text-[#57534E]">
                  Video TVC (.mp4)
                  <select
                    value={active.tvc.media_path}
                    onChange={(e) => {
                      const found = videoAssets.find((x) => x.path === e.target.value);
                      updateLocalStream((s) => ({
                        ...s,
                        tvc: { ...s.tvc, media_path: e.target.value, title: found?.name ?? s.tvc.title },
                      }));
                    }}
                    className="mt-1 w-full rounded-xl border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px]"
                  >
                    {videoAssets.map((m) => (
                      <option key={m.path} value={m.path}>
                        {m.name} ({m.size_kb} KB)
                      </option>
                    ))}
                  </select>
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <label className="text-[11.5px] font-semibold text-[#57534E]">
                    Chu kỳ phát (phút)
                    <input
                      type="number"
                      min={1}
                      max={120}
                      value={active.tvc.interval_minutes}
                      onChange={(e) =>
                        updateLocalStream((s) => ({ ...s, tvc: { ...s.tvc, interval_minutes: Number(e.target.value) || 15 } }))
                      }
                      className="font-mono-num mt-1 w-full rounded-xl border border-[#D6D3CD] px-2.5 py-1.5 text-[12px]"
                    />
                  </label>
                  <label className="text-[11.5px] font-semibold text-[#57534E]">
                    Thời lượng (giây)
                    <input
                      type="number"
                      min={5}
                      max={120}
                      value={active.tvc.duration_sec}
                      onChange={(e) =>
                        updateLocalStream((s) => ({ ...s, tvc: { ...s.tvc, duration_sec: Number(e.target.value) || 15 } }))
                      }
                      className="font-mono-num mt-1 w-full rounded-xl border border-[#D6D3CD] px-2.5 py-1.5 text-[12px]"
                    />
                  </label>
                </div>
                <div className="flex gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => persistStudio(active, "Đã lưu cấu hình Video TVC!")}
                    className="flex-1 cursor-pointer rounded-xl border border-[#D6D3CD] bg-[#FAF9F7] py-2 text-[12px] font-bold"
                  >
                    Lưu TVC
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await persistStudio(active, "Đã lưu TVC");
                      try {
                        await api.triggerTvc(active.id);
                        showToast(`Đang cắt sang TVC ${active.tvc.title}!`);
                      } catch (ex) {
                        showToast(ex instanceof Error ? ex.message : "Hãy Bắt đầu Live trước khi phát TVC.");
                      }
                    }}
                    className="flex-1 cursor-pointer rounded-xl bg-[#141413] py-2 text-[12px] font-bold text-white hover:bg-black"
                  >
                    Phát TVC ngay
                  </button>
                </div>
              </div>
            </section>
          </div>

          {/* 2b. Chế độ Âm thanh, Ngôn ngữ Shopee Nước ngoài & Nhạc nền */}
          <section className="rounded-2xl border border-[#E5E5E0] bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#F0EFEA] pb-3">
              <div className="flex items-center gap-2">
                <Volume2 className="h-4 w-4 text-[#E0141B]" />
                <div>
                  <h2 className="text-[15px] font-bold text-[#141413]">Âm thanh gốc, Giọng đọc Đa quốc gia & Nhạc nền</h2>
                  <p className="text-[11.5px] text-[#78716C]">
                    Chọn giữ nguyên tiếng gốc của Video MP4 khi treo Shopee nước ngoài hoặc bật AI nói theo ngôn ngữ khu vực.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => persistStudio(active, "Đã lưu cấu hình Âm thanh & Thị trường!")}
                className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[#E0141B] px-3 py-1.5 text-[12px] font-bold text-white hover:bg-[#C21117]"
              >
                <Save className="h-3.5 w-3.5" />
                Lưu Âm thanh
              </button>
            </div>

            <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-3">
              {[
                { id: "video_only", title: "Chỉ Video + Tiếng gốc", desc: "Giữ 100% tiếng Video MP4 quay sẵn, AI không nói đè." },
                { id: "video_hybrid", title: "Video + Giọng AI chèn", desc: "Tự giảm nhỏ tiếng video khi AI đọc kịch bản/trả lời." },
                { id: "ai_voice", title: "Chỉ Giọng AI + BGM", desc: "Tắt tiếng video gốc, dùng giọng AI & nhạc nền." },
              ].map((m) => {
                const sel = (active.ai_host.mode || "video_hybrid") === m.id;
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => updateLocalStream((s) => ({ ...s, ai_host: { ...s.ai_host, mode: m.id } }))}
                    className={`cursor-pointer rounded-xl border p-3 text-left transition ${
                      sel ? "border-[#E0141B] bg-[#FEF2F2]/60" : "border-[#E5E5E0] bg-[#FAF9F7] hover:bg-[#F0EFEA]"
                    }`}
                  >
                    <div className={`text-[12.5px] font-bold ${sel ? "text-[#E0141B]" : "text-[#141413]"}`}>{m.title}</div>
                    <div className="mt-0.5 text-[11px] text-[#57534E]">{m.desc}</div>
                  </button>
                );
              })}
            </div>

            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <label className="text-[11.5px] font-semibold text-[#57534E]">
                Thị trường hiển thị Giá & Múi giờ
                <select
                  value={active.region || "VN"}
                  onChange={(e) => {
                    const reg = e.target.value;
                    const preset = getRegionPreset(reg);
                    updateLocalStream((s) => ({
                      ...s,
                      region: reg,
                      ai_host: { ...s.ai_host, voice_id: preset.defaultVoice },
                    }));
                  }}
                  className="mt-1 w-full rounded-xl border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12.5px]"
                >
                  {SHOPEE_REGIONS.map((r) => (
                    <option key={r.code} value={r.code}>
                      {r.label} ({r.currency} • {r.tzLabel})
                    </option>
                  ))}
                </select>
              </label>

              <label className="text-[11.5px] font-semibold text-[#57534E]">
                Giọng MC AI (Đa ngôn ngữ)
                <select
                  value={active.ai_host.voice_id}
                  onChange={(e) => updateLocalStream((s) => ({ ...s, ai_host: { ...s.ai_host, voice_id: e.target.value } }))}
                  className="mt-1 w-full rounded-xl border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12.5px]"
                >
                  {VOICE_OPTIONS.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <div className="mt-3 grid items-end gap-3 sm:grid-cols-3">
              <label className="text-[11.5px] font-semibold text-[#57534E]">
                Nhạc nền (.mp3 / .wav)
                <select
                  value={active.ai_host.bgm_path}
                  onChange={(e) => updateLocalStream((s) => ({ ...s, ai_host: { ...s.ai_host, bgm_path: e.target.value } }))}
                  className="mt-1 w-full rounded-xl border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px]"
                >
                  <option value="">Không dùng nhạc nền</option>
                  {audioAssets.map((a) => (
                    <option key={a.path} value={a.path}>
                      {a.name} ({a.size_kb} KB)
                    </option>
                  ))}
                </select>
              </label>

              <label className="text-[11.5px] font-semibold text-[#57534E]">
                Tốc độ đọc AI ({active.ai_host.voice_speed_pct}%)
                <input
                  type="range"
                  min={80}
                  max={125}
                  value={active.ai_host.voice_speed_pct}
                  onChange={(e) =>
                    updateLocalStream((s) => ({ ...s, ai_host: { ...s.ai_host, voice_speed_pct: Number(e.target.value) } }))
                  }
                  className="mt-2 w-full accent-[#E0141B]"
                />
              </label>

              <label className="flex cursor-pointer items-center gap-2 pb-1.5 text-[12px] font-semibold text-[#44403C]">
                <input
                  type="checkbox"
                  checked={active.ai_host.show_ai_badge}
                  onChange={(e) =>
                    updateLocalStream((s) => ({ ...s, ai_host: { ...s.ai_host, show_ai_badge: e.target.checked } }))
                  }
                  className="h-4 w-4 accent-[#E0141B]"
                />
                Hiện nhãn AI STUDIO góc phải
              </label>
            </div>
          </section>

          {/* 2c. Tạo Video MC người thật bằng fal.ai (Kling AI Avatar / OmniHuman) */}
          <FalAvatarPanel
            stream={active}
            imageAssets={imageAssets}
            onVideoReady={() => {
              loadData().catch(() => {});
            }}
            onAddScene={(videoPath, title) => {
              const next: LiveStreamChannel = {
                ...active,
                scenes: [
                  ...active.scenes,
                  {
                    id: `sc_${Date.now()}`,
                    name: `CẢNH ${active.scenes.length + 1}`,
                    title,
                    kind: "host_loop",
                    media_path: videoPath,
                    duration_sec: 30,
                    background_mode: "original",
                    chroma_bg_path: "",
                    order_index: active.scenes.length,
                  },
                ],
              };
              updateLocalStream(() => next);
              persistStudio(next, `Đã gắn '${title}' làm Cảnh ${next.scenes.length}`).catch(() => {});
            }}
          />

          {/* 3. Bình luận AI & Video Reply Rules (0ms Instant Clip Cut + TTS Hybrid) */}
          <section className="rounded-2xl border border-[#E5E5E0] bg-white p-5">
            <div className="flex items-center justify-between border-b border-[#F0EFEA] pb-3">
              <div className="flex items-center gap-2">
                <MessageSquareCode className="h-4 w-4 text-[#E0141B]" />
                <div>
                  <h2 className="text-[15px] font-bold text-[#141413]">Kịch bản Bình luận AI & Video Reply tự động</h2>
                  <p className="text-[11.5px] text-[#78716C]">
                    Khi khách comment khớp từ khoá: cắt tức thì sang Video quay sẵn (0ms) hoặc AI Voice đọc + Ghim sản phẩm.
                  </p>
                </div>
              </div>
              <Sparkles className="h-4 w-4 text-amber-500" />
            </div>

            <div className="mt-3 space-y-2.5">
              {rules.map((r) => (
                <div key={r.id} className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded bg-[#FEF2F2] px-2 py-0.5 text-[10.5px] font-bold text-[#E0141B] ring-1 ring-[#FECACA]">
                        {r.reply_mode === "video_reply" ? "VIDEO REPLY 0ms" : r.reply_mode === "ai_voice" ? "AI VOICE" : "TEXT CHAT"}
                      </span>
                      <span className="text-[13px] font-bold text-[#141413]">{r.name}</span>
                    </div>
                    <div className="mt-1 text-[11.5px] text-[#57534E]">
                      Từ khoá: <span className="font-mono-num text-[#141413]">{r.keywords.join(", ")}</span>
                    </div>
                    {r.chat_template && <div className="mt-0.5 text-[11.5px] text-emerald-700">Chat: {r.chat_template}</div>}
                  </div>
                  <button
                    type="button"
                    aria-label={`Xoá rule ${r.name}`}
                    onClick={async () => {
                      await api.deleteReplyRule(r.id);
                      setRules((prev) => prev.filter((x) => x.id !== r.id));
                    }}
                    className="cursor-pointer rounded-lg p-1.5 text-[#78716C] hover:bg-red-50 hover:text-red-600"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              ))}

              {/* Add rule row */}
              <div className="rounded-xl border border-dashed border-[#D6D3CD] bg-white p-3.5">
                <div className="mb-2 text-[12px] font-bold text-[#141413]">+ Thêm quy tắc Video Reply / AI Voice mới</div>
                <div className="grid gap-2 sm:grid-cols-3">
                  <input
                    id="rule-name"
                    name="rule_name"
                    value={newRuleName}
                    onChange={(e) => setNewRuleName(e.target.value)}
                    placeholder="Tên quy tắc..."
                    className="rounded-lg border border-[#D6D3CD] px-2.5 py-1.5 text-[12px]"
                  />
                  <input
                    id="rule-keywords"
                    name="rule_keywords"
                    value={newRuleKw}
                    onChange={(e) => setNewRuleKw(e.target.value)}
                    placeholder="Từ khoá (dấu phẩy)"
                    className="rounded-lg border border-[#D6D3CD] px-2.5 py-1.5 text-[12px]"
                  />
                  <select
                    id="rule-mode"
                    name="rule_mode"
                    value={newRuleMode}
                    onChange={(e) => setNewRuleMode(e.target.value as ReplyMode)}
                    className="rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px]"
                  >
                    <option value="video_reply">Cắt sang Video Reply (.mp4)</option>
                    <option value="ai_voice">Đọc giọng AI (VieNeu/EdgeTTS)</option>
                    <option value="text_only">Chỉ trả lời Text Chat</option>
                  </select>
                </div>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  <select
                    value={newRuleClip}
                    onChange={(e) => setNewRuleClip(e.target.value)}
                    className="rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px]"
                  >
                    {videoAssets.map((v) => (
                      <option key={v.path} value={v.path}>
                        Clip: {v.name}
                      </option>
                    ))}
                  </select>
                  <input
                    value={newRuleChat}
                    onChange={(e) => setNewRuleChat(e.target.value)}
                    placeholder="Câu nhắn trả lời chat cho khách..."
                    className="rounded-lg border border-[#D6D3CD] px-2.5 py-1.5 text-[12px]"
                  />
                </div>
                <div className="mt-2 flex gap-2">
                  <input
                    value={newRuleSpoken}
                    onChange={(e) => setNewRuleSpoken(e.target.value)}
                    placeholder="Lời thoại AI (nếu dùng AI Voice)..."
                    className="min-w-0 flex-1 rounded-lg border border-[#D6D3CD] px-2.5 py-1.5 text-[12px]"
                  />
                  <button
                    type="button"
                    onClick={async () => {
                      if (!newRuleName.trim() || !newRuleKw.trim()) return;
                      const saved = await api.upsertReplyRule({
                        id: "",
                        shop_id: active.shop_id,
                        name: newRuleName.trim(),
                        keywords: newRuleKw.split(",").map((x) => x.trim()).filter(Boolean),
                        priority: "P1",
                        reply_mode: newRuleMode,
                        video_clip_path: newRuleClip,
                        spoken_template: newRuleSpoken.trim(),
                        chat_template: newRuleChat.trim() || "Dạ shop đã phản hồi trên màn hình live ạ!",
                        enabled: true,
                      });
                      setRules((prev) => [...prev, saved]);
                      setNewRuleName("");
                      setNewRuleKw("");
                      setNewRuleSpoken("");
                      setNewRuleChat("");
                      showToast("Đã lưu quy tắc Video Reply mới!");
                    }}
                    className="cursor-pointer rounded-lg bg-[#E0141B] px-3.5 py-1.5 text-[12px] font-bold text-white hover:bg-[#C21117]"
                  >
                    Lưu Quy tắc
                  </button>
                </div>
              </div>
            </div>
          </section>
        </div>

        {/* Right Sticky 9:16 Live Preview Monitor */}
        <div className="lg:col-span-5">
          <div className="lg:sticky lg:top-6">
            <LiveMonitorPlayer
              stream={active}
              refreshNonce={snapNonce}
              onQuickDryRun={async () => {
                const updated = await api.startStream(active.id, true);
                setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
                showToast("Đã bật Chạy thử (Dry-Run) 25 FPS!");
              }}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
