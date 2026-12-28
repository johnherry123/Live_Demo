/* Content script (isolated world) trên tab Shopee Live:
 * 1) Đọc bình luận thật (MutationObserver) -> gửi lên VPS Bystream
 * 2) Nhận hành động từ VPS: gõ chat trả lời + bấm Ghim sản phẩm (có giãn cách chống spam)
 * 3) Chế độ "chọn bằng chuột" để khoanh vùng bình luận / ô chat / danh sách sản phẩm trên bất kỳ giao diện Shopee nào
 */
(function () {
  "use strict";
  if (window.__bystreamBridgeLoaded) return;
  window.__bystreamBridgeLoaded = true;

  const Core = globalThis.BystreamCore;
  const FLUSH_MS = 2000;
  const CHAT_GAP_MS = 6000;
  const PIN_GAP_MS = 8000;
  const MAX_PENDING = 60;
  const MAX_ACTION_QUEUE = 10;

  let cfg = { enabled: false, serverUrl: "", token: "", streamId: "", selectors: {} };
  const rt = { sent: 0, accepted: 0, actionsDone: 0, actionsFailed: 0, lastSyncAt: 0, lastError: "", rowsOnPage: 0 };
  const seenRows = new WeakSet();
  const session = Math.random().toString(36).slice(2, 8);
  let counter = 0;
  let pending = [];
  let actionQueue = [];
  let observer = null;
  let flushTimer = null;
  let inflight = false;
  let draining = false;
  let lastChatAt = 0;
  let lastPinAt = 0;
  let persistTimer = null;
  const sentTexts = [];

  const norm = (s) => String(s || "").toLowerCase().replace(/\s+/g, "");
  function isOwnEcho(content) {
    const c = norm(content);
    const now = Date.now();
    while (sentTexts.length && now - sentTexts[0].at > 120000) sentTexts.shift();
    return sentTexts.some((s) => c.length > 0 && (c.includes(s.text) || (c.length > 10 && s.text.includes(c))));
  }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const rand = (a, b) => a + Math.random() * (b - a);
  const sel = () => cfg.selectors || {};

  function q1(selector, root) {
    if (!selector) return null;
    try { return (root || document).querySelector(selector); } catch (e) { return null; }
  }
  function qAll(selector, root) {
    if (!selector) return [];
    try { return Array.from((root || document).querySelectorAll(selector)); } catch (e) { return []; }
  }
  function isVisible(el) {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const st = getComputedStyle(el);
    return st.visibility !== "hidden" && st.display !== "none";
  }

  /* ------------------------------------------------------------ runtime stats */
  function persistRuntime() {
    if (persistTimer) return;
    persistTimer = setTimeout(() => {
      persistTimer = null;
      rt.rowsOnPage = qAll(sel().row).length;
      chrome.storage.local.set({ ["rt_" + (location.hostname || "x")]: Object.assign({}, rt, { at: Date.now(), frame: window === window.top ? "top" : "iframe" }) });
    }, 800);
  }

  /* ------------------------------------------------------------ đọc bình luận */
  function handleRow(row) {
    if (seenRows.has(row)) return;
    const parsed = Core.parseRow(row, { nameSel: sel().nameSel, textSel: sel().textSel });
    if (!parsed) return; // chưa render xong -> mutation sau sẽ thử lại
    seenRows.add(row);
    if (isOwnEcho(parsed.content)) return; // chính câu trả lời của bot hiện lại trong khung chat -> không đọc lại (chống vòng lặp tự trả lời)
    pending.push({ ext_id: session + "-" + ++counter, username: parsed.username, content: parsed.content });
    if (pending.length > MAX_PENDING) pending.splice(0, pending.length - MAX_PENDING);
  }

  function scanNode(node) {
    const rowSel = sel().row;
    if (!rowSel || !node || node.nodeType !== 1) return;
    try {
      if (node.matches(rowSel)) handleRow(node);
      else {
        const parentRow = node.closest(rowSel);
        if (parentRow) handleRow(parentRow);
      }
      node.querySelectorAll(rowSel).forEach(handleRow);
    } catch (e) { /* selector lỗi */ }
  }

  function markExistingRowsSeen() {
    qAll(sel().row).forEach((r) => seenRows.add(r)); // không đẩy lịch sử bình luận cũ lên VPS
  }

  /* ------------------------------------------------------------ gửi/nhận */
  async function flush() {
    if (inflight || !cfg.enabled) return;
    inflight = true;
    const batch = pending.splice(0, 30);
    try {
      const res = await chrome.runtime.sendMessage({ type: "sync", comments: batch });
      if (!res || !res.ok) {
        rt.lastError = (res && res.error) || "Không có phản hồi từ extension background";
        if (res && res.network) pending.unshift(...batch); // mất mạng -> giữ lại gửi sau
      } else {
        rt.lastError = "";
        rt.lastSyncAt = Date.now();
        rt.sent += batch.length;
        rt.accepted += (res.data && res.data.accepted) || 0;
        const acts = (res.data && res.data.actions) || [];
        acts.forEach((a) => { if (actionQueue.length < MAX_ACTION_QUEUE) actionQueue.push(a); });
      }
    } catch (e) {
      rt.lastError = "Extension: " + (e && e.message ? e.message : e);
    } finally {
      inflight = false;
      persistRuntime();
    }
    drainActions();
  }

  /* ------------------------------------------------------------ thực thi hành động */
  function findChatInput() {
    const custom = q1(sel().chatInput);
    if (custom) return custom;
    const cands = qAll('textarea, input[type="text"], input:not([type]), [contenteditable="true"], [contenteditable=""]').filter(isVisible);
    const hinted = cands.filter((c) => Core.CHAT_HINT_RE.test((c.getAttribute("placeholder") || "") + " " + (c.getAttribute("aria-label") || "")));
    return (hinted.length ? hinted : []).pop() || null;
  }

  function setInputValue(el, text) {
    el.focus();
    if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, "value").set.call(el, text);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else {
      const sel0 = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(el);
      sel0.removeAllRanges();
      sel0.addRange(range);
      if (!document.execCommand("insertText", false, text)) {
        el.textContent = text;
        el.dispatchEvent(new InputEvent("input", { bubbles: true, data: text, inputType: "insertText" }));
      }
    }
  }

  function inputIsEmpty(el) {
    return ((el.value !== undefined ? el.value : el.innerText) || "").trim() === "";
  }

  function pressEnter(el) {
    ["keydown", "keypress", "keyup"].forEach((t) =>
      el.dispatchEvent(new KeyboardEvent(t, { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }))
    );
  }

  function findSendButtonNear(input) {
    let n = input.parentElement;
    for (let i = 0; i < 4 && n; i++, n = n.parentElement) {
      const btns = Array.from(n.querySelectorAll('button, [role="button"]')).filter(isVisible);
      const byText = btns.find((b) => Core.SEND_RE.test((b.textContent || "") + " " + (b.getAttribute("aria-label") || "") + " " + (b.getAttribute("title") || "")));
      if (byText) return byText;
    }
    return null;
  }

  async function doChat(text) {
    const input = findChatInput();
    if (!input) throw new Error("Không tìm thấy ô chat — mở popup và bấm 'Chọn ô chat'");
    sentTexts.push({ text: norm(text), at: Date.now() });
    setInputValue(input, text);
    await sleep(rand(300, 700));
    const custom = q1(sel().chatSend);
    if (custom) custom.click();
    else pressEnter(input);
    await sleep(700);
    if (inputIsEmpty(input)) return;
    const btn = custom || findSendButtonNear(input);
    if (btn) { btn.click(); await sleep(700); }
    if (!inputIsEmpty(input)) throw new Error("Đã gõ chữ nhưng Shopee chưa gửi — bấm 'Chọn nút Gửi' trong popup");
  }

  function findPinButton(row) {
    const custom = q1(sel().pinBtn, row);
    if (custom) return custom;
    const cands = Array.from(row.querySelectorAll('button, [role="button"], a, div, span'));
    return (
      cands.find((c) => {
        const t = ((c.children.length === 0 ? c.textContent : "") || "").trim();
        const label = (c.getAttribute("aria-label") || "") + " " + (c.getAttribute("title") || "");
        return (t.length > 0 && t.length < 20 && Core.PIN_RE.test(t)) || Core.PIN_RE.test(label);
      }) || null
    );
  }

  async function doPin(pinIndex) {
    const rows = qAll(sel().productRow);
    if (!rows.length) throw new Error("Chưa chọn danh sách sản phẩm — bấm 'Chọn dòng sản phẩm' trong popup");
    const byNumber = rows.find((r) => Core.leadingNumber(r.innerText) === pinIndex);
    const row = byNumber || rows[pinIndex - 1];
    if (!row) throw new Error("Không có sản phẩm số " + pinIndex + " trong danh sách Shopee");
    const btn = findPinButton(row);
    if (!btn) throw new Error("Không thấy nút Ghim ở sản phẩm số " + pinIndex + " — bấm 'Chọn nút Ghim'");
    btn.click();
  }

  async function drainActions() {
    if (draining) return;
    draining = true;
    try {
      while (actionQueue.length && cfg.enabled) {
        const a = actionQueue.shift();
        let ok = true;
        let detail = "";
        try {
          if (a.type === "chat") {
            const wait = lastChatAt + CHAT_GAP_MS + rand(0, 2000) - Date.now();
            if (wait > 0) await sleep(wait);
            await doChat(String(a.text || ""));
            lastChatAt = Date.now();
          } else if (a.type === "pin") {
            const wait = lastPinAt + PIN_GAP_MS - Date.now();
            if (wait > 0) await sleep(wait);
            await doPin(Number(a.pin_index));
            lastPinAt = Date.now();
          } else {
            throw new Error("Hành động không hỗ trợ: " + a.type);
          }
          rt.actionsDone++;
        } catch (e) {
          ok = false;
          detail = e && e.message ? e.message : String(e);
          rt.actionsFailed++;
          rt.lastError = detail;
        }
        chrome.runtime.sendMessage({ type: "ack", actionId: a.id, ok, detail });
        persistRuntime();
      }
    } finally {
      draining = false;
    }
  }

  /* ------------------------------------------------------------ vòng đời */
  function stop() {
    if (observer) { observer.disconnect(); observer = null; }
    if (flushTimer) { clearInterval(flushTimer); flushTimer = null; }
  }

  function start() {
    stop();
    if (!cfg.enabled || !cfg.streamId || !cfg.token || !cfg.serverUrl) return;
    markExistingRowsSeen();
    observer = new MutationObserver((muts) => {
      for (const m of muts) {
        m.addedNodes.forEach(scanNode);
        if (m.target && m.target.nodeType === 1) scanNode(m.target);
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });
    flushTimer = setInterval(flush, FLUSH_MS);
    persistRuntime();
  }

  async function loadCfg() {
    const { cfg: c } = await chrome.storage.local.get("cfg");
    cfg = Object.assign({ enabled: false, serverUrl: "", token: "", streamId: "", selectors: {} }, c || {});
    start();
  }
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes.cfg) loadCfg();
  });

  /* ------------------------------------------------------------ RTMP từ hook.js */
  window.addEventListener("message", (ev) => {
    if (ev.source !== window || !ev.data || ev.data.source !== "bystream-hook" || ev.data.type !== "rtmp") return;
    chrome.storage.local.set({ detectedRtmp: Object.assign({}, ev.data.data, { at: Date.now(), host: location.hostname }) });
  });

  /* ------------------------------------------------------------ chọn bằng chuột */
  const PICK_LABEL = {
    row: "1 dòng BÌNH LUẬN bất kỳ",
    chatInput: "Ô NHẬP chat",
    chatSend: "Nút GỬI chat",
    productRow: "1 dòng SẢN PHẨM trong giỏ hàng live",
    pinBtn: "Nút GHIM của 1 sản phẩm"
  };
  let picking = null;

  function toast(text) {
    const d = document.createElement("div");
    d.textContent = text;
    d.style.cssText = "position:fixed;z-index:2147483647;left:50%;top:16px;transform:translateX(-50%);background:#111;color:#fff;padding:10px 16px;border-radius:10px;font:600 13px system-ui;box-shadow:0 6px 24px rgba(0,0,0,.35)";
    document.documentElement.appendChild(d);
    setTimeout(() => d.remove(), 3500);
  }

  function startPick(target) {
    stopPick();
    const box = document.createElement("div");
    box.style.cssText = "position:fixed;z-index:2147483646;pointer-events:none;border:2px solid #EE4D2D;background:rgba(238,77,45,.12);border-radius:4px";
    document.documentElement.appendChild(box);
    const banner = document.createElement("div");
    banner.textContent = "Bystream: bấm vào " + PICK_LABEL[target] + " (Esc để huỷ)";
    banner.style.cssText = "position:fixed;z-index:2147483647;left:50%;top:12px;transform:translateX(-50%);background:#EE4D2D;color:#fff;padding:9px 16px;border-radius:10px;font:700 13px system-ui;pointer-events:none";
    document.documentElement.appendChild(banner);

    const over = (e) => {
      const r = e.target.getBoundingClientRect();
      Object.assign(box.style, { left: r.left + "px", top: r.top + "px", width: r.width + "px", height: r.height + "px" });
    };
    const click = async (e) => {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
      let selector = null;
      if (target === "row" || target === "productRow") selector = Core.deriveRowSelector(e.target);
      else selector = Core.deriveUniqueSelector(e.target.closest("button, [role=button], textarea, input, [contenteditable]") || e.target);
      stopPick();
      if (!selector) { toast("Không suy ra được vùng chọn ổn định — thử bấm vào phần tử khác."); return; }
      const { cfg: c } = await chrome.storage.local.get("cfg");
      const next = Object.assign({}, c || {});
      next.selectors = Object.assign({}, next.selectors, { [target]: selector });
      await chrome.storage.local.set({ cfg: next });
      toast("Đã lưu: " + PICK_LABEL[target] + " → " + selector);
    };
    const key = (e) => { if (e.key === "Escape") stopPick(); };
    document.addEventListener("mouseover", over, true);
    document.addEventListener("click", click, true);
    document.addEventListener("keydown", key, true);
    picking = () => {
      document.removeEventListener("mouseover", over, true);
      document.removeEventListener("click", click, true);
      document.removeEventListener("keydown", key, true);
      box.remove();
      banner.remove();
    };
  }
  function stopPick() {
    if (picking) { picking(); picking = null; }
  }

  async function reportFind() {
    const rows = qAll(sel().row).length;
    const productRows = qAll(sel().productRow).length;
    const chat = !!findChatInput();
    const pinBtn = productRows ? !!findPinButton(qAll(sel().productRow)[0]) : false;
    const { findReport: old } = await chrome.storage.local.get("findReport");
    const merged = {
      rows: Math.max(rows, (old && old.rows) || 0),
      productRows: Math.max(productRows, (old && old.productRows) || 0),
      chat: chat || !!(old && old.chat),
      pinBtn: pinBtn || !!(old && old.pinBtn),
      at: Date.now()
    };
    await chrome.storage.local.set({ findReport: merged });
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (!msg) return;
    if (msg.type === "startPick" && PICK_LABEL[msg.target]) startPick(msg.target);
    if (msg.type === "testFind") reportFind();
  });

  loadCfg();
})();
