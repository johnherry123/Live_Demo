"use strict";
const $ = (id) => document.getElementById(id);
const PICKS = ["row", "chatInput", "chatSend", "productRow", "pinBtn"];

let cfg = { enabled: false, serverUrl: "", token: "", streamId: "", selectors: {} };

function setMsg(id, text, kind) {
  const el = $(id);
  el.textContent = text;
  el.className = "msg" + (kind ? " " + kind : "");
}

async function saveCfg(patch) {
  const { cfg: cur } = await chrome.storage.local.get("cfg");
  cfg = Object.assign({ enabled: false, serverUrl: "", token: "", streamId: "", selectors: {} }, cur || {}, patch);
  await chrome.storage.local.set({ cfg });
}

function renderPicks() {
  PICKS.forEach((k) => { $("ok-" + k).textContent = cfg.selectors && cfg.selectors[k] ? "✓" : ""; });
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

async function loadStreams() {
  const res = await chrome.runtime.sendMessage({ type: "streams" });
  const sel = $("streamId");
  sel.innerHTML = "";
  if (!res || !res.ok) {
    setMsg("connMsg", (res && res.error) || "Không kết nối được", "bad");
    return false;
  }
  res.data.forEach((s) => {
    const o = document.createElement("option");
    o.value = s.id;
    o.textContent = `${s.name} • ${s.shop_name} • ${s.region} • ${s.status}`;
    sel.appendChild(o);
  });
  if (cfg.streamId && res.data.some((s) => s.id === cfg.streamId)) sel.value = cfg.streamId;
  else if (res.data[0]) await saveCfg({ streamId: res.data[0].id });
  sel.value = cfg.streamId;
  setMsg("connMsg", `Đã kết nối VPS (${res.data.length} luồng).`, "ok");
  return true;
}

async function init() {
  const { cfg: c } = await chrome.storage.local.get("cfg");
  cfg = Object.assign(cfg, c || {});
  $("serverUrl").value = cfg.serverUrl || "";
  $("token").value = cfg.token || "";
  $("enabled").checked = !!cfg.enabled;
  renderPicks();
  if (cfg.serverUrl && cfg.token) loadStreams();
  renderRuntime();
  renderDetected();
}

$("connect").addEventListener("click", async () => {
  const serverUrl = $("serverUrl").value.trim().replace(/\/+$/, "");
  const token = $("token").value.trim();
  if (!/^https?:\/\//i.test(serverUrl) || !token) { setMsg("connMsg", "Nhập địa chỉ VPS (https://...) và Bridge Token", "bad"); return; }
  try {
    const granted = await chrome.permissions.request({ origins: [serverUrl + "/*"] });
    if (!granted) setMsg("connMsg", "Bạn chưa cấp quyền truy cập VPS — vẫn thử kết nối...", "");
  } catch (e) { /* một số bản Chrome không yêu cầu */ }
  await saveCfg({ serverUrl, token });
  await loadStreams();
});

$("streamId").addEventListener("change", () => saveCfg({ streamId: $("streamId").value }));
$("enabled").addEventListener("change", () => saveCfg({ enabled: $("enabled").checked }));

document.querySelectorAll("[data-pick]").forEach((b) =>
  b.addEventListener("click", async () => {
    const tab = await activeTab();
    if (!tab || !/^https?:/.test(tab.url || "")) { setMsg("findMsg", "Hãy mở tab Shopee Live trước", "bad"); return; }
    await chrome.tabs.sendMessage(tab.id, { type: "startPick", target: b.dataset.pick }).catch(() => {});
    window.close();
  })
);

$("testFind").addEventListener("click", async () => {
  const tab = await activeTab();
  if (!tab) return;
  await chrome.storage.local.remove("findReport");
  await chrome.tabs.sendMessage(tab.id, { type: "testFind" }).catch(() => {});
  setTimeout(async () => {
    const { findReport: r } = await chrome.storage.local.get("findReport");
    if (!r) { setMsg("findMsg", "Không nhận được phản hồi — hãy tải lại trang Shopee Live rồi thử lại.", "bad"); return; }
    const ok = r.rows > 0 && r.chat;
    setMsg(
      "findMsg",
      `Dòng bình luận: ${r.rows} · Ô chat: ${r.chat ? "thấy" : "KHÔNG thấy"} · Dòng sản phẩm: ${r.productRows} · Nút Ghim: ${r.pinBtn ? "thấy" : "chưa thấy"}`,
      ok ? "ok" : "bad"
    );
  }, 700);
});

function renderRuntime() {
  chrome.storage.local.get(null).then((all) => {
    const frames = Object.keys(all).filter((k) => k.startsWith("rt_")).map((k) => all[k]).sort((a, b) => b.at - a.at);
    if (!frames.length) { $("stats").textContent = "Chưa chạy (mở tab Shopee Live và bật cầu nối)"; return; }
    const r = frames[0];
    const ago = r.lastSyncAt ? Math.round((Date.now() - r.lastSyncAt) / 1000) + "s trước" : "chưa";
    $("stats").textContent =
      `Đồng bộ gần nhất: ${ago}\nBình luận gửi lên: ${r.sent} (VPS nhận ${r.accepted})\n` +
      `Hành động xong: ${r.actionsDone} · lỗi: ${r.actionsFailed}\nDòng bình luận trên trang: ${r.rowsOnPage}` +
      (r.lastError ? `\n⚠ ${r.lastError}` : "");
  });
}

function renderDetected() {
  chrome.storage.local.get("detectedRtmp").then(({ detectedRtmp: d }) => {
    if (!d) return;
    const masked = d.stream_key ? d.stream_key.slice(0, 3) + "…" + d.stream_key.slice(-3) : "(chưa tách được key)";
    setMsg("detected", `Đã bắt từ ${d.host}: ${d.rtmp_url} · key ${masked}`, "ok");
    if (!$("rtmpUrl").value) $("rtmpUrl").value = d.rtmp_url;
    if (!$("rtmpKey").value) $("rtmpKey").value = d.stream_key || "";
  });
}

$("pushRtmp").addEventListener("click", async () => {
  const rtmp_url = $("rtmpUrl").value.trim();
  const stream_key = $("rtmpKey").value.trim();
  if (!rtmp_url) { setMsg("rtmpMsg", "Thiếu RTMP URL", "bad"); return; }
  const res = await chrome.runtime.sendMessage({ type: "pushRtmp", rtmp_url, stream_key, start: $("startNow").checked });
  if (res && res.ok) setMsg("rtmpMsg", res.data.started ? "Đã lưu RTMP và BẮT ĐẦU phát lên Shopee." : "Đã lưu RTMP vào luồng (chưa bắt đầu phát).", "ok");
  else setMsg("rtmpMsg", (res && res.error) || "Lỗi không xác định", "bad");
});

chrome.storage.onChanged.addListener(() => { renderRuntime(); renderDetected(); });
setInterval(renderRuntime, 2000);
init();
