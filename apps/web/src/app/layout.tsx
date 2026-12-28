import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { AppShell } from "@/components/AppShell";

const inter = Inter({ subsets: ["latin", "vietnamese"], variable: "--font-inter" });
const mono = JetBrains_Mono({ subsets: ["latin", "vietnamese"], variable: "--font-mono" });

export const metadata: Metadata = {
  title: "ByStream Center — Trung tâm Điều phối Livestream AI 24/7",
  description: "Nền tảng Web + Server FFmpeg phát Livestream 24/7, Máy cắt cảnh, Video Reply AI & Đồng bộ đa sàn Shopee, TikTok, Facebook, YouTube.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="vi" className={`${inter.variable} ${mono.variable}`}>
      <body className="min-h-screen bg-[#F6F6F5] text-[#141413]">
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
