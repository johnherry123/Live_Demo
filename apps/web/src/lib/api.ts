import { formatMoney } from "./regions";
import type {
  BridgeStatus,
  FalConfig,
  FalEstimate,
  FalJob,
  LiveStreamChannel,
  MediaAssetItem,
  PlatformType,
  ProductItem,
  ShopConnection,
  StreamTargetInput,
  UnifiedComment,
  VideoReplyRule,
} from "./types";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    credentials: "include",
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (!res.ok) {
    if (res.status === 401 && typeof window !== "undefined") {
      window.dispatchEvent(new Event("bystream-auth-required"));
    }
    let msg = `Lỗi máy chủ (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      // keep default msg
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export function getDirectServerHttpUrl(): string {
  if (typeof window === "undefined") return "http://127.0.0.1:8000";
  const env = process.env.NEXT_PUBLIC_STREAM_SERVER_URL;
  if (env) return env.replace(/\/$/, "");
  const { protocol, hostname, port } = window.location;
  // Khi chạy dev trên :3000 -> nối thẳng MJPEG/WS về backend :8000; khi deploy chung reverse-proxy -> cùng origin
  if (port === "3000" || port === "3001") {
    return `${protocol}//${hostname}:8000`;
  }
  return `${protocol}//${window.location.host}`;
}

export function getWebSocketUrl(): string {
  const base = getDirectServerHttpUrl();
  return base.replace(/^http/, "ws") + "/ws/live";
}

export function mediaFileUrl(path: string): string {
  if (!path) return "";
  return `/api/media/file?path=${encodeURIComponent(path)}`;
}

export function formatVnd(amount: number, region?: string | null): string {
  return formatMoney(amount, region);
}

export const api = {
  health: () => req<{ ok: boolean; streams: number; live_now: number }>("/api/health"),
  authStatus: () => req<{ auth_enabled: boolean; authenticated: boolean; user: string }>("/api/auth/status"),
  login: (username: string, password: string) =>
    req<{ ok: boolean; user: string }>("/api/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  logout: () => req<{ ok: boolean }>("/api/auth/logout", { method: "POST" }),

  // Streams
  listStreams: () => req<LiveStreamChannel[]>("/api/streams"),
  getStream: (id: string) => req<LiveStreamChannel>(`/api/streams/${id}`),
  createStream: (body: {
    name: string;
    shop_id: string;
    region?: string;
    resolution?: string;
    auto_schedule_enabled?: boolean;
    schedule_start_hm?: string;
    schedule_end_hm?: string;
    targets?: StreamTargetInput[];
    dry_run?: boolean;
    ai_mode?: string;
  }) => req<LiveStreamChannel>("/api/streams", { method: "POST", body: JSON.stringify(body) }),
  testRtmp: (rtmp_url: string, stream_key = "") =>
    req<{ ok: boolean; resolved_ip?: string; port?: number; latency_ms?: number; summary: string }>("/api/streams/test-rtmp", {
      method: "POST",
      body: JSON.stringify({ rtmp_url, stream_key }),
    }),
  patchStream: (id: string, body: Record<string, unknown>) =>
    req<LiveStreamChannel>(`/api/streams/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteStream: (id: string) => req<{ deleted: boolean }>(`/api/streams/${id}`, { method: "DELETE" }),
  startStream: (id: string, dryRun?: boolean) =>
    req<LiveStreamChannel>(`/api/streams/${id}/start${dryRun === undefined ? "" : `?dry_run=${dryRun}`}`, { method: "POST" }),
  stopStream: (id: string) => req<LiveStreamChannel>(`/api/streams/${id}/stop`, { method: "POST" }),
  switchScene: (streamId: string, sceneId: string) =>
    req<LiveStreamChannel>(`/api/streams/${streamId}/scene/${sceneId}`, { method: "POST" }),
  pinProduct: (streamId: string, productId: string) =>
    req<LiveStreamChannel>(`/api/streams/${streamId}/pin/${productId}`, { method: "POST" }),
  triggerTvc: (streamId: string) => req<{ status: string; title: string }>(`/api/streams/${streamId}/trigger-tvc`, { method: "POST" }),
  whisper: (streamId: string, message: string, pinProductId?: string | null) =>
    req<{ status: string }>(`/api/streams/${streamId}/whisper`, {
      method: "POST",
      body: JSON.stringify({ message, pin_product_id: pinProductId ?? null }),
    }),

  // Shops
  listShops: () => req<ShopConnection[]>("/api/shops"),
  createShop: (body: {
    shop_name: string;
    platform: PlatformType;
    region?: string;
    handle_or_uid?: string;
    proxy_uri?: string;
    default_rtmp_url?: string;
    default_stream_key?: string;
  }) => req<ShopConnection>("/api/shops", { method: "POST", body: JSON.stringify(body) }),
  updateShop: (id: string, body: Record<string, unknown>) =>
    req<ShopConnection>(`/api/shops/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteShop: (id: string) => req<{ deleted: boolean }>(`/api/shops/${id}`, { method: "DELETE" }),
  probeProxy: (id: string) => req<{ ok: boolean; status: string; summary: string }>(`/api/shops/${id}/probe-proxy`, { method: "POST" }),

  // Products
  listProducts: (shopId?: string) => req<ProductItem[]>(`/api/products${shopId ? `?shop_id=${encodeURIComponent(shopId)}` : ""}`),
  createProduct: (body: Record<string, unknown>) => req<ProductItem>("/api/products", { method: "POST", body: JSON.stringify(body) }),
  updateProduct: (id: string, body: Record<string, unknown>) =>
    req<ProductItem>(`/api/products/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteProduct: (id: string) => req<{ deleted: boolean }>(`/api/products/${id}`, { method: "DELETE" }),
  generateScripts: (id: string) => req<ProductItem>(`/api/products/${id}/generate-scripts`, { method: "POST" }),

  // Reply Rules & Comments
  listReplyRules: (shopId?: string) => req<VideoReplyRule[]>(`/api/reply-rules${shopId ? `?shop_id=${encodeURIComponent(shopId)}` : ""}`),
  upsertReplyRule: (rule: VideoReplyRule) => req<VideoReplyRule>("/api/reply-rules", { method: "POST", body: JSON.stringify(rule) }),
  deleteReplyRule: (id: string) => req<{ deleted: boolean }>(`/api/reply-rules/${id}`, { method: "DELETE" }),

  listComments: (streamId?: string, limit = 60) =>
    req<UnifiedComment[]>(`/api/comments?limit=${limit}${streamId ? `&stream_id=${encodeURIComponent(streamId)}` : ""}`),
  ingestComment: (body: { stream_id: string; platform: PlatformType; username: string; content: string }) =>
    req<UnifiedComment>("/api/comments/ingest", { method: "POST", body: JSON.stringify(body) }),

  // Media
  listMedia: () => req<MediaAssetItem[]>("/api/media/library"),
  uploadMedia: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<MediaAssetItem>("/api/media/upload", { method: "POST", body: fd });
  },

  // fal.ai (video MC người thật)
  falConfig: () => req<FalConfig>("/api/fal/config"),
  falSaveKey: (api_key: string) =>
    req<{ configured: boolean; masked_key: string }>("/api/fal/config", { method: "PUT", body: JSON.stringify({ api_key }) }),
  falEstimate: (body: { model: string; script: string; voice_id: string; speed_pct: number; region: string }) =>
    req<FalEstimate>("/api/fal/estimate", { method: "POST", body: JSON.stringify(body) }),
  falCreateJob: (body: {
    model: string;
    script: string;
    voice_id: string;
    speed_pct: number;
    region: string;
    image_path: string;
    label?: string;
    prompt?: string;
    max_cost_usd: number;
  }) => req<FalJob>("/api/fal/jobs", { method: "POST", body: JSON.stringify(body) }),
  falListJobs: () => req<FalJob[]>("/api/fal/jobs"),

  // Cầu nối Chrome Extension Shopee
  bridgeInfo: () => req<{ token: string }>("/api/bridge/info"),
  bridgeRotate: () => req<{ token: string }>("/api/bridge/token/rotate", { method: "POST" }),
  bridgeStatus: (streamId: string) => req<BridgeStatus>(`/api/bridge/status?stream_id=${encodeURIComponent(streamId)}`),
};
