/* Bystream Shopee Bridge - lõi thuần (không phụ thuộc chrome.*), dùng chung cho content/hook và test Node. */
(function (root) {
  "use strict";

  var PIN_RE = /gh[iì]m|\bpin(ned)?\b|sematkan|pasang|ปักหมุด|fixar|置[頂顶]/i;
  var SEND_RE = /\bsend\b|gửi|kirim|ส่ง|送出|发送|發送|enviar/i;
  var CHAT_HINT_RE = /comment|bình luận|binh luan|chat|nói gì|say something|komen|ความคิดเห็น|留言|評論|评论|说点|comentar|mengomentari/i;
  var IDENT_RE = /^[A-Za-z_][\w-]*$/;

  function cleanName(s) {
    return String(s || "").replace(/\s+/g, " ").replace(/^@+/, "").replace(/[:：]+\s*$/, "").trim();
  }

  function parseRowParts(parts, fullText) {
    var user = "";
    var content = "";
    if (parts && parts.length >= 2) {
      user = cleanName(parts[0]);
      content = parts.slice(1).join(" ").replace(/\s+/g, " ").trim();
    } else {
      var m = /^(.{1,60}?)[:：]\s*([\s\S]+)$/.exec(String(fullText || "").trim());
      if (m) {
        user = cleanName(m[1]);
        content = m[2].replace(/\s+/g, " ").trim();
      }
    }
    if (!user || !content || user.length > 60 || content.length > 500 || user === content) return null;
    return { username: user, content: content };
  }

  function leafChildren(el) {
    var node = el;
    var guard = 0;
    while (node.children && node.children.length === 1 && guard++ < 4) node = node.children[0];
    return Array.prototype.slice.call(node.children || []);
  }

  /** sel = {nameSel, textSel} tuỳ chọn (selector tương đối trong dòng bình luận). */
  function parseRow(el, sel) {
    sel = sel || {};
    if (sel.nameSel && sel.textSel && el.querySelector) {
      var n = el.querySelector(sel.nameSel);
      var t = el.querySelector(sel.textSel);
      if (n && t) return parseRowParts([n.textContent, t.textContent], "");
    }
    var parts = leafChildren(el)
      .map(function (c) { return (c.textContent || "").trim(); })
      .filter(Boolean);
    return parseRowParts(parts, el.textContent);
  }

  /* ---------------------------------------------------------------- RTMP */
  function splitRtmp(url) {
    var u = String(url).trim();
    var m = /^(rtmps?:\/\/[^/]+(?:\/[^/?]+)*)\/([^/?][^/]*(?:\?.*)?)$/i.exec(u);
    if (m && /^rtmps?:\/\/[^/]+\/[^/]+/i.test(m[1])) return { rtmp_url: m[1], stream_key: m[2] };
    return { rtmp_url: u, stream_key: "" };
  }

  function walk(obj, visit, depth) {
    if (depth > 8 || obj === null || typeof obj !== "object") return;
    Object.keys(obj).forEach(function (k) {
      var v = obj[k];
      if (typeof v === "string") visit(k, v);
      else walk(v, visit, depth + 1);
    });
  }

  function extractRtmp(text) {
    if (!text || text.indexOf("rtmp") === -1) return null;
    var url = "";
    var key = "";
    try {
      var data = JSON.parse(text);
      walk(data, function (k, v) {
        if (/^rtmps?:\/\//i.test(v) && !url) url = v;
        else if (/(stream[_-]?key|streamkey|stream[_-]?name|push[_-]?key)/i.test(k) && v && !key) key = v;
      }, 0);
    } catch (e) {
      /* không phải JSON -> dùng regex */
    }
    if (!url) {
      var m = /rtmps?:\/\/[^\s"'\\<>]+/i.exec(String(text).replace(/\\\//g, "/"));
      if (m) url = m[0];
    }
    if (!url) return null;
    if (key) return { rtmp_url: url.replace(/\/+$/, ""), stream_key: key };
    var sp = splitRtmp(url);
    return sp.stream_key ? sp : { rtmp_url: sp.rtmp_url, stream_key: "" };
  }

  /* ---------------------------------------------------------------- selectors */
  function esc(c) {
    return typeof CSS !== "undefined" && CSS.escape ? CSS.escape(c) : c;
  }
  function goodClasses(n) {
    var list = n.classList ? Array.prototype.slice.call(n.classList) : [];
    return list.filter(function (c) { return IDENT_RE.test(c) && c.length < 40; });
  }
  function classKey(n) {
    return n.classList ? Array.prototype.slice.call(n.classList).join(" ") : "";
  }
  function sameKind(a, b) {
    return a.tagName === b.tagName && classKey(a) === classKey(b);
  }
  function simpleSel(n) {
    if (n.id && IDENT_RE.test(n.id)) return "#" + esc(n.id);
    var cls = goodClasses(n);
    return cls.length ? n.tagName.toLowerCase() + cls.map(function (c) { return "." + esc(c); }).join("") : "";
  }

  /** Từ 1 phần tử người dùng bấm -> selector của "dòng lặp lại" (>=3 anh em cùng loại). */
  function deriveRowSelector(el) {
    var n = el;
    var depth = 0;
    while (n && n.parentElement && depth++ < 8) {
      var sibs = Array.prototype.slice.call(n.parentElement.children).filter(function (s) { return sameKind(s, n); });
      if (sibs.length >= 3) {
        var own = simpleSel(n);
        if (own && !/^#/.test(own)) return own;
        var parent = simpleSel(n.parentElement);
        return parent ? parent + " > " + n.tagName.toLowerCase() : null;
      }
      n = n.parentElement;
    }
    return null;
  }

  /** Selector cho 1 phần tử duy nhất (ô chat, nút gửi, nút ghim). */
  function deriveUniqueSelector(el) {
    if (!el || !el.tagName) return null;
    var tag = el.tagName.toLowerCase();
    if (el.id && IDENT_RE.test(el.id)) return "#" + esc(el.id);
    var attrs = ["placeholder", "aria-label", "name", "data-testid"];
    for (var i = 0; i < attrs.length; i++) {
      var v = el.getAttribute ? el.getAttribute(attrs[i]) : null;
      if (v && v.length < 80 && v.indexOf('"') === -1) return tag + "[" + attrs[i] + '="' + v + '"]';
    }
    var s = simpleSel(el);
    return s || null;
  }

  function leadingNumber(text) {
    var m = /^\s*(?:#|mã\s*|no\.?\s*)?0*(\d{1,3})\b/i.exec(String(text || ""));
    return m ? parseInt(m[1], 10) : null;
  }

  var api = {
    PIN_RE: PIN_RE,
    SEND_RE: SEND_RE,
    CHAT_HINT_RE: CHAT_HINT_RE,
    cleanName: cleanName,
    parseRowParts: parseRowParts,
    parseRow: parseRow,
    extractRtmp: extractRtmp,
    splitRtmp: splitRtmp,
    deriveRowSelector: deriveRowSelector,
    deriveUniqueSelector: deriveUniqueSelector,
    leadingNumber: leadingNumber
  };
  root.BystreamCore = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
