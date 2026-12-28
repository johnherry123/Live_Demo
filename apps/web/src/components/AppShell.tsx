"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Clapperboard,
  Lock,
  LogOut,
  Menu,
  Radio,
  ShoppingBag,
  Store,
  Tv,
  X,
} from "lucide-react";
import { api } from "@/lib/api";

const NAV_ITEMS = [
  { href: "/luong-live", label: "Luồng live", desc: "Lịch & phát 24/7", icon: Tv },
  { href: "/studio", label: "Studio & máy cắt", desc: "Cảnh, Banner, TVC, Video Reply", icon: Clapperboard },
  { href: "/san-pham", label: "Sản phẩm & giỏ hàng", desc: "AI Product Engine & Size", icon: ShoppingBag },
  { href: "/ket-noi", label: "Shop & Đa sàn", desc: "Kết nối, Bình luận, Báo cáo", icon: Store },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [health, setHealth] = useState<{ ok: boolean; streams: number; live_now: number } | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);

  const [authState, setAuthState] = useState<"loading" | "login" | "ready">("loading");
  const [authEnabled, setAuthEnabled] = useState(false);
  const [authUser, setAuthUser] = useState("");
  const [loginUser, setLoginUser] = useState("admin");
  const [loginPass, setLoginPass] = useState("");
  const [loginErr, setLoginErr] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .authStatus()
      .then((res) => {
        if (!active) return;
        setAuthEnabled(res.auth_enabled);
        setAuthUser(res.user);
        setAuthState(res.authenticated ? "ready" : "login");
      })
      .catch(() => {
        if (active) setAuthState("ready");
      });

    const onNeedAuth = () => {
      if (active) {
        setAuthEnabled(true);
        setAuthState("login");
      }
    };
    window.addEventListener("bystream-auth-required", onNeedAuth);
    return () => {
      active = false;
      window.removeEventListener("bystream-auth-required", onNeedAuth);
    };
  }, []);

  useEffect(() => {
    if (authState !== "ready") return;
    let active = true;
    const poll = async () => {
      try {
        const res = await api.health();
        if (active) setHealth(res);
      } catch {
        if (active) setHealth({ ok: false, streams: 0, live_now: 0 });
      }
    };
    poll();
    const timer = setInterval(poll, 5000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [authState]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginBusy(true);
    setLoginErr("");
    try {
      const res = await api.login(loginUser, loginPass);
      setAuthUser(res.user);
      setLoginPass("");
      setAuthState("ready");
    } catch (ex) {
      setLoginErr(ex instanceof Error ? ex.message : "Đăng nhập thất bại");
    } finally {
      setLoginBusy(false);
    }
  };

  if (authState === "loading") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#FAF9F7] text-[13px] font-medium text-[#57534E]">
        Đang kết nối Bystream Center...
      </div>
    );
  }

  if (authState === "login") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#FAF9F7] p-4">
        <div className="w-full max-w-sm rounded-2xl border border-[#E5E5E0] bg-white p-6 shadow-lg">
          <div className="flex items-center gap-3 border-b border-[#F0EFEA] pb-4">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#E0141B] text-white shadow-sm">
              <Lock className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-[17px] font-bold text-[#141413]">Bystream Center</h1>
              <p className="text-[12px] text-[#78716C]">Đăng nhập quản trị Luồng Live 24/7</p>
            </div>
          </div>

          <form onSubmit={handleLogin} className="mt-4 space-y-3.5">
            <label className="block text-[12.5px] font-semibold text-[#44403C]">
              Tên đăng nhập
              <input
                value={loginUser}
                onChange={(e) => setLoginUser(e.target.value)}
                autoComplete="username"
                required
                className="mt-1 w-full rounded-xl border border-[#D6D3CD] px-3 py-2 text-[13px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#E0141B]"
              />
            </label>
            <label className="block text-[12.5px] font-semibold text-[#44403C]">
              Mật khẩu
              <input
                type="password"
                value={loginPass}
                onChange={(e) => setLoginPass(e.target.value)}
                autoComplete="current-password"
                required
                autoFocus
                placeholder="Nhập mật khẩu quản trị..."
                className="mt-1 w-full rounded-xl border border-[#D6D3CD] px-3 py-2 text-[13px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#E0141B]"
              />
            </label>

            {loginErr && (
              <div className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">
                {loginErr}
              </div>
            )}

            <button
              type="submit"
              disabled={loginBusy}
              className="w-full cursor-pointer rounded-xl bg-[#E0141B] py-2.5 text-[13.5px] font-bold text-white shadow-sm hover:bg-[#C21117] disabled:opacity-60"
            >
              {loginBusy ? "Đang xác thực..." : "Đăng nhập"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  const SidebarBody = (
    <div className="flex h-full flex-col justify-between bg-white">
      <div>
        <div className="flex items-center gap-2.5 border-b border-[#E5E5E0] px-4 py-4">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#E0141B] text-white shadow-sm">
            <Radio className="h-5 w-5" />
          </div>
          <div className="min-w-0">
            <div className="truncate text-[14px] font-bold tracking-tight text-[#141413]">Bystream Center</div>
            <div className="truncate text-[11px] font-medium text-[#78716C]">Smart Live Automation 24/7</div>
          </div>
        </div>

        <nav aria-label="Điều hướng chính" className="space-y-1 p-3">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = pathname === item.href || pathname.startsWith(item.href + "/");
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                className={`group flex cursor-pointer items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#E0141B] ${
                  active
                    ? "bg-[#FEF2F2] text-[#E0141B] ring-1 ring-[#FECACA]"
                    : "text-[#44403C] hover:bg-[#F5F5F4] hover:text-[#141413]"
                }`}
              >
                <Icon className={`h-4 w-4 shrink-0 ${active ? "text-[#E0141B]" : "text-[#78716C] group-hover:text-[#141413]"}`} />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[13px] font-semibold leading-tight">{item.label}</div>
                  <div className={`truncate text-[11px] leading-tight ${active ? "text-[#B91C1C]/80" : "text-[#78716C]"}`}>
                    {item.desc}
                  </div>
                </div>
              </Link>
            );
          })}
        </nav>
      </div>

      <div className="space-y-2 border-t border-[#E5E5E0] p-3">
        <div className="rounded-xl border border-[#E5E5E0] bg-[#FAF9F7] p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-[#57534E]">Streaming Server</span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                health?.ok
                  ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                  : "bg-red-50 text-red-700 ring-1 ring-red-200"
              }`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${health?.ok ? "bg-emerald-500" : "bg-red-500"}`} />
              {health?.ok ? "Online 24/7" : "Mất kết nối"}
            </span>
          </div>
          <p className="mt-1.5 text-[11.5px] leading-snug text-[#78716C]">
            Tắt trình duyệt hoặc máy cá nhân, luồng Live trên Server vẫn chạy 24/7.
          </p>
        </div>

        {authEnabled && (
          <button
            type="button"
            onClick={async () => {
              await api.logout().catch(() => {});
              setAuthState("login");
            }}
            className="flex w-full cursor-pointer items-center justify-between rounded-xl border border-[#E5E5E0] bg-white px-3 py-2 text-[12px] font-semibold text-[#57534E] hover:bg-[#F5F5F4] hover:text-[#141413]"
          >
            <span>Đăng nhập: {authUser || "admin"}</span>
            <span className="inline-flex items-center gap-1 text-[#E0141B]">
              <LogOut className="h-3.5 w-3.5" />
              Thoát
            </span>
          </button>
        )}
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen flex-col lg:flex-row">
      {/* Mobile Header */}
      <header className="sticky top-0 z-30 flex items-center justify-between border-b border-[#E5E5E0] bg-white px-4 py-2.5 lg:hidden">
        <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#E0141B] text-white">
            <Radio className="h-4 w-4" />
          </div>
          <span className="text-[14px] font-bold">Bystream Center</span>
        </div>
        <div className="flex items-center gap-2">
          {health && (
            <span className="font-mono-num rounded-full bg-[#FEF2F2] px-2.5 py-0.5 text-[11px] font-semibold text-[#E0141B]">
              {health.live_now} LIVE
            </span>
          )}
          <button
            type="button"
            aria-label="Mở menu điều hướng"
            onClick={() => setMobileOpen(true)}
            className="cursor-pointer rounded-lg border border-[#E5E5E0] p-1.5 text-[#141413] hover:bg-[#F5F5F4]"
          >
            <Menu className="h-5 w-5" />
          </button>
        </div>
      </header>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="fixed inset-0 bg-black/30" onClick={() => setMobileOpen(false)} />
          <aside className="relative z-10 w-72 max-w-[82vw] border-r border-[#E5E5E0] bg-white shadow-xl">
            <button
              type="button"
              aria-label="Đóng menu"
              onClick={() => setMobileOpen(false)}
              className="absolute right-3 top-3 cursor-pointer rounded-lg p-1 text-[#57534E] hover:bg-[#F5F5F4]"
            >
              <X className="h-5 w-5" />
            </button>
            {SidebarBody}
          </aside>
        </div>
      )}

      {/* Desktop Left Rail */}
      <aside className="hidden w-64 shrink-0 border-r border-[#E5E5E0] bg-white lg:sticky lg:top-0 lg:block lg:h-screen">
        {SidebarBody}
      </aside>

      {/* Main Content */}
      <main className="min-w-0 flex-1">
        <div className="mx-auto max-w-[1440px] px-4 py-5 sm:px-6 lg:px-8">{children}</div>
      </main>
    </div>
  );
}
