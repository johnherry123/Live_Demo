export interface RegionPreset {
  code: string;
  label: string;
  shortLabel: string;
  currency: string;
  symbol: string;
  decimals: number;
  tzLabel: string;
  shopeePortalUrl: string;
  defaultVoice: string;
}

export const SHOPEE_REGIONS: RegionPreset[] = [
  {
    code: "VN",
    label: "Việt Nam (Shopee VN)",
    shortLabel: "VN • VND",
    currency: "VND",
    symbol: "đ",
    decimals: 0,
    tzLabel: "UTC+7",
    shopeePortalUrl: "https://live.shopee.vn",
    defaultVoice: "vi-VN-HoaiMyNeural",
  },
  {
    code: "SG",
    label: "Singapore (Shopee SG)",
    shortLabel: "SG • SGD",
    currency: "SGD",
    symbol: "S$",
    decimals: 2,
    tzLabel: "UTC+8",
    shopeePortalUrl: "https://live.shopee.sg",
    defaultVoice: "en-SG-LunaNeural",
  },
  {
    code: "MY",
    label: "Malaysia (Shopee MY)",
    shortLabel: "MY • MYR",
    currency: "MYR",
    symbol: "RM",
    decimals: 2,
    tzLabel: "UTC+8",
    shopeePortalUrl: "https://live.shopee.com.my",
    defaultVoice: "ms-MY-YasminNeural",
  },
  {
    code: "TH",
    label: "Thailand (Shopee TH)",
    shortLabel: "TH • THB",
    currency: "THB",
    symbol: "฿",
    decimals: 0,
    tzLabel: "UTC+7",
    shopeePortalUrl: "https://live.shopee.co.th",
    defaultVoice: "th-TH-PremwadeeNeural",
  },
  {
    code: "ID",
    label: "Indonesia (Shopee ID)",
    shortLabel: "ID • IDR",
    currency: "IDR",
    symbol: "Rp",
    decimals: 0,
    tzLabel: "UTC+7",
    shopeePortalUrl: "https://live.shopee.co.id",
    defaultVoice: "id-ID-GadisNeural",
  },
  {
    code: "PH",
    label: "Philippines (Shopee PH)",
    shortLabel: "PH • PHP",
    currency: "PHP",
    symbol: "₱",
    decimals: 0,
    tzLabel: "UTC+8",
    shopeePortalUrl: "https://live.shopee.ph",
    defaultVoice: "fil-PH-BlessicaNeural",
  },
  {
    code: "TW",
    label: "Taiwan (Shopee TW)",
    shortLabel: "TW • TWD",
    currency: "TWD",
    symbol: "NT$",
    decimals: 0,
    tzLabel: "UTC+8",
    shopeePortalUrl: "https://live.shopee.tw",
    defaultVoice: "zh-TW-HsiaoChenNeural",
  },
  {
    code: "BR",
    label: "Brazil (Shopee BR)",
    shortLabel: "BR • BRL",
    currency: "BRL",
    symbol: "R$",
    decimals: 2,
    tzLabel: "UTC-3",
    shopeePortalUrl: "https://live.shopee.com.br",
    defaultVoice: "pt-BR-FranciscaNeural",
  },
  {
    code: "GLOBAL",
    label: "Global / Custom (USD)",
    shortLabel: "Global • USD",
    currency: "USD",
    symbol: "$",
    decimals: 2,
    tzLabel: "UTC+0",
    shopeePortalUrl: "",
    defaultVoice: "en-US-JennyNeural",
  },
];

export const VOICE_OPTIONS = [
  { id: "vi-VN-HoaiMyNeural", label: "Tiếng Việt — Hoài My (Nữ)", region: "VN" },
  { id: "vi-VN-NamMinhNeural", label: "Tiếng Việt — Nam Minh (Nam)", region: "VN" },
  { id: "en-SG-LunaNeural", label: "English (SG) — Luna", region: "SG" },
  { id: "en-SG-WayneNeural", label: "English (SG) — Wayne", region: "SG" },
  { id: "en-US-JennyNeural", label: "English (US) — Jenny", region: "GLOBAL" },
  { id: "ms-MY-YasminNeural", label: "Bahasa Melayu (MY) — Yasmin", region: "MY" },
  { id: "th-TH-PremwadeeNeural", label: "ภาษาไทย (TH) — Premwadee", region: "TH" },
  { id: "id-ID-GadisNeural", label: "Bahasa Indonesia (ID) — Gadis", region: "ID" },
  { id: "fil-PH-BlessicaNeural", label: "Filipino / Tagalog (PH) — Blessica", region: "PH" },
  { id: "zh-TW-HsiaoChenNeural", label: "繁體中文 (TW) — HsiaoChen", region: "TW" },
  { id: "pt-BR-FranciscaNeural", label: "Português (BR) — Francisca", region: "BR" },
];

export function getRegionPreset(code?: string | null): RegionPreset {
  const k = (code || "VN").trim().toUpperCase();
  return SHOPEE_REGIONS.find((r) => r.code === k) ?? SHOPEE_REGIONS[0];
}

export function formatMoney(amount: number, region?: string | null): string {
  const r = getRegionPreset(region);
  if (r.code === "VN") return `${Math.round(amount).toLocaleString("vi-VN")}đ`;
  if (r.code === "ID") return `Rp${Math.round(amount).toLocaleString("id-ID")}`;
  if (r.decimals === 0) return `${r.symbol}${Math.round(amount).toLocaleString("en-US")}`;
  return `${r.symbol}${amount.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}
