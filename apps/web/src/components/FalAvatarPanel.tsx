"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Calculator, CheckCircle2, KeyRound, Loader2, Plus, Sparkles, TriangleAlert, Video } from "lucide-react";
import { api, mediaFileUrl } from "@/lib/api";
import type { FalConfig, FalEstimate, FalJob, LiveStreamChannel, MediaAssetItem } from "@/lib/types";

const VND_PER_USD = 25500; // quy đổi tham khảo, không phải tỷ giá ngân hàng

interface Props {
  stream: LiveStreamChannel;
  imageAssets: MediaAssetItem[];
  onVideoReady: () => void;
  onAddScene: (videoPath: string, title: string) => void;
}

const DEFAULT_SCRIPT =
  "Dạ em chào các anh chị đã ghé phiên live hôm nay ạ! Sản phẩm hôm nay đang có ưu đãi rất tốt, anh chị bấm vào giỏ hàng góc dưới để áp mã miễn phí vận chuyển giúp em nha.";

export function FalAvatarPanel({ stream, imageAssets, onVideoReady, onAddScene }: Props) {
  const [cfg, setCfg] = useState<FalConfig | null>(null);
  const [keyInput, setKeyInput] = useState("");
  const [model, setModel] = useState("kling_standard");
  const [imagePath, setImagePath] = useState("");
  const [script, setScript] = useState(DEFAULT_SCRIPT);
  const [label, setLabel] = useState("");
  const [maxCost, setMaxCost] = useState(3);
  const [estimate, setEstimate] = useState<FalEstimate | null>(null);
  const [estKey, setEstKey] = useState("");
  const [jobs, setJobs] = useState<FalJob[]>([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const notified = useRef<Set<string>>(new Set());
  const onReadyRef = useRef(onVideoReady);
  useEffect(() => {
    onReadyRef.current = onVideoReady;
  }, [onVideoReady]);

  const inputKey = useMemo(() => [model, script, stream.ai_host.voice_id, stream.ai_host.voice_speed_pct, stream.region].join("|"), [model, script, stream]);
  const estimateFresh = estimate !== null && estKey === inputKey;

  const loadJobs = useCallback(async () => {
    const list = await api.falListJobs();
    setJobs(list);
    for (const j of list) {
      if (j.status === "done" && !notified.current.has(j.id)) {
        notified.current.add(j.id);
        onReadyRef.current();
      }
    }
    return list;
  }, []);

  useEffect(() => {
    api.falConfig().then(setCfg).catch((e: Error) => setError(e.message));
    loadJobs()
      .then((l) => l.forEach((j) => j.status === "done" && notified.current.add(j.id)))
      .catch(() => {});
  }, [loadJobs]);

  useEffect(() => {
    if (!imagePath && imageAssets[0]) setImagePath(imageAssets[0].path);
  }, [imageAssets, imagePath]);

  const active = jobs.some((j) => j.status === "queued" || j.status === "generating");
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => loadJobs().catch(() => {}), 4000);
    return () => clearInterval(t);
  }, [active, loadJobs]);

  const saveKey = async () => {
    setError("");
    try {
      const r = await api.falSaveKey(keyInput.trim());
      setCfg((c) => (c ? { ...c, configured: r.configured, masked_key: r.masked_key } : c));
      setKeyInput("");
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const doEstimate = async () => {
    setError("");
    setBusy("estimate");
    try {
      const est = await api.falEstimate({
        model, script, voice_id: stream.ai_host.voice_id, speed_pct: stream.ai_host.voice_speed_pct, region: stream.region,
      });
      setEstimate(est);
      setEstKey(inputKey);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  };

  const doCreate = async () => {
    if (!estimate || !estimateFresh) return;
    const vnd = Math.round(estimate.cost_usd * VND_PER_USD).toLocaleString("vi-VN");
    if (!window.confirm(`Tạo video ${estimate.audio_sec}s bằng ${estimate.label}?\nChi phí ≈ $${estimate.cost_usd.toFixed(2)} (~${vnd}đ) sẽ trừ vào tài khoản fal.ai của bạn.`)) return;
    setError("");
    setBusy("create");
    try {
      await api.falCreateJob({
        model, script, voice_id: stream.ai_host.voice_id, speed_pct: stream.ai_host.voice_speed_pct, region: stream.region,
        image_path: imagePath, label, max_cost_usd: Math.max(maxCost, estimate.cost_usd),
      });
      await loadJobs();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  };

  const money = (usd: number) => `$${usd.toFixed(2)} (~${Math.round(usd * VND_PER_USD).toLocaleString("vi-VN")}đ)`;

  return (
    <section className="rounded-2xl border border-[#E5E5E0] bg-white p-5" aria-labelledby="fal-title">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#F0EFEA] pb-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[#E0141B]" aria-hidden />
          <div>
            <h2 id="fal-title" className="text-[15px] font-bold text-[#141413]">Tạo Video MC Người Thật (fal.ai)</h2>
            <p className="text-[11.5px] text-[#78716C]">
              Ảnh MC + giọng đọc → video MC nói thật (mở miệng, cử động tay). Trả tiền 1 lần khi tạo, sau đó VPS phát lặp 24/7 không tốn thêm.
            </p>
          </div>
        </div>
      </div>

      {error && (
        <div role="alert" className="mt-3 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12.5px] text-red-800">
          <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>{error}</span>
        </div>
      )}

      {/* API Key */}
      <div className="mt-4 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3">
        <div className="flex items-center gap-2 text-[12px] font-bold text-[#141413]">
          <KeyRound className="h-3.5 w-3.5" aria-hidden />
          fal.ai API Key
          {cfg?.configured && <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[11px] text-emerald-700">Đã lưu: {cfg.masked_key}</span>}
        </div>
        <div className="mt-2 flex flex-wrap gap-2">
          <input
            type="password"
            autoComplete="off"
            value={keyInput}
            onChange={(e) => setKeyInput(e.target.value)}
            aria-label="fal.ai API Key"
            placeholder={cfg?.configured ? "Nhập key mới để thay thế..." : "Dán API Key lấy tại fal.ai/dashboard/keys"}
            className="min-w-[240px] flex-1 rounded-lg border border-[#D6D3CD] bg-white px-3 py-1.5 text-[12.5px]"
          />
          <button
            type="button"
            onClick={saveKey}
            disabled={!keyInput.trim()}
            className="cursor-pointer rounded-lg bg-[#141413] px-3 py-1.5 text-[12px] font-bold text-white hover:bg-black disabled:cursor-not-allowed disabled:opacity-40"
          >
            Lưu Key
          </button>
        </div>
      </div>

      {/* Model */}
      <fieldset className="mt-4">
        <legend className="mb-1.5 text-[12px] font-bold text-[#141413]">Model</legend>
        <div className="grid gap-2 sm:grid-cols-3">
          {(cfg?.models ?? []).map((m) => (
            <label
              key={m.key}
              className={`cursor-pointer rounded-xl border p-3 text-left transition ${model === m.key ? "border-[#E0141B] bg-[#FEF2F2]/60" : "border-[#E5E5E0] bg-[#FAF9F7] hover:bg-[#F0EFEA]"}`}
            >
              <input type="radio" name="fal-model" value={m.key} checked={model === m.key} onChange={() => setModel(m.key)} className="sr-only" />
              <div className={`text-[12.5px] font-bold ${model === m.key ? "text-[#E0141B]" : "text-[#141413]"}`}>{m.label}</div>
              <div className="font-mono-num mt-0.5 text-[12px] font-semibold text-[#141413]">${m.usd_per_sec}/giây</div>
              <div className="mt-0.5 text-[11px] text-[#57534E]">{m.note}</div>
            </label>
          ))}
        </div>
      </fieldset>

      {/* Ảnh + lời thoại */}
      <div className="mt-4 grid gap-4 sm:grid-cols-12">
        <div className="sm:col-span-4">
          <div className="mb-1.5 text-[12px] font-bold text-[#141413]">Ảnh MC (chân dung 9:16, miệng khép)</div>
          <div className="grid max-h-[210px] grid-cols-3 gap-1.5 overflow-y-auto rounded-xl border border-[#E5E5E0] p-1.5">
            {imageAssets.map((a) => (
              <button
                key={a.path}
                type="button"
                onClick={() => setImagePath(a.path)}
                aria-label={`Chọn ảnh ${a.name}`}
                aria-pressed={imagePath === a.path}
                className={`cursor-pointer overflow-hidden rounded-lg border-2 ${imagePath === a.path ? "border-[#E0141B]" : "border-transparent hover:border-[#D6D3CD]"}`}
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={mediaFileUrl(a.path)} alt={a.name} className="aspect-[9/16] w-full object-cover" loading="lazy" />
              </button>
            ))}
            {imageAssets.length === 0 && <div className="col-span-3 p-3 text-[12px] text-[#78716C]">Chưa có ảnh — bấm “Tải Video / Ảnh / Nhạc” ở đầu trang.</div>}
          </div>
        </div>

        <div className="space-y-2.5 sm:col-span-8">
          <label className="block text-[12px] font-bold text-[#141413]">
            Lời thoại MC (đọc bằng giọng đang chọn của luồng: {stream.ai_host.voice_id})
            <textarea
              value={script}
              onChange={(e) => setScript(e.target.value)}
              rows={5}
              className="mt-1 w-full rounded-xl border border-[#D6D3CD] px-3 py-2 text-[13px] font-normal"
            />
          </label>
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="block text-[12px] font-bold text-[#141413]">
              Tên clip
              <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="VD: Chào mở màn" className="mt-1 w-full rounded-lg border border-[#D6D3CD] px-3 py-1.5 text-[12.5px] font-normal" />
            </label>
            <label className="block text-[12px] font-bold text-[#141413]">
              Hạn mức tối đa / clip (USD)
              <input type="number" min={0.5} max={100} step={0.5} value={maxCost} onChange={(e) => setMaxCost(Number(e.target.value) || 1)} className="font-mono-num mt-1 w-full rounded-lg border border-[#D6D3CD] px-3 py-1.5 text-[12.5px] font-normal" />
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={doEstimate}
              disabled={busy !== "" || script.trim().length < 5}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[#D6D3CD] bg-white px-3 py-1.5 text-[12.5px] font-bold hover:bg-[#F5F5F4] disabled:cursor-not-allowed disabled:opacity-40"
            >
              {busy === "estimate" ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <Calculator className="h-3.5 w-3.5" aria-hidden />}
              Ước tính chi phí
            </button>
            <button
              type="button"
              onClick={doCreate}
              disabled={busy !== "" || !estimateFresh || !cfg?.configured || !imagePath || estimate?.too_long}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-[#E0141B] px-3.5 py-1.5 text-[12.5px] font-bold text-white hover:bg-[#C21117] disabled:cursor-not-allowed disabled:opacity-40"
            >
              {busy === "create" ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <Video className="h-3.5 w-3.5" aria-hidden />}
              Tạo video MC
            </button>
            {estimateFresh && estimate && (
              <span className="font-mono-num text-[12.5px] font-semibold text-[#141413]">
                {estimate.audio_sec}s · {money(estimate.cost_usd)}
                {estimate.too_long && <span className="ml-2 text-red-700">Quá dài (tối đa 300s)</span>}
              </span>
            )}
            {estimate && !estimateFresh && <span className="text-[12px] text-amber-700">Nội dung đã đổi — ước tính lại trước khi tạo.</span>}
          </div>
        </div>
      </div>

      {/* Jobs */}
      {jobs.length > 0 && (
        <div className="mt-5">
          <div className="mb-1.5 text-[12px] font-bold text-[#141413]">Clip đã tạo / đang tạo</div>
          <ul className="space-y-2">
            {jobs.map((j) => (
              <li key={j.id} className="flex flex-wrap items-center gap-3 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-2.5">
                {j.status === "done" && j.video_path ? (
                  <video src={mediaFileUrl(j.video_path)} controls muted preload="metadata" className="h-28 w-16 shrink-0 rounded-lg bg-black object-cover" />
                ) : (
                  <div className="grid h-28 w-16 shrink-0 place-items-center rounded-lg bg-[#F0EFEA]">
                    {j.status === "error" ? <TriangleAlert className="h-5 w-5 text-red-600" aria-hidden /> : <Loader2 className="h-5 w-5 animate-spin text-[#78716C]" aria-hidden />}
                  </div>
                )}
                <div className="min-w-[180px] flex-1">
                  <div className="text-[13px] font-bold text-[#141413]">{j.label}</div>
                  <div className="text-[11.5px] text-[#57534E]">{j.model_label} · {j.audio_sec}s</div>
                  <div className={`mt-0.5 text-[12px] ${j.status === "error" ? "text-red-700" : j.status === "done" ? "text-emerald-700" : "text-[#57534E]"}`}>
                    {j.status === "error" ? j.error : j.detail}
                  </div>
                  <div className="font-mono-num text-[11.5px] text-[#78716C]">
                    {j.cost_usd !== null ? `Đã tính: ${money(j.cost_usd)}` : `Dự kiến: ${money(j.est_cost_usd)}`}
                  </div>
                </div>
                {j.status === "done" && (
                  <button
                    type="button"
                    onClick={() => onAddScene(j.video_path, j.label)}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12px] font-bold hover:bg-[#F5F5F4]"
                  >
                    <Plus className="h-3.5 w-3.5" aria-hidden />
                    Gắn làm Cảnh mới
                  </button>
                )}
                {j.status === "done" && <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-label="Hoàn tất" />}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
