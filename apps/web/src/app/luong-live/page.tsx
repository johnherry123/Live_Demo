"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Calendar,
  Clapperboard,
  Clock,
  Eye,
  Film,
  KeyRound,
  MessageSquare,
  Play,
  Plus,
  Send,
  ShoppingBag,
  Square,
  Trash2,
  TrendingUp,
} from "lucide-react";
import { api, formatVnd, getWebSocketUrl } from "@/lib/api";
import { getRegionPreset, SHOPEE_REGIONS } from "@/lib/regions";
import type { LiveStreamChannel, PlatformType, ShopConnection, UnifiedComment } from "@/lib/types";
import { LiveMonitorPlayer } from "@/components/LiveMonitorPlayer";
import { PlatformBadge } from "@/components/PlatformBadge";
import { StreamWizardModal } from "@/components/StreamWizardModal";

export default function LuongLivePage() {
  const [streams, setStreams] = useState<LiveStreamChannel[]>([]);
  const [shops, setShops] = useState<ShopConnection[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [comments, setComments] = useState<UnifiedComment[]>([]);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [whisperText, setWhisperText] = useState("");
  const [editingTargetsId, setEditingTargetsId] = useState<string | null>(null);
  const [draftRegion, setDraftRegion] = useState<string>("VN");
  const [draftKeys, setDraftKeys] = useState<Record<string, { url: string; key: string; enabled: boolean }>>({});
  const [rtmpCheckMsg, setRtmpCheckMsg] = useState<Record<string, { ok: boolean; text: string }>>({});
  const [bannerMsg, setBannerMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    const [st, sh] = await Promise.all([api.listStreams(), api.listShops()]);
    setStreams(st);
    setShops(sh);
    if (st.length > 0 && (!selectedId || !st.some((x) => x.id === selectedId))) {
      setSelectedId(st[0].id);
    }
  }, [selectedId]);

  useEffect(() => {
    loadAll().catch(() => {});
  }, [loadAll]);

  const activeStream = useMemo(
    () => streams.find((s) => s.id === selectedId) ?? streams[0] ?? null,
    [streams, selectedId],
  );

  useEffect(() => {
    if (!activeStream) return;
    api.listComments(activeStream.id, 15).then(setComments).catch(() => {});
  }, [activeStream]);

  // WebSocket đồng bộ realtime metrics, trạng thái, scene, comment từ Server 24/7
  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    const connect = () => {
      try {
        ws = new WebSocket(getWebSocketUrl());
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data);
            if (msg.type === "metrics" && msg.stream_id) {
              setStreams((prev) => prev.map((s) => (s.id === msg.stream_id ? { ...s, metrics: msg.metrics } : s)));
            } else if (msg.type === "status" && msg.stream_id) {
              setStreams((prev) => prev.map((s) => (s.id === msg.stream_id ? { ...s, status: msg.status } : s)));
            } else if (msg.type === "scene_changed" && msg.stream_id) {
              setStreams((prev) =>
                prev.map((s) =>
                  s.id === msg.stream_id
                    ? { ...s, active_scene_id: msg.scene_id, metrics: { ...s.metrics, active_scene_name: msg.scene_name } }
                    : s,
                ),
              );
            } else if (msg.type === "comment" && msg.comment) {
              setComments((prev) => [msg.comment as UnifiedComment, ...prev].slice(0, 20));
            }
          } catch {
            // ignore heartbeat parse error
          }
        };
        ws.onclose = () => {
          if (!closed) setTimeout(connect, 2500);
        };
      } catch {
        // retry on next tick
      }
    };
    connect();
    return () => {
      closed = true;
      ws?.close();
    };
  }, []);

  const flash = (kind: "ok" | "err", text: string) => {
    setBannerMsg({ kind, text });
    setTimeout(() => setBannerMsg(null), 5000);
  };

  const handleStart = async (s: LiveStreamChannel, dryRun: boolean) => {
    try {
      const updated = await api.startStream(s.id, dryRun);
      setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
      setSelectedId(updated.id);
      flash("ok", dryRun ? `Đã bật Chạy thử (Dry-Run) cho '${updated.name}' trên Server 24/7.` : `Đã phát LIVE RTMP thật cho '${updated.name}'!`);
    } catch (ex) {
      flash("err", ex instanceof Error ? ex.message : "Không thể khởi động luồng");
    }
  };

  const handleStop = async (s: LiveStreamChannel) => {
    const updated = await api.stopStream(s.id);
    setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
    flash("ok", `Đã dừng luồng '${updated.name}'.`);
  };

  const handleToggleSchedule = async (s: LiveStreamChannel) => {
    const updated = await api.patchStream(s.id, { auto_schedule_enabled: !s.auto_schedule_enabled });
    setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
  };

  const openTargetEditor = (s: LiveStreamChannel) => {
    if (editingTargetsId === s.id) {
      setEditingTargetsId(null);
      return;
    }
    const init: Record<string, { url: string; key: string; enabled: boolean }> = {};
    for (const t of s.targets) {
      init[t.id] = { url: t.rtmp_url, key: "", enabled: t.enabled };
    }
    setDraftKeys(init);
    setDraftRegion(s.region || "VN");
    setRtmpCheckMsg({});
    setEditingTargetsId(s.id);
  };

  const saveTargetKeys = async (s: LiveStreamChannel) => {
    const preset = getRegionPreset(draftRegion);
    const payloadTargets = s.targets.map((t) => {
      const d = draftKeys[t.id];
      return {
        id: t.id,
        platform: t.platform,
        label: t.platform === "shopee" ? `Shopee Live ${preset.code}` : t.label,
        rtmp_url: d?.url ?? t.rtmp_url,
        stream_key: d?.key ? d.key : null,
        enabled: d?.enabled ?? t.enabled,
      };
    });
    const updated = await api.patchStream(s.id, { region: draftRegion, targets: payloadTargets });
    setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
    setEditingTargetsId(null);
    flash("ok", "Đã lưu cấu hình Thị trường & RTMP URL / Stream Key an toàn lên Server.");
  };

  const sendWhisper = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeStream || !whisperText.trim()) return;
    await api.whisper(activeStream.id, whisperText.trim());
    flash("ok", `Đã gửi nhắc bài giọng AI: "${whisperText.trim()}"`);
    setWhisperText("");
  };

  const totalLive = streams.filter((s) => s.status === "live").length;
  const totalViewers = streams.reduce((acc, s) => acc + s.metrics.viewers, 0);
  const totalComments = streams.reduce((acc, s) => acc + s.metrics.comments, 0);
  const totalRevenue = streams.reduce((acc, s) => acc + s.metrics.revenue_vnd, 0);

  return (
    <div className="space-y-6">
      {/* Header + Primary CTA */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-bold tracking-tight text-[#141413]">Điều phối Luồng Live 24/7</h1>
          <p className="mt-0.5 text-[13px] text-[#57534E]">
            Chạy nền FFmpeg trực tiếp trên Server/VPS — đóng trình duyệt hoặc tắt máy tính, phiên live vẫn chạy liên tục.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setWizardOpen(true)}
          className="inline-flex cursor-pointer items-center gap-2 rounded-xl bg-[#E0141B] px-4 py-2.5 text-[13.5px] font-bold text-white shadow-sm transition hover:bg-[#C21117] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#E0141B] focus-visible:ring-offset-2"
        >
          <Plus className="h-4 w-4" />
          Tạo Luồng Live mới
        </button>
      </div>

      {bannerMsg && (
        <div
          className={`rounded-xl border px-4 py-2.5 text-[13px] font-medium ${
            bannerMsg.kind === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
              : "border-red-200 bg-red-50 text-red-800"
          }`}
        >
          {bannerMsg.text}
        </div>
      )}

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="min-w-0 rounded-2xl border border-[#E5E5E0] bg-white p-3.5 sm:p-4">
          <div className="flex items-center justify-between gap-1 text-[11.5px] font-medium text-[#78716C] sm:text-[12px]">
            <span className="truncate">Luồng đang chạy 24/7</span>
            <TrendingUp className="h-4 w-4 shrink-0 text-[#E0141B]" />
          </div>
          <div className="font-mono-num mt-1.5 truncate text-[18px] font-bold text-[#141413] sm:text-[22px] xl:text-[24px]">
            {totalLive} <span className="text-[12px] font-normal text-[#78716C]">/ {streams.length} luồng</span>
          </div>
        </div>
        <div className="min-w-0 rounded-2xl border border-[#E5E5E0] bg-white p-3.5 sm:p-4">
          <div className="flex items-center justify-between gap-1 text-[11.5px] font-medium text-[#78716C] sm:text-[12px]">
            <span className="truncate">Tổng lượt xem</span>
            <Eye className="h-4 w-4 shrink-0 text-blue-600" />
          </div>
          <div className="font-mono-num mt-1.5 truncate text-[18px] font-bold text-[#141413] sm:text-[22px] xl:text-[24px]">{totalViewers.toLocaleString("vi-VN")}</div>
        </div>
        <div className="min-w-0 rounded-2xl border border-[#E5E5E0] bg-white p-3.5 sm:p-4">
          <div className="flex items-center justify-between gap-1 text-[11.5px] font-medium text-[#78716C] sm:text-[12px]">
            <span className="truncate">Bình luận AI đã xử lý</span>
            <MessageSquare className="h-4 w-4 shrink-0 text-emerald-600" />
          </div>
          <div className="font-mono-num mt-1.5 truncate text-[18px] font-bold text-[#141413] sm:text-[22px] xl:text-[24px]">{totalComments.toLocaleString("vi-VN")}</div>
        </div>
        <div className="min-w-0 rounded-2xl border border-[#E5E5E0] bg-white p-3.5 sm:p-4">
          <div className="flex items-center justify-between gap-1 text-[11.5px] font-medium text-[#78716C] sm:text-[12px]">
            <span className="truncate">Doanh thu phiên</span>
            <ShoppingBag className="h-4 w-4 shrink-0 text-amber-600" />
          </div>
          <div className="font-mono-num mt-1.5 truncate text-[18px] font-bold text-[#E0141B] sm:text-[22px] xl:text-[24px]">
            {formatVnd(totalRevenue, activeStream?.region)}
          </div>
        </div>
      </div>

      {/* Main 2-Column Operations Area */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Stream Channels List */}
        <div className="space-y-4 lg:col-span-7">
          {streams.map((s) => {
            const shop = shops.find((x) => x.id === s.shop_id);
            const isSelected = activeStream?.id === s.id;
            const isLive = s.status === "live";
            const enabledTargets = s.targets.filter((t) => t.enabled);

            return (
              <div
                key={s.id}
                onClick={() => setSelectedId(s.id)}
                className={`cursor-pointer rounded-2xl border bg-white p-5 transition ${
                  isSelected ? "border-[#E0141B] ring-1 ring-[#E0141B]/25" : "border-[#E5E5E0] hover:border-[#D6D3CD]"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                          isLive
                            ? "bg-[#FEF2F2] text-[#E0141B] ring-1 ring-[#FECACA]"
                            : s.status === "scheduled"
                              ? "bg-amber-50 text-amber-700 ring-1 ring-amber-200"
                              : "bg-[#F5F5F4] text-[#57534E]"
                        }`}
                      >
                        <span className={`h-1.5 w-1.5 rounded-full ${isLive ? "bg-[#E0141B]" : "bg-current"}`} />
                        {isLive ? (s.dry_run ? "ĐANG CHẠY THỬ" : "LIVE 24/7") : s.status === "scheduled" ? "CHỜ LỊCH" : "ĐANG DỪNG"}
                      </span>
                      <h2 className="text-[16px] font-bold text-[#141413]">{s.name}</h2>
                    </div>

                    <div className="mt-2 flex flex-wrap items-center gap-2 text-[12px] text-[#57534E]">
                      {shop && <span className="font-semibold text-[#141413]">{shop.shop_name}</span>}
                      <span>•</span>
                      <span className="rounded bg-[#FAF9F7] px-2 py-0.5 text-[11px] font-bold text-[#141413] ring-1 ring-[#E5E5E0]">
                        {getRegionPreset(s.region).shortLabel}
                      </span>
                      <span className="rounded bg-[#FAF9F7] px-2 py-0.5 text-[11px] font-semibold text-[#57534E] ring-1 ring-[#E5E5E0]">
                        {s.ai_host.mode === "video_only" ? "Video gốc 100%" : s.ai_host.mode === "ai_voice" ? "AI Voice" : "AI Hybrid"}
                      </span>
                      {enabledTargets.map((t) => (
                        <PlatformBadge key={t.id} platform={t.platform as PlatformType} />
                      ))}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2" onClick={(e) => e.stopPropagation()}>
                    {!isLive ? (
                      <>
                        <button
                          type="button"
                          onClick={() => handleStart(s, true)}
                          className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[#D6D3CD] bg-[#FAF9F7] px-3 py-2 text-[12.5px] font-semibold text-[#141413] hover:bg-[#F0EFEA]"
                        >
                          <Play className="h-3.5 w-3.5 text-amber-600" />
                          Chạy thử (Dry-Run)
                        </button>
                        <button
                          type="button"
                          onClick={() => handleStart(s, false)}
                          className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[#E0141B] px-3.5 py-2 text-[12.5px] font-bold text-white hover:bg-[#C21117]"
                        >
                          <Play className="h-3.5 w-3.5" />
                          Phát RTMP 24/7
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        onClick={() => handleStop(s)}
                        className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[#141413] px-4 py-2 text-[12.5px] font-bold text-white hover:bg-black"
                      >
                        <Square className="h-3.5 w-3.5 fill-current" />
                        Dừng phát sóng
                      </button>
                    )}
                  </div>
                </div>

                {s.last_error && (
                  <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-[12px] font-medium text-amber-800">
                    Cảnh báo đường truyền: {s.last_error}
                  </div>
                )}

                {/* Schedule + Quick Action Footer */}
                <div
                  className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-[#F0EFEA] pt-3.5 text-[12.5px]"
                  onClick={(e) => e.stopPropagation()}
                >
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="inline-flex cursor-pointer items-center gap-1.5 font-medium text-[#44403C]">
                      <input
                        type="checkbox"
                        checked={s.auto_schedule_enabled}
                        onChange={() => handleToggleSchedule(s)}
                        className="h-4 w-4 accent-[#E0141B]"
                      />
                      <Calendar className="h-3.5 w-3.5 text-[#78716C]" />
                      Lịch tự động ({getRegionPreset(s.region).tzLabel}):
                      <span className="font-mono-num font-semibold text-[#141413]">
                        {s.schedule_start_hm} – {s.schedule_end_hm}
                      </span>
                    </label>
                    <span className="hidden text-[#D6D3CD] sm:inline">|</span>
                    <span className="inline-flex items-center gap-1 text-[#57534E]">
                      <Clock className="h-3.5 w-3.5" />
                      Xoay cảnh: <strong className="font-mono-num text-[#141413]">{s.auto_rotate_sec}s</strong>
                    </span>
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => openTargetEditor(s)}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#E5E5E0] bg-white px-2.5 py-1.5 text-[12px] font-semibold text-[#44403C] hover:bg-[#F5F5F4]"
                    >
                      <KeyRound className="h-3.5 w-3.5" />
                      RTMP & Stream Key
                    </button>
                    <Link
                      href={`/studio?stream=${s.id}`}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-2.5 py-1.5 text-[12px] font-semibold text-[#E0141B] hover:bg-[#FEE2E2]"
                    >
                      <Clapperboard className="h-3.5 w-3.5" />
                      Máy cắt cảnh
                    </Link>
                    {streams.length > 1 && (
                      <button
                        type="button"
                        aria-label={`Xoá ${s.name}`}
                        onClick={async () => {
                          await api.deleteStream(s.id);
                          await loadAll();
                        }}
                        className="cursor-pointer rounded-lg p-1.5 text-[#78716C] hover:bg-red-50 hover:text-red-600"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                </div>

                {/* Inline RTMP Key Editor */}
                {editingTargetsId === s.id && (
                  <div
                    className="mt-3 space-y-2.5 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3.5"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="text-[12px] font-bold text-[#141413]">
                        Cấu hình RTMP đa quốc gia (Shopee VN/SG/MY/TH/ID/PH/TW/BR, TikTok...)
                      </div>
                      <select
                        value={draftRegion}
                        onChange={(e) => setDraftRegion(e.target.value)}
                        className="rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1 text-[11.5px] font-semibold"
                      >
                        {SHOPEE_REGIONS.map((r) => (
                          <option key={r.code} value={r.code}>
                            Thị trường: {r.label} ({r.tzLabel})
                          </option>
                        ))}
                      </select>
                    </div>
                    {getRegionPreset(draftRegion).shopeePortalUrl && (
                      <div className="text-[11px] text-[#57534E]">
                        Shopee cấp Server RTMP động theo từng phiên live — hãy lấy cặp <strong>URL máy chủ + Khóa luồng</strong> tại{" "}
                        <span className="font-mono-num font-semibold text-[#141413]">
                          {getRegionPreset(draftRegion).shopeePortalUrl}
                        </span>{" "}
                        rồi dán vào ô dưới đây (xong bấm <em>Kiểm tra RTMP</em>).
                      </div>
                    )}
                    {s.targets.map((t) => {
                      const d = draftKeys[t.id] ?? { url: t.rtmp_url, key: "", enabled: t.enabled };
                      const chk = rtmpCheckMsg[t.id];
                      return (
                        <div key={t.id} className="space-y-1">
                          <div className="grid items-center gap-2 sm:grid-cols-12">
                            <label className="flex cursor-pointer items-center gap-2 text-[12px] font-semibold sm:col-span-3">
                              <input
                                type="checkbox"
                                checked={d.enabled}
                                onChange={(e) =>
                                  setDraftKeys((p) => ({ ...p, [t.id]: { ...d, enabled: e.target.checked } }))
                                }
                                className="h-4 w-4 accent-[#E0141B]"
                              />
                              <PlatformBadge platform={t.platform as PlatformType} />
                            </label>
                            <input
                              value={d.url}
                              onChange={(e) => setDraftKeys((p) => ({ ...p, [t.id]: { ...d, url: e.target.value } }))}
                              placeholder="RTMP Server URL hoặc Push URL đầy đủ"
                              className="font-mono-num rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px] sm:col-span-4"
                            />
                            <input
                              type="password"
                              value={d.key}
                              onChange={(e) => setDraftKeys((p) => ({ ...p, [t.id]: { ...d, key: e.target.value } }))}
                              placeholder={t.has_key ? `Đang giữ (${t.masked_key})` : "Stream Key (trống nếu URL kèm sẵn)"}
                              className="font-mono-num rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px] sm:col-span-3"
                            />
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  const res = await api.testRtmp(d.url, d.key);
                                  setRtmpCheckMsg((p) => ({ ...p, [t.id]: { ok: res.ok, text: res.summary } }));
                                } catch (ex) {
                                  setRtmpCheckMsg((p) => ({
                                    ...p,
                                    [t.id]: { ok: false, text: ex instanceof Error ? ex.message : "Lỗi kiểm tra" },
                                  }));
                                }
                              }}
                              className="cursor-pointer rounded-lg border border-[#D6D3CD] bg-white px-2 py-1.5 text-[11.5px] font-semibold hover:bg-[#F5F5F4] sm:col-span-2"
                            >
                              Kiểm tra RTMP
                            </button>
                          </div>
                          {chk && (
                            <div className={`text-[11px] font-medium ${chk.ok ? "text-emerald-700" : "text-red-600"}`}>
                              {chk.text}
                            </div>
                          )}
                        </div>
                      );
                    })}
                    <div className="flex justify-end gap-2 pt-1">
                      <button
                        type="button"
                        onClick={() => setEditingTargetsId(null)}
                        className="cursor-pointer rounded-lg border border-[#D6D3CD] bg-white px-3 py-1.5 text-[12px] font-semibold"
                      >
                        Đóng
                      </button>
                      <button
                        type="button"
                        onClick={() => saveTargetKeys(s)}
                        className="cursor-pointer rounded-lg bg-[#E0141B] px-3.5 py-1.5 text-[12px] font-bold text-white"
                      >
                        Lưu cấu hình RTMP
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Right: Sticky Server Monitor + Quick Scene & Director Controls */}
        <div className="space-y-4 lg:col-span-5">
          <LiveMonitorPlayer
            stream={activeStream}
            onQuickDryRun={activeStream ? () => handleStart(activeStream, true) : undefined}
          />

          {activeStream && (
            <div className="space-y-3 rounded-2xl border border-[#E5E5E0] bg-white p-4">
              <div className="flex items-center justify-between">
                <span className="text-[12.5px] font-bold text-[#141413]">Cắt cảnh nhanh & Phát TVC</span>
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      await api.triggerTvc(activeStream.id);
                      flash("ok", `Đang phát xen kẽ ${activeStream.tvc.title} trên Server!`);
                    } catch (ex) {
                      flash("err", ex instanceof Error ? ex.message : "Chưa bật luồng live");
                    }
                  }}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-2.5 py-1 text-[11.5px] font-bold text-[#E0141B] hover:bg-[#FEE2E2]"
                >
                  <Film className="h-3.5 w-3.5" />
                  Phát TVC ngay
                </button>
              </div>

              <div className="grid grid-cols-3 gap-2">
                {activeStream.scenes.map((sc) => {
                  const act = sc.id === activeStream.active_scene_id;
                  return (
                    <button
                      key={sc.id}
                      type="button"
                      onClick={async () => {
                        const updated = await api.switchScene(activeStream.id, sc.id);
                        setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
                      }}
                      className={`cursor-pointer rounded-xl border px-2.5 py-2 text-left transition ${
                        act
                          ? "border-[#E0141B] bg-[#FEF2F2] text-[#E0141B]"
                          : "border-[#E5E5E0] bg-[#FAF9F7] text-[#44403C] hover:bg-[#F0EFEA]"
                      }`}
                    >
                      <div className="text-[11.5px] font-bold">{sc.name}</div>
                      <div className="truncate text-[10.5px] opacity-80">{sc.title}</div>
                    </button>
                  );
                })}
              </div>

              <form onSubmit={sendWhisper} className="flex gap-2 border-t border-[#F0EFEA] pt-3">
                <input
                  id="whisper-input"
                  name="whisper_message"
                  value={whisperText}
                  onChange={(e) => setWhisperText(e.target.value)}
                  placeholder="Nhắc bài AI Voice đọc chèn ngay..."
                  className="min-w-0 flex-1 rounded-xl border border-[#D6D3CD] px-3 py-1.5 text-[12.5px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#E0141B]"
                />
                <button
                  type="submit"
                  className="inline-flex cursor-pointer items-center gap-1 rounded-xl bg-[#141413] px-3 py-1.5 text-[12px] font-bold text-white hover:bg-black"
                >
                  <Send className="h-3.5 w-3.5" />
                  Đọc
                </button>
              </form>

              <div className="border-t border-[#F0EFEA] pt-3">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-[12px] font-bold text-[#141413]">Bình luận gần nhất</span>
                  <Link href="/ket-noi" className="text-[11.5px] font-semibold text-[#E0141B] hover:underline">
                    Mở Hộp thư Đa sàn →
                  </Link>
                </div>
                <div className="max-h-48 space-y-1.5 overflow-y-auto">
                  {comments.length === 0 ? (
                    <p className="py-3 text-center text-[12px] text-[#78716C]">Chưa có bình luận mới. Vào Shop & Đa sàn để test nhanh.</p>
                  ) : (
                    comments.slice(0, 6).map((c) => (
                      <div key={c.id} className="rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] px-3 py-2 text-[12px]">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-[#141413]">@{c.username}</span>
                          <span className="rounded bg-white px-1.5 py-0.5 text-[10px] font-bold text-[#E0141B] ring-1 ring-[#FECACA]">
                            {c.reply_mode === "video_reply" ? "VIDEO REPLY" : c.guardrails_verdict !== "PASS" ? "CHẶN" : c.priority}
                          </span>
                        </div>
                        <div className="mt-0.5 text-[#44403C]">{c.content}</div>
                        {c.chat_reply && <div className="mt-1 text-[11px] font-medium text-emerald-700">AI: {c.chat_reply}</div>}
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      <StreamWizardModal
        open={wizardOpen}
        shops={shops}
        onClose={() => setWizardOpen(false)}
        onCreate={async (payload) => {
          const created = await api.createStream(payload);
          await loadAll();
          setSelectedId(created.id);
          flash("ok", `Đã tạo luồng '${created.name}' thành công.`);
        }}
      />
    </div>
  );
}
