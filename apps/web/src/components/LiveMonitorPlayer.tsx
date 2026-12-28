"use client";

import React, { useEffect, useRef, useState } from "react";
import { Play, Radio, Tv, Volume2, VolumeX } from "lucide-react";
import { getDirectServerHttpUrl, getWebSocketUrl } from "@/lib/api";
import type { LiveStreamChannel } from "@/lib/types";

function fmtDuration(sec: number): string {
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function LiveMonitorPlayer({
  stream,
  refreshNonce = 0,
  onQuickDryRun,
}: {
  stream: LiveStreamChannel | null;
  refreshNonce?: number;
  onQuickDryRun?: () => void;
}) {
  const [mjpegFailed, setMjpegFailed] = useState(false);
  const [mjpegRetryKey, setMjpegRetryKey] = useState(0);
  const [snapBust, setSnapBust] = useState(0);
  const [soundOn, setSoundOn] = useState(true);
  const [needAudioClick, setNeedAudioClick] = useState(false);
  const [caption, setCaption] = useState("");
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const soundOnRef = useRef(soundOn);
  soundOnRef.current = soundOn;
  const streamId = stream?.id ?? "";
  const isLive = stream?.status === "live";

  useEffect(() => {
    setMjpegFailed(false);
    setMjpegRetryKey((k) => k + 1);
    if (!isLive) setCaption("");
  }, [stream?.id, isLive]);

  useEffect(() => {
    if (!isLive || !mjpegFailed) return;
    const retry = setTimeout(() => {
      setMjpegFailed(false);
      setMjpegRetryKey((k) => k + 1);
    }, 2500);
    return () => clearTimeout(retry);
  }, [isLive, mjpegFailed]);

  useEffect(() => {
    if (!streamId) return;
    setSnapBust(Date.now());
    if (!isLive || !mjpegFailed) return;
    const t = setInterval(() => setSnapBust(Date.now()), 600);
    return () => clearInterval(t);
  }, [streamId, isLive, mjpegFailed, refreshNonce]);

  // Lắng nghe audio_play từ StreamWorker qua WebSocket (chỉ kết nối lại khi đổi luồng hoặc đổi trạng thái Live)
  useEffect(() => {
    if (!streamId || !isLive) return;
    let ws: WebSocket | null = null;
    let closed = false;
    const connect = () => {
      try {
        ws = new WebSocket(getWebSocketUrl());
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data);
            if (msg.type === "audio_play" && msg.stream_id === streamId) {
              if (msg.caption) setCaption(msg.caption);
              if (soundOnRef.current && msg.audio_url && audioRef.current) {
                audioRef.current.src = msg.audio_url;
                audioRef.current.play().catch(() => {
                  setNeedAudioClick(true);
                });
              }
            }
          } catch {
            // ignore
          }
        };
        ws.onclose = () => {
          if (!closed) setTimeout(connect, 2500);
        };
      } catch {
        // ignore
      }
    };
    connect();
    return () => {
      closed = true;
      ws?.close();
    };
  }, [streamId, isLive]);

  if (!stream) {
    return (
      <div className="flex aspect-[9/16] w-full flex-col items-center justify-center rounded-2xl border border-[#E5E5E0] bg-[#141413] p-6 text-center text-white/70">
        <Tv className="mb-2 h-8 w-8 text-white/40" />
        <p className="text-sm font-medium">Chưa chọn luồng live</p>
      </div>
    );
  }

  const directBase = getDirectServerHttpUrl();
  const src =
    isLive && !mjpegFailed
      ? `${directBase}/api/streams/${stream.id}/preview.mjpeg?v=${stream.id}_${mjpegRetryKey}`
      : `/api/streams/${stream.id}/snapshot.jpg?r=${refreshNonce}&t=${snapBust}`;

  const toggleSound = () => {
    const next = !soundOn;
    setSoundOn(next);
    setNeedAudioClick(false);
    if (!next && audioRef.current) {
      audioRef.current.pause();
    } else if (next && audioRef.current && audioRef.current.src) {
      audioRef.current.play().catch(() => {});
    }
  };

  return (
    <div className="overflow-hidden rounded-2xl border border-[#E5E5E0] bg-white shadow-sm">
      <audio ref={audioRef} className="hidden" />
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5E5E0] px-3.5 py-2.5">
        <div className="flex items-center gap-1.5">
          <span
            className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
              isLive
                ? "bg-[#FEF2F2] text-[#E0141B] ring-1 ring-[#FECACA]"
                : "bg-[#F5F5F4] text-[#57534E] ring-1 ring-[#E7E5E4]"
            }`}
          >
            <Radio className="h-3 w-3 shrink-0" />
            {isLive ? (stream.dry_run ? "CHẠY THỬ" : "LIVE 24/7") : "OFFLINE"}
          </span>
          {stream.metrics.active_scene_name && (
            <span className="shrink-0 whitespace-nowrap rounded-md bg-[#F5F5F4] px-2 py-0.5 text-[11px] font-semibold text-[#44403C]">
              {stream.metrics.active_scene_name}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={toggleSound}
            className={`inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1 text-[11px] font-semibold transition ${
              soundOn
                ? "bg-[#FEF2F2] text-[#E0141B] ring-1 ring-[#FECACA]"
                : "bg-[#F5F5F4] text-[#57534E]"
            }`}
            title={soundOn ? "Tắt tiếng MC" : "Bật tiếng MC"}
          >
            {soundOn ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
            {needAudioClick ? "Bấm nghe" : soundOn ? "Tiếng: BẬT" : "Tắt tiếng"}
          </button>
          <span className="font-mono-num shrink-0 whitespace-nowrap text-[11px] font-semibold text-[#57534E]">
            {isLive ? `${stream.metrics.current_fps.toFixed(1)} FPS • ${fmtDuration(stream.metrics.uptime_sec)}` : stream.resolution}
          </span>
        </div>
      </div>

      <div className="relative bg-[#111827] p-3">
        <div className="mx-auto aspect-[9/16] w-full max-w-[300px] overflow-hidden rounded-xl bg-black shadow-lg ring-1 ring-white/10">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={src}
            alt={`Xem trước ${stream.name}`}
            onError={() => setMjpegFailed(true)}
            className="h-full w-full object-cover"
          />
        </div>

        {!isLive && onQuickDryRun && (
          <div className="mt-2.5 flex justify-center">
            <button
              type="button"
              onClick={onQuickDryRun}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[#E0141B] px-3.5 py-1.5 text-[12px] font-bold text-white shadow hover:bg-[#C21117]"
            >
              <Play className="h-3.5 w-3.5" />
              Bấm Chạy thử để xem MC cử động &amp; nói 25 FPS
            </button>
          </div>
        )}

        {isLive && caption && (
          <div className="mt-2 rounded-lg bg-black/60 px-2.5 py-1.5 text-[11.5px] leading-snug text-white/95">
            <span className="font-bold text-[#FCA5A5]">MC đang nói: </span>
            {caption}
          </div>
        )}
      </div>

      <div className="grid grid-cols-3 divide-x divide-[#E5E5E0] border-t border-[#E5E5E0] bg-[#FAF9F7] text-center">
        <div className="px-2 py-2">
          <div className="text-[10.5px] font-medium text-[#78716C]">Tốc độ khung</div>
          <div className="font-mono-num text-[12.5px] font-bold text-[#141413]">
            {isLive ? `${stream.metrics.current_fps.toFixed(1)} FPS` : "Chờ phát"}
          </div>
        </div>
        <div className="px-2 py-2">
          <div className="text-[10.5px] font-medium text-[#78716C]">Bitrate</div>
          <div className="font-mono-num text-[12.5px] font-bold text-[#141413]">
            {stream.metrics.bitrate_kbps > 0 ? `${stream.metrics.bitrate_kbps} kbps` : "Dry-Run"}
          </div>
        </div>
        <div className="px-2 py-2">
          <div className="text-[10.5px] font-medium text-[#78716C]">Frame rớt</div>
          <div className="font-mono-num text-[12.5px] font-bold text-emerald-700">{stream.metrics.dropped_frames}</div>
        </div>
      </div>
    </div>
  );
}
