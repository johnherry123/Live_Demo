/* Chạy trong MAIN world của trang Shopee: nghe phản hồi fetch/XHR để tự bắt RTMP URL + Stream Key. */
(function () {
  "use strict";
  var Core = globalThis.BystreamCore;
  if (!Core || window.__bystreamHookInstalled) return;
  window.__bystreamHookInstalled = true;
  var MAX_LEN = 2 * 1024 * 1024;
  var lastSig = "";

  function inspect(text, url) {
    try {
      if (!text || text.length > MAX_LEN || text.indexOf("rtmp") === -1) return;
      var found = Core.extractRtmp(text);
      if (!found) return;
      var sig = found.rtmp_url + "|" + found.stream_key;
      if (sig === lastSig) return;
      lastSig = sig;
      window.postMessage({ source: "bystream-hook", type: "rtmp", data: found, from: String(url || "").slice(0, 200) }, "*");
    } catch (e) {
      /* không bao giờ làm hỏng trang */
    }
  }

  var origFetch = window.fetch;
  if (typeof origFetch === "function") {
    window.fetch = function () {
      var args = arguments;
      var p = origFetch.apply(this, args);
      try {
        p.then(function (res) {
          try {
            res.clone().text().then(function (t) { inspect(t, res.url); }).catch(function () {});
          } catch (e) {}
        }).catch(function () {});
      } catch (e) {}
      return p;
    };
  }

  var origOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url) {
    try {
      this.__bsUrl = url;
      this.addEventListener("load", function () {
        try {
          var t = this.responseType === "" || this.responseType === "text" ? this.responseText : "";
          inspect(t, this.__bsUrl);
        } catch (e) {}
      });
    } catch (e) {}
    return origOpen.apply(this, arguments);
  };
})();
