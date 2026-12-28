"use strict";
/* E2E thật: Backend FastAPI thật (uvicorn) <-> background.js <-> content.js chạy trong jsdom với trang Shopee giả.
 * Kiểm chứng toàn vòng: bình luận mới trên trang -> VPS phân loại -> extension gõ chat vào ô chat + bấm Ghim đúng mã. */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const { spawn } = require("node:child_process");
const { JSDOM } = require("jsdom");

const ROOT = path.resolve(__dirname, "..", "..", "..");
const SERVER_DIR = path.join(ROOT, "services", "stream-server");
const PY = process.env.BYSTREAM_PYTHON || path.join(ROOT, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const EXT = path.resolve(__dirname, "..");
const PORT = 8765;
const BASE = `http://127.0.0.1:${PORT}`;
const PASS = "e2e-pass-123";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, ms, label) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const v = await fn();
    if (v) return v;
    await sleep(150);
  }
  throw new Error("Quá thời gian chờ: " + label);
}

function makeChrome(store, listenersByKind) {
  const changeListeners = [];
  return {
    storage: {
      local: {
        async get(keys) {
          if (keys === null || keys === undefined) return JSON.parse(JSON.stringify(store));
          const ks = Array.isArray(keys) ? keys : [keys];
          const out = {};
          ks.forEach((k) => { if (k in store) out[k] = JSON.parse(JSON.stringify(store[k])); });
          return out;
        },
        async set(obj) {
          const changes = {};
          Object.keys(obj).forEach((k) => { changes[k] = { newValue: obj[k] }; store[k] = JSON.parse(JSON.stringify(obj[k])); });
          changeListeners.forEach((l) => l(changes, "local"));
        },
        async remove(k) { delete store[k]; }
      },
      onChanged: { addListener: (l) => changeListeners.push(l) }
    },
    runtime: {
      getManifest: () => ({ version: "1.0.0-test" }),
      onMessage: { addListener: (l) => listenersByKind.push(l) },
      sendMessage: (msg) =>
        new Promise((resolve) => {
          const l = listenersByKind.bgListeners[0];
          l(msg, {}, resolve);
        })
    }
  };
}

test("E2E: bình luận Shopee giả -> VPS thật -> extension gõ chat + ghim mã 3", { timeout: 90000 }, async (t) => {
  if (!fs.existsSync(PY)) { t.skip("Không tìm thấy Python venv: " + PY); return; }
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "bsb-e2e-"));
  const server = spawn(PY, ["-m", "uvicorn", "app.main:app", "--port", String(PORT), "--log-level", "warning"], {
    cwd: SERVER_DIR,
    env: Object.assign({}, process.env, { BYSTREAM_DATA_DIR: dataDir, BYSTREAM_AUTH_PASS: PASS }),
    stdio: ["ignore", "pipe", "pipe"]
  });
  let serverLog = "";
  server.stderr.on("data", (d) => (serverLog += d));
  try {
    await waitFor(async () => { try { return (await fetch(BASE + "/api/health")).ok; } catch { return false; } }, 40000, "server khởi động");

    const info = await (await fetch(BASE + "/api/bridge/info", { headers: { "x-api-key": PASS } })).json();
    const token = info.token;
    assert.match(token, /^bsb_/);
    const streams = await (await fetch(BASE + "/api/bridge/streams", { headers: { "x-bridge-token": token } })).json();
    const streamId = streams[0].id;

    // ---- background.js trong vm (fetch thật)
    const store = {};
    const bgListeners = [];
    const bgChrome = makeChrome(store, bgListeners);
    bgListeners.bgListeners = bgListeners;
    const ctx = vm.createContext({ chrome: bgChrome, fetch, AbortController, setTimeout, clearTimeout, console });
    vm.runInContext(fs.readFileSync(path.join(EXT, "background.js"), "utf8"), ctx);

    // ---- trang Shopee giả trong jsdom
    const dom = new JSDOM(
      `<body>
        <div id="chat"><div class="cmt"><span class="n">cu_1:</span><span class="t">tin cũ 1</span></div>
          <div class="cmt"><span class="n">cu_2:</span><span class="t">tin cũ 2</span></div>
          <div class="cmt"><span class="n">cu_3:</span><span class="t">tin cũ 3</span></div></div>
        <textarea id="box" placeholder="Nói gì đó..."></textarea>
        <ul id="products">
          <li class="prod"><span>1</span> Áo A <button>Xoá</button><button>Ghim</button></li>
          <li class="prod"><span>2</span> Áo B <button>Xoá</button><button>Ghim</button></li>
          <li class="prod"><span>3</span> Áo C <button>Xoá</button><button>Ghim</button></li>
        </ul></body>`,
      { runScripts: "outside-only", pretendToBeVisual: true, url: "https://live.shopee.vn/room/1" }
    );
    const w = dom.window;
    w.Element.prototype.getBoundingClientRect = function () { return { left: 0, top: 0, width: 100, height: 20, right: 100, bottom: 20 }; };
    const pinClicks = [];
    const sentChats = [];
    w.document.querySelectorAll("li.prod").forEach((li, i) => {
      li.querySelectorAll("button")[1].addEventListener("click", () => pinClicks.push(i + 1));
    });
    const box = w.document.getElementById("box");
    box.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const v = box.value;
      if (!v.trim()) return;
      sentChats.push(v);
      box.value = "";
      const row = w.document.createElement("div");
      row.className = "cmt";
      row.innerHTML = `<span class="n">Shop:</span><span class="t"></span>`;
      row.querySelector(".t").textContent = v;
      w.document.getElementById("chat").appendChild(row); // tin của chính shop hiện lại -> extension không được đọc lại
    });

    const contentListeners = [];
    const contentChrome = makeChrome(store, contentListeners);
    contentChrome.runtime.sendMessage = bgChrome.runtime.sendMessage;
    w.chrome = contentChrome;
    await bgChrome.storage.local.set({
      cfg: { enabled: true, serverUrl: BASE, token, streamId, selectors: { row: ".cmt", productRow: "li.prod" } }
    });
    w.eval(fs.readFileSync(path.join(EXT, "core.js"), "utf8"));
    w.eval(fs.readFileSync(path.join(EXT, "content.js"), "utf8"));
    await sleep(300);

    // Khách mới bình luận
    const row = w.document.createElement("div");
    row.className = "cmt";
    row.innerHTML = `<span class="n">tuan_anh:</span><span class="t">1m75 72kg mặc mã 3 màu đen</span>`;
    w.document.getElementById("chat").appendChild(row);

    await waitFor(() => sentChats.length >= 1 && pinClicks.length >= 1, 30000, "extension gõ chat + ghim");
    assert.ok(sentChats[0].startsWith("@tuan_anh"), "câu trả lời phải gắn @tên khách: " + sentChats[0]);
    assert.ok(sentChats[0].length <= 140);
    assert.deepEqual(pinClicks, [3], "phải ghim đúng sản phẩm mã 3");

    await sleep(2800); // chờ thêm 1 chu kỳ sync: tin của chính shop KHÔNG được gửi ngược lên
    const comments = await (await fetch(`${BASE}/api/comments?stream_id=${streamId}&limit=50`, { headers: { "x-api-key": PASS } })).json();
    assert.equal(comments.filter((c) => c.username === "tuan_anh").length, 1);
    assert.equal(comments.filter((c) => c.username === "Shop").length, 0, "không được đọc lại tin của chính shop");
    assert.equal(comments.filter((c) => c.username.startsWith("cu_")).length, 0, "không đẩy lịch sử bình luận cũ");

    const status = await (await fetch(`${BASE}/api/bridge/status?stream_id=${streamId}`, { headers: { "x-bridge-token": token } })).json();
    assert.equal(status.stats.acks_ok, 2);
    assert.equal(status.stats.acks_failed, 0);
    assert.equal(status.stats.extension_version, "1.0.0-test");
    w.close();
  } finally {
    server.kill();
    if (process.env.BSB_E2E_DEBUG) console.log(serverLog);
  }
});
