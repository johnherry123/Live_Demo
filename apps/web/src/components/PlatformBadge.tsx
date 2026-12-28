"use client";

import React from "react";
import type { PlatformType } from "@/lib/types";

const CONFIG: Record<PlatformType, { label: string; bg: string; text: string; border: string }> = {
  shopee: { label: "Shopee", bg: "bg-[#FFF1EC]", text: "text-[#D9381E]", border: "border-[#FCD3C7]" },
  tiktok: { label: "TikTok", bg: "bg-[#F4F4F5]", text: "text-[#18181B]", border: "border-[#E4E4E7]" },
  facebook: { label: "Facebook", bg: "bg-[#EFF6FF]", text: "text-[#1D4ED8]", border: "border-[#BFDBFE]" },
  youtube: { label: "YouTube", bg: "bg-[#FEF2F2]", text: "text-[#B91C1C]", border: "border-[#FECACA]" },
};

export function PlatformBadge({ platform }: { platform: PlatformType }) {
  const c = CONFIG[platform] ?? CONFIG.shopee;
  return (
    <span className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-semibold ${c.bg} ${c.text} ${c.border}`}>
      <span className="h-1.5 w-1.5 rounded-full bg-current" />
      {c.label}
    </span>
  );
}
