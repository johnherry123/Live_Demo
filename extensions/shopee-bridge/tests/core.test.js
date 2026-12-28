"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const Core = require("../core.js");

/* ---- helpers tạo DOM giả tối thiểu ---- */
function el(tag, classes, children, text, id) {
  const node = {
    tagName: tag.toUpperCase(), classList: classes || [], children: [], parentElement: null,
    textContent: text || "", id: id || "", getAttribute: () => null
  };
  (children || []).forEach((c) => { c.parentElement = node; node.children.push(c); });
  if (children && children.length) node.textContent = children.map((c) => c.textContent).join(" ");
  return node;
}

test("parseRow: tên + nội dung ở 2 phần tử con", () => {
  const row = el("div", ["cmt"], [el("span", ["n"], [], "Tuấn Anh:"), el("span", ["t"], [], "1m75 72kg mặc mã 3 màu đen")]);
  assert.deepEqual(Core.parseRow(row), { username: "Tuấn Anh", content: "1m75 72kg mặc mã 3 màu đen" });
});

test("parseRow: bọc 1 lớp div rồi mới tới tên/nội dung", () => {
  const inner = el("div", [], [el("b", [], [], "linh_chi"), el("span", [], [], "shop ơi có freeship không")]);
  const row = el("li", ["row"], [inner]);
  assert.deepEqual(Core.parseRow(row), { username: "linh_chi", content: "shop ơi có freeship không" });
});

test("parseRow: văn bản phẳng dạng 'tên: nội dung'", () => {
  const row = el("div", ["r"], [], "ngoc_mai: serum bao nhiêu vậy shop");
  assert.deepEqual(Core.parseRow(row), { username: "ngoc_mai", content: "serum bao nhiêu vậy shop" });
});

test("parseRow: bỏ qua dòng rỗng / không tách được", () => {
  assert.equal(Core.parseRow(el("div", [], [], "")), null);
  assert.equal(Core.parseRow(el("div", [], [], "chỉ có một cụm chữ")), null);
});

test("extractRtmp: JSON có url + key riêng", () => {
  const txt = JSON.stringify({ data: { push_url: "rtmp://live-push.shopee.sg/live", stream_key: "sg123?token=abc" } });
  assert.deepEqual(Core.extractRtmp(txt), { rtmp_url: "rtmp://live-push.shopee.sg/live", stream_key: "sg123?token=abc" });
});

test("extractRtmp: url đầy đủ có key nằm cuối -> tự tách", () => {
  assert.deepEqual(Core.extractRtmp('{"x":"rtmp:\\/\\/push.example.com\\/live\\/KEY999?txSecret=zz"}'), {
    rtmp_url: "rtmp://push.example.com/live", stream_key: "KEY999?txSecret=zz"
  });
});

test("extractRtmp: không có rtmp -> null; chỉ có server -> key rỗng", () => {
  assert.equal(Core.extractRtmp('{"a":1}'), null);
  assert.deepEqual(Core.extractRtmp("rtmp://push.example.com/live"), { rtmp_url: "rtmp://push.example.com/live", stream_key: "" });
});

test("deriveRowSelector: lấy class của dòng lặp lại", () => {
  const rows = [1, 2, 3, 4].map((i) => el("div", ["chat-item"], [el("span", ["u"], [], "u" + i), el("span", ["t"], [], "hi")]));
  const list = el("div", ["list"], rows);
  const clickedSpan = rows[1].children[1];
  assert.equal(Core.deriveRowSelector(clickedSpan), "div.chat-item");
});

test("deriveRowSelector: <3 dòng -> null (cần thêm bình luận để học)", () => {
  const rows = [1, 2].map(() => el("div", ["chat-item"], [el("span", [], [], "x")]));
  el("div", ["list"], rows);
  assert.equal(Core.deriveRowSelector(rows[0].children[0]), null);
});

test("deriveUniqueSelector: ưu tiên id, rồi placeholder", () => {
  assert.equal(Core.deriveUniqueSelector(el("textarea", [], [], "", "chatBox")), "#chatBox");
  const ta = el("textarea", []);
  ta.getAttribute = (a) => (a === "placeholder" ? "Nói gì đó..." : null);
  assert.equal(Core.deriveUniqueSelector(ta), 'textarea[placeholder="Nói gì đó..."]');
});

test("nhận diện nhãn Ghim đa ngôn ngữ & số thứ tự sản phẩm", () => {
  ["Ghim", "Pin", "Sematkan", "ปักหมุด", "Fixar", "置頂"].forEach((t) => assert.ok(Core.PIN_RE.test(t), t));
  assert.ok(!Core.PIN_RE.test("Xoá"));
  assert.equal(Core.leadingNumber("03 Áo thun"), 3);
  assert.equal(Core.leadingNumber("#12 Serum"), 12);
  assert.equal(Core.leadingNumber("Áo thun 3"), null);
});
