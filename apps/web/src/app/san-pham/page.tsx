"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  Pin,
  Plus,
  RefreshCw,
  Ruler,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api, formatVnd, mediaFileUrl } from "@/lib/api";
import { getRegionPreset } from "@/lib/regions";
import type {
  LiveStreamChannel,
  MediaAssetItem,
  ProductItem,
  ProductVariant,
  ShopConnection,
  SizeRuleRow,
} from "@/lib/types";

export default function SanPhamPage() {
  const [shops, setShops] = useState<ShopConnection[]>([]);
  const [streams, setStreams] = useState<LiveStreamChannel[]>([]);
  const [products, setProducts] = useState<ProductItem[]>([]);
  const [media, setMedia] = useState<MediaAssetItem[]>([]);
  const [shopId, setShopId] = useState("");
  const [streamId, setStreamId] = useState("");
  const [query, setQuery] = useState("");
  const [expandedScripts, setExpandedScripts] = useState<Record<string, boolean>>({});
  const [modalOpen, setModalOpen] = useState(false);
  const [editingProd, setEditingProd] = useState<ProductItem | null>(null);
  const [toast, setToast] = useState("");

  // Modal Form state
  const [fName, setFName] = useState("");
  const [fPin, setFPin] = useState(1);
  const [fPrice, setFPrice] = useState(299000);
  const [fOrig, setFOrig] = useState(450000);
  const [fAliases, setFAliases] = useState("");
  const [fImg, setFImg] = useState("");
  const [fVariants, setFVariants] = useState<ProductVariant[]>([{ color: "Đen", size: "L", stock: 10 }]);
  const [fSizeRules, setFSizeRules] = useState<SizeRuleRow[]>([]);

  const loadAll = useCallback(async () => {
    const [sh, st, pr, lib] = await Promise.all([api.listShops(), api.listStreams(), api.listProducts(), api.listMedia()]);
    setShops(sh);
    setStreams(st);
    setProducts(pr);
    setMedia(lib);
    if (!shopId && sh[0]) setShopId(sh[0].id);
    if (!streamId && st[0]) setStreamId(st[0].id);
  }, [shopId, streamId]);

  useEffect(() => {
    loadAll().catch(() => {});
  }, [loadAll]);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(""), 3500);
  };

  const openEditor = (p: ProductItem | null) => {
    setEditingProd(p);
    if (p) {
      setFName(p.name);
      setFPin(p.pin_index);
      setFPrice(p.price_vnd);
      setFOrig(p.original_price_vnd ?? p.price_vnd);
      setFAliases(p.aliases.join(", "));
      setFImg(p.image_path);
      setFVariants(p.variants.length ? p.variants : [{ color: "Mặc định", size: "Freesize", stock: 10 }]);
      setFSizeRules(p.size_rules);
    } else {
      const nextPin = products.length > 0 ? Math.max(...products.map((x) => x.pin_index)) + 1 : 1;
      setFName("");
      setFPin(nextPin);
      setFPrice(299000);
      setFOrig(399000);
      setFAliases("");
      setFImg(media.find((m) => m.kind === "image")?.path ?? "");
      setFVariants([{ color: "Đen", size: "L", stock: 15 }, { color: "Trắng", size: "XL", stock: 8 }]);
      setFSizeRules([
        { size: "M", height_min: 158, height_max: 166, weight_min: 48, weight_max: 59 },
        { size: "L", height_min: 165, height_max: 174, weight_min: 60, weight_max: 68 },
      ]);
    }
    setModalOpen(true);
  };

  useEffect(() => {
    if (!modalOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setModalOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [modalOpen]);

  const handleSaveProduct = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!fName.trim() || !shopId) return;
    const body = {
      shop_id: editingProd?.shop_id ?? shopId,
      pin_index: fPin,
      sku_code: editingProd?.sku_code || `SKU-${String(fPin).padStart(2, "0")}`,
      name: fName.trim(),
      price_vnd: Number(fPrice) || 0,
      original_price_vnd: fOrig > fPrice ? Number(fOrig) : null,
      aliases: fAliases.split(",").map((x) => x.trim()).filter(Boolean),
      image_path: fImg,
      variants: fVariants,
      size_rules: fSizeRules,
    };
    if (editingProd) {
      await api.updateProduct(editingProd.id, body);
      showToast(`Đã cập nhật MÃ ${String(fPin).padStart(2, "0")}!`);
    } else {
      await api.createProduct(body);
      showToast(`Đã thêm sản phẩm MÃ ${String(fPin).padStart(2, "0")} vào giỏ hàng!`);
    }
    setModalOpen(false);
    await loadAll();
  };

  const activeStream = streams.find((s) => s.id === streamId) ?? streams[0];
  const modalRegion = shops.find((s) => s.id === (editingProd?.shop_id ?? shopId))?.region ?? "VN";
  const modalPreset = getRegionPreset(modalRegion);
  const filtered = products
    .filter((p) => !shopId || p.shop_id === shopId)
    .filter((p) => !query.trim() || p.name.toLowerCase().includes(query.toLowerCase()) || p.sku_code.toLowerCase().includes(query.toLowerCase()));

  const imageLibrary = media.filter((m) => m.kind === "image");

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-bold tracking-tight text-[#141413]">AI Product Engine — Sản phẩm & Giỏ hàng</h1>
          <p className="text-[13px] text-[#57534E]">
            Thêm/xoá hoặc sửa tồn kho biến thể ngay cả khi đang phát sóng, ghim nhanh lên Live và quản lý bảng Size tự động.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => loadAll().then(() => showToast("Đã đồng bộ giỏ hàng thông minh!"))}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[#D6D3CD] bg-white px-3.5 py-2 text-[12.5px] font-semibold text-[#44403C] hover:bg-[#F5F5F4]"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Đồng bộ thông minh
          </button>
          <button
            type="button"
            onClick={() => openEditor(null)}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[#E0141B] px-4 py-2 text-[13px] font-bold text-white shadow-sm hover:bg-[#C21117]"
          >
            <Plus className="h-4 w-4" />
            Thêm sản phẩm
          </button>
        </div>
      </div>

      {toast && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-[13px] font-medium text-emerald-800">{toast}</div>
      )}

      {/* Filter Bar */}
      <div className="grid gap-3 rounded-2xl border border-[#E5E5E0] bg-white p-3.5 sm:grid-cols-12">
        <div className="relative sm:col-span-5">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[#78716C]" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Tìm tên sản phẩm, mã SKU..."
            className="w-full rounded-xl border border-[#D6D3CD] py-1.5 pl-9 pr-3 text-[13px]"
          />
        </div>
        <select
          value={shopId}
          onChange={(e) => setShopId(e.target.value)}
          className="rounded-xl border border-[#D6D3CD] bg-white px-3 py-1.5 text-[13px] font-semibold sm:col-span-3"
        >
          <option value="">Tất cả gian hàng ({shops.length})</option>
          {shops.map((s) => (
            <option key={s.id} value={s.id}>
              {s.shop_name}
            </option>
          ))}
        </select>
        <select
          value={activeStream?.id ?? ""}
          onChange={(e) => setStreamId(e.target.value)}
          className="rounded-xl border border-[#D6D3CD] bg-white px-3 py-1.5 text-[13px] font-semibold sm:col-span-4"
        >
          {streams.map((st) => (
            <option key={st.id} value={st.id}>
              Ghim cho luồng: {st.name}
            </option>
          ))}
        </select>
      </div>

      {/* Product Grid */}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {filtered.map((p) => {
          const pRegion = shops.find((s) => s.id === p.shop_id)?.region ?? "VN";
          const isPinned = activeStream?.active_pinned_product_id === p.id || p.pinned;
          const scriptsOpen = !!expandedScripts[p.id];
          const soldOutCount = p.variants.filter((v) => v.stock === 0).length;

          return (
            <div
              key={p.id}
              className={`flex flex-col justify-between rounded-2xl border bg-white p-4 transition ${
                isPinned ? "border-[#E0141B] ring-1 ring-[#E0141B]/25" : "border-[#E5E5E0]"
              }`}
            >
              <div>
                <div className="flex gap-3">
                  <div className="h-20 w-20 shrink-0 overflow-hidden rounded-xl border border-[#E5E5E0] bg-[#FAF9F7]">
                    {p.image_path ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={mediaFileUrl(p.image_path)} alt={p.name} className="h-full w-full object-cover" />
                    ) : (
                      <div className="font-mono-num flex h-full w-full items-center justify-center text-sm font-bold text-[#78716C]">
                        #{p.pin_index}
                      </div>
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono-num rounded bg-[#FEF2F2] px-2 py-0.5 text-[11px] font-bold text-[#E0141B]">
                        MÃ {String(p.pin_index).padStart(2, "0")}
                      </span>
                      <span className="font-mono-num text-[11px] text-[#78716C]">{p.sku_code}</span>
                    </div>
                    <h2 className="mt-1 line-clamp-2 text-[14px] font-bold leading-snug text-[#141413]">{p.name}</h2>
                    <div className="mt-1 flex items-baseline gap-2">
                      <span className="font-mono-num text-[16px] font-bold text-[#E0141B]">{formatVnd(p.price_vnd, pRegion)}</span>
                      {p.original_price_vnd && (
                        <span className="font-mono-num text-[12px] text-[#78716C] line-through">
                          {formatVnd(p.original_price_vnd, pRegion)}
                        </span>
                      )}
                    </div>
                  </div>
                </div>

                {/* Variants & Stock */}
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {p.variants.map((v, idx) => (
                    <span
                      key={idx}
                      className={`rounded-lg px-2 py-0.5 text-[11px] font-semibold ${
                        v.stock === 0
                          ? "border border-red-200 bg-red-50 text-red-700"
                          : "border border-[#E5E5E0] bg-[#FAF9F7] text-[#44403C]"
                      }`}
                    >
                      {v.color} {v.size}: {v.stock === 0 ? "Hết" : v.stock}
                    </span>
                  ))}
                  {soldOutCount > 0 && (
                    <span className="rounded-lg bg-amber-50 px-2 py-0.5 text-[10.5px] font-semibold text-amber-800">
                      AI tự gợi ý màu thay thế
                    </span>
                  )}
                </div>

                {p.size_rules.length > 0 && (
                  <div className="mt-2.5 flex items-center gap-1.5 text-[11.5px] font-medium text-[#57534E]">
                    <Ruler className="h-3.5 w-3.5 text-emerald-600" />
                    Đã cài {p.size_rules.length} mức Size ({p.size_rules.map((r) => r.size).join(", ")})
                  </div>
                )}

                {scriptsOpen && p.scripts.length > 0 && (
                  <div className="mt-3 space-y-1.5 rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-2.5 text-[11.5px]">
                    <div className="font-bold text-[#141413]">5 biến thể kịch bản sạch từ cấm:</div>
                    {p.scripts.map((sc, i) => (
                      <div key={i} className="rounded-lg bg-white p-2 text-[#44403C] ring-1 ring-[#E5E5E0]">
                        <span className="font-bold text-[#E0141B]">KB {i + 1}:</span> {sc}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[#F0EFEA] pt-3">
                <button
                  type="button"
                  onClick={async () => {
                    if (!activeStream) return;
                    const updated = await api.pinProduct(activeStream.id, p.id);
                    setStreams((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
                    await loadAll();
                    showToast(`Đã ghim MÃ ${String(p.pin_index).padStart(2, "0")} lên '${activeStream.name}'!`);
                  }}
                  className={`inline-flex cursor-pointer items-center gap-1.5 rounded-xl px-3 py-1.5 text-[12px] font-bold transition ${
                    isPinned
                      ? "bg-[#E0141B] text-white shadow-sm"
                      : "border border-[#FECACA] bg-[#FEF2F2] text-[#E0141B] hover:bg-[#FEE2E2]"
                  }`}
                >
                  <Pin className="h-3.5 w-3.5" />
                  {isPinned ? "Đã ghim Live" : "Ghim lên Live"}
                </button>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={async () => {
                      await api.generateScripts(p.id);
                      await loadAll();
                      setExpandedScripts((e) => ({ ...e, [p.id]: true }));
                      showToast("Đã sinh lại 5 kịch bản bán hàng sạch từ cấm!");
                    }}
                    title="Sinh 5 kịch bản"
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#E5E5E0] bg-white px-2 py-1 text-[11.5px] font-semibold text-[#44403C] hover:bg-[#F5F5F4]"
                  >
                    <Sparkles className="h-3.5 w-3.5 text-amber-500" />5 KB
                  </button>
                  <button
                    type="button"
                    onClick={() => setExpandedScripts((e) => ({ ...e, [p.id]: !e[p.id] }))}
                    className="inline-flex cursor-pointer items-center rounded-lg border border-[#E5E5E0] p-1 text-[#57534E] hover:bg-[#F5F5F4]"
                    aria-label="Xem kịch bản"
                  >
                    {scriptsOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                  </button>
                  <button
                    type="button"
                    onClick={() => openEditor(p)}
                    className="cursor-pointer rounded-lg border border-[#E5E5E0] bg-white px-2.5 py-1 text-[11.5px] font-semibold hover:bg-[#F5F5F4]"
                  >
                    Sửa & Size
                  </button>
                  <button
                    type="button"
                    aria-label={`Xoá ${p.name}`}
                    onClick={async () => {
                      await api.deleteProduct(p.id);
                      await loadAll();
                    }}
                    className="cursor-pointer rounded-lg p-1 text-[#78716C] hover:bg-red-50 hover:text-red-600"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Add/Edit Product + Size Chart Modal */}
      {modalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[1px]"
        >
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-[#E5E5E0] bg-white p-6 shadow-2xl">
            <div className="flex items-center justify-between border-b border-[#E5E5E0] pb-3">
              <h2 className="text-[17px] font-bold">{editingProd ? "Sửa sản phẩm & Bảng Size" : "Thêm sản phẩm vào Giỏ hàng"}</h2>
              <button type="button" onClick={() => setModalOpen(false)} className="cursor-pointer rounded-lg p-1 hover:bg-[#F5F5F4]">
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleSaveProduct} className="mt-4 space-y-4">
              <div className="grid gap-3 sm:grid-cols-12">
                <label className="text-[12px] font-semibold sm:col-span-2">
                  Mã ghim #
                  <input
                    type="number"
                    min={1}
                    value={fPin}
                    onChange={(e) => setFPin(Number(e.target.value) || 1)}
                    className="font-mono-num mt-1 w-full rounded-xl border border-[#D6D3CD] px-2.5 py-2 text-[13px]"
                  />
                </label>
                <label className="text-[12px] font-semibold sm:col-span-6">
                  Tên sản phẩm
                  <input
                    value={fName}
                    onChange={(e) => setFName(e.target.value)}
                    required
                    className="mt-1 w-full rounded-xl border border-[#D6D3CD] px-3 py-2 text-[13px]"
                    placeholder="VD: Áo Khoác Nỉ Unisex"
                  />
                </label>
                <label className="text-[12px] font-semibold sm:col-span-4">
                  Ảnh đại diện
                  <select
                    value={fImg}
                    onChange={(e) => setFImg(e.target.value)}
                    className="mt-1 w-full rounded-xl border border-[#D6D3CD] bg-white px-2.5 py-2 text-[12px]"
                  >
                    <option value="">Tự động chữ cái</option>
                    {imageLibrary.map((im) => (
                      <option key={im.path} value={im.path}>
                        {im.name}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <label className="text-[12px] font-semibold">
                  Giá Live ({modalPreset.currency})
                  <input
                    type="number"
                    step="any"
                    value={fPrice}
                    onChange={(e) => setFPrice(Number(e.target.value) || 0)}
                    className="font-mono-num mt-1 w-full rounded-xl border border-[#D6D3CD] px-3 py-1.5 text-[13px]"
                  />
                </label>
                <label className="text-[12px] font-semibold">
                  Giá gốc (tuỳ chọn)
                  <input
                    type="number"
                    step="any"
                    value={fOrig}
                    onChange={(e) => setFOrig(Number(e.target.value) || 0)}
                    className="font-mono-num mt-1 w-full rounded-xl border border-[#D6D3CD] px-3 py-1.5 text-[13px]"
                  />
                </label>
                <label className="text-[12px] font-semibold">
                  Từ khoá nhận diện
                  <input
                    value={fAliases}
                    onChange={(e) => setFAliases(e.target.value)}
                    placeholder="vd: ao khoac, ma 4"
                    className="mt-1 w-full rounded-xl border border-[#D6D3CD] px-3 py-1.5 text-[13px]"
                  />
                </label>
              </div>

              {/* Variants */}
              <div className="rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-[12px] font-bold">Biến thể Màu / Size / Tồn kho</span>
                  <button
                    type="button"
                    onClick={() => setFVariants((v) => [...v, { color: "Đen", size: "M", stock: 10 }])}
                    className="cursor-pointer rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1 text-[11px] font-bold"
                  >
                    + Thêm biến thể
                  </button>
                </div>
                <div className="space-y-1.5">
                  {fVariants.map((v, i) => (
                    <div key={i} className="grid grid-cols-12 gap-2">
                      <input
                        value={v.color}
                        onChange={(e) =>
                          setFVariants((arr) => arr.map((x, idx) => (idx === i ? { ...x, color: e.target.value } : x)))
                        }
                        placeholder="Màu"
                        className="col-span-5 rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1 text-[12px]"
                      />
                      <input
                        value={v.size}
                        onChange={(e) =>
                          setFVariants((arr) => arr.map((x, idx) => (idx === i ? { ...x, size: e.target.value } : x)))
                        }
                        placeholder="Size"
                        className="col-span-3 rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1 text-[12px]"
                      />
                      <input
                        type="number"
                        value={v.stock}
                        onChange={(e) =>
                          setFVariants((arr) =>
                            arr.map((x, idx) => (idx === i ? { ...x, stock: Number(e.target.value) || 0 } : x)),
                          )
                        }
                        placeholder="Tồn"
                        className="font-mono-num col-span-3 rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1 text-[12px]"
                      />
                      <button
                        type="button"
                        onClick={() => setFVariants((arr) => arr.filter((_, idx) => idx !== i))}
                        className="col-span-1 cursor-pointer text-center text-[#78716C] hover:text-red-600"
                      >
                        <Trash2 className="mx-auto h-4 w-4" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              {/* Size Rules */}
              <div className="rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-[12px] font-bold">Bảng quy đổi Size (Chiều cao cm / Cân nặng kg)</span>
                  <button
                    type="button"
                    onClick={() =>
                      setFSizeRules((r) => [...r, { size: "XL", height_min: 170, height_max: 178, weight_min: 68, weight_max: 76 }])
                    }
                    className="cursor-pointer rounded-lg border border-[#D6D3CD] bg-white px-2.5 py-1 text-[11px] font-bold"
                  >
                    + Thêm Size
                  </button>
                </div>
                <div className="space-y-1.5">
                  {fSizeRules.map((r, i) => (
                    <div key={i} className="grid grid-cols-12 gap-1.5 text-[12px]">
                      <input
                        value={r.size}
                        onChange={(e) => setFSizeRules((arr) => arr.map((x, idx) => (idx === i ? { ...x, size: e.target.value } : x)))}
                        className="col-span-3 rounded-lg border border-[#D6D3CD] bg-white px-2 py-1 font-bold"
                        placeholder="Size"
                      />
                      <input
                        type="number"
                        value={r.height_min}
                        onChange={(e) => setFSizeRules((arr) => arr.map((x, idx) => (idx === i ? { ...x, height_min: Number(e.target.value) } : x)))}
                        className="font-mono-num col-span-2 rounded-lg border border-[#D6D3CD] bg-white px-2 py-1"
                        title="Cao từ (cm)"
                      />
                      <input
                        type="number"
                        value={r.height_max}
                        onChange={(e) => setFSizeRules((arr) => arr.map((x, idx) => (idx === i ? { ...x, height_max: Number(e.target.value) } : x)))}
                        className="font-mono-num col-span-2 rounded-lg border border-[#D6D3CD] bg-white px-2 py-1"
                        title="Cao đến (cm)"
                      />
                      <input
                        type="number"
                        value={r.weight_min}
                        onChange={(e) => setFSizeRules((arr) => arr.map((x, idx) => (idx === i ? { ...x, weight_min: Number(e.target.value) } : x)))}
                        className="font-mono-num col-span-2 rounded-lg border border-[#D6D3CD] bg-white px-2 py-1"
                        title="Nặng từ (kg)"
                      />
                      <input
                        type="number"
                        value={r.weight_max}
                        onChange={(e) => setFSizeRules((arr) => arr.map((x, idx) => (idx === i ? { ...x, weight_max: Number(e.target.value) } : x)))}
                        className="font-mono-num col-span-2 rounded-lg border border-[#D6D3CD] bg-white px-2 py-1"
                        title="Nặng đến (kg)"
                      />
                      <button
                        type="button"
                        onClick={() => setFSizeRules((arr) => arr.filter((_, idx) => idx !== i))}
                        className="col-span-1 cursor-pointer text-[#78716C] hover:text-red-600"
                      >
                        <Trash2 className="mx-auto h-4 w-4" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              <div className="flex justify-end gap-2 border-t border-[#E5E5E0] pt-3">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="cursor-pointer rounded-xl border border-[#D6D3CD] bg-white px-4 py-2 text-[13px] font-semibold"
                >
                  Huỷ
                </button>
                <button type="submit" className="cursor-pointer rounded-xl bg-[#E0141B] px-5 py-2 text-[13px] font-bold text-white">
                  Lưu Sản phẩm
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
