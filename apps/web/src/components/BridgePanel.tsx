"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Check, Copy, Download, Globe, PlugZap, RefreshCw } from "lucide-react";
import { api } from "@/lib/api";
import type { BridgeStatus, LiveStreamChannel } from "@/lib/types";

const EXT_ZIP = "/downloads/bystream-shopee-bridge.zip";

export function BridgePanel({ streams }: { streams: LiveStreamChannel[] }) {
  const [token, setToken] = useState("");
  const [copied, setCopied] = useState("");
  const [streamId, setStreamId] = useState("");
  const [status, setStatus] = useState<BridgeStatus | null>(null);
  const [error, setError] = useState("");
  const origin = typeof window !== "undefined" ? window.location.origin : "";

  useEffect(() => {
    api.bridgeInfo().then((r) => setToken(r.token)).catch((e: Error) => setError(e.message));
  }, []);
  useEffect(() => {
    if (!streamId && streams[0]) setStreamId(streams[0].id);
  }, [streams, streamId]);

  const refresh = useCallback(async () => {
    if (!streamId) return;
    try {
      setStatus(await api.bridgeStatus(streamId));
    } catch (e) {
      setError((e as Error).message);
    }
  }, [streamId]);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, [refresh]);

  const copy = async (label: string, value: string) => {
    await navigator.clipboard.writeText(value);
    setCopied(label);
    setTimeout(() => setCopied(""), 1500);
  };

  const rotate = async () => {
    if (!window.confirm("Đổi Bridge Token? Extension đang chạy sẽ ngừng hoạt động cho tới khi bạn dán token mới.")) return;
    setToken((await api.bridgeRotate()).token);
  };

  const st = status?.stats;
  const ageSec = st && st.last_seen_ms ? Math.round((Date.now() - st.last_seen_ms) / 1000) : null;
  const online = ageSec !== null && ageSec < 15;

  return (
    <section className="rounded-2xl border border-[#E5E5E0] bg-white p-5" aria-labelledby="bridge-title">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#F0EFEA] pb-3">
        <div className="flex items-center gap-2">
          <PlugZap className="h-4 w-4 text-[#E0141B]" aria-hidden />
          <div>
            <h2 id="bridge-title" className="text-[15px] font-bold text-[#141413]">Cầu nối Shopee Live (Chrome Extension)</h2>
            <p className="text-[11.5px] text-[#78716C]">
              Đọc bình luận thật → AI trả lời → tự gõ chat &amp; tự bấm Ghim trên chính tab Shopee Live của bạn (Windows &amp; macOS).
            </p>
          </div>
        </div>
        <a
          href={EXT_ZIP}
          download
          className="inline-flex items-center gap-1.5 rounded-xl bg-[#E0141B] px-3.5 py-2 text-[12.5px] font-bold text-white hover:bg-[#C21117]"
        >
          <Download className="h-4 w-4" aria-hidden />
          Tải Extension (.zip)
        </a>
      </div>

      {error && <div role="alert" className="mt-3 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12.5px] text-red-800">{error}</div>}

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div className="space-y-3">
          <div className="text-[12px] font-bold text-[#141413]">Thông tin dán vào Extension</div>
          <div className="rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3 text-[12.5px]">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-[11px] font-semibold text-[#78716C]">Địa chỉ VPS</div>
                <div className="font-mono-num truncate">{origin}</div>
              </div>
              <button type="button" onClick={() => copy("url", origin)} className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#D6D3CD] bg-white px-2 py-1 text-[11.5px] font-semibold hover:bg-[#F5F5F4]">
                {copied === "url" ? <Check className="h-3.5 w-3.5" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />} Copy
              </button>
            </div>
            <div className="mt-3 flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-[11px] font-semibold text-[#78716C]">Bridge Token</div>
                <div className="font-mono-num truncate">{token || "…"}</div>
              </div>
              <div className="flex gap-1.5">
                <button type="button" disabled={!token} onClick={() => copy("tok", token)} className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#D6D3CD] bg-white px-2 py-1 text-[11.5px] font-semibold hover:bg-[#F5F5F4] disabled:opacity-40">
                  {copied === "tok" ? <Check className="h-3.5 w-3.5" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />} Copy
                </button>
                <button type="button" onClick={rotate} className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#D6D3CD] bg-white px-2 py-1 text-[11.5px] font-semibold hover:bg-[#F5F5F4]">
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden /> Đổi
                </button>
              </div>
            </div>
          </div>

          <ol className="list-decimal space-y-1 pl-5 text-[12.5px] text-[#44403C]">
            <li>Tải &amp; giải nén file zip → Chrome <code className="rounded bg-[#F5F5F4] px-1">chrome://extensions</code> → bật <b>Chế độ nhà phát triển</b> → <b>Tải tiện ích đã giải nén</b>.</li>
            <li>Mở popup extension → dán Địa chỉ VPS + Token → chọn luồng.</li>
            <li>Mở tab phòng Shopee Live → bấm “Chọn dòng bình luận / ô chat / dòng sản phẩm” rồi click đúng vị trí trên trang.</li>
            <li>Bật “Bật cầu nối”. Trạng thái bên phải sẽ chuyển <b>Đang kết nối</b>.</li>
          </ol>
        </div>

        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Globe className="h-4 w-4 text-[#57534E]" aria-hidden />
            <select
              value={streamId}
              onChange={(e) => setStreamId(e.target.value)}
              aria-label="Chọn luồng để xem trạng thái cầu nối"
              className="rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1.5 text-[12.5px] font-semibold"
            >
              {streams.map((s) => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
            <span className={`rounded-full px-2.5 py-0.5 text-[11.5px] font-bold ${online ? "bg-emerald-50 text-emerald-700" : "bg-[#F5F5F4] text-[#78716C]"}`}>
              {online ? "Đang kết nối" : ageSec === null ? "Chưa có extension kết nối" : `Mất kết nối ${ageSec}s`}
            </span>
          </div>

          <dl className="font-mono-num grid grid-cols-2 gap-x-4 gap-y-1 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3 text-[12.5px]">
            <dt className="text-[#78716C]">Bình luận nhận</dt><dd className="text-right font-semibold">{st?.comments_in ?? 0}</dd>
            <dt className="text-[#78716C]">Chat đã xếp hàng</dt><dd className="text-right font-semibold">{st?.chat_queued ?? 0}</dd>
            <dt className="text-[#78716C]">Ghim đã xếp hàng</dt><dd className="text-right font-semibold">{st?.pin_queued ?? 0}</dd>
            <dt className="text-[#78716C]">Thực thi thành công</dt><dd className="text-right font-semibold text-emerald-700">{st?.acks_ok ?? 0}</dd>
            <dt className="text-[#78716C]">Thực thi lỗi</dt><dd className="text-right font-semibold text-red-700">{st?.acks_failed ?? 0}</dd>
            <dt className="text-[#78716C]">Phiên bản Extension</dt><dd className="text-right font-semibold">{st?.extension_version || "—"}</dd>
          </dl>

          {st?.last_error && <div className="rounded-lg bg-red-50 px-3 py-2 text-[12px] text-red-800">Lỗi gần nhất: {st.last_error}</div>}

          {status && status.recent_acks.length > 0 && (
            <ul className="max-h-32 space-y-1 overflow-y-auto text-[12px]">
              {status.recent_acks.map((a) => (
                <li key={a.action_id} className={a.ok ? "text-emerald-700" : "text-red-700"}>
                  {a.ok ? "✓" : "✗"} {a.action_id} {a.detail && `— ${a.detail}`}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
