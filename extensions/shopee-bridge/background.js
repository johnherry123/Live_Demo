/* Service worker: toàn bộ gọi mạng tới VPS Bystream đi qua đây (token không lộ ra trang Shopee). */
"use strict";

async function getCfg() {
  const { cfg } = await chrome.storage.local.get("cfg");
  return cfg || {};
}

async function api(path, method, body) {
  const cfg = await getCfg();
  if (!cfg.serverUrl || !cfg.token) return { ok: false, error: "Chưa cấu hình địa chỉ VPS / Bridge Token trong popup" };
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 15000);
  try {
    const res = await fetch(cfg.serverUrl.replace(/\/+$/, "") + path, {
      method: method || "GET",
      headers: { "Content-Type": "application/json", "x-bridge-token": cfg.token },
      body: body ? JSON.stringify(body) : undefined,
      signal: ctl.signal
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* body rỗng */ }
    if (!res.ok) {
      const detail = data && data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : "HTTP " + res.status;
      return { ok: false, status: res.status, error: detail };
    }
    return { ok: true, data };
  } catch (e) {
    return { ok: false, network: true, error: "Không kết nối được VPS: " + (e && e.name === "AbortError" ? "quá thời gian chờ" : (e && e.message) || e) };
  } finally {
    clearTimeout(timer);
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    const cfg = await getCfg();
    switch (msg && msg.type) {
      case "sync":
        return api("/api/bridge/sync", "POST", {
          stream_id: cfg.streamId,
          platform: "shopee",
          comments: msg.comments || [],
          extension_version: chrome.runtime.getManifest().version
        });
      case "ack":
        return api("/api/bridge/ack", "POST", { stream_id: cfg.streamId, action_id: msg.actionId, ok: !!msg.ok, detail: msg.detail || "" });
      case "streams":
        return api("/api/bridge/streams", "GET");
      case "pushRtmp":
        return api("/api/bridge/rtmp", "POST", {
          stream_id: cfg.streamId,
          rtmp_url: msg.rtmp_url,
          stream_key: msg.stream_key || "",
          start: !!msg.start
        });
      default:
        return { ok: false, error: "Lệnh không hỗ trợ" };
    }
  })().then(sendResponse);
  return true;
});
