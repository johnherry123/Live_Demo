export type PlatformType = "shopee" | "tiktok" | "facebook" | "youtube";
export type StreamStatus = "draft" | "scheduled" | "live" | "stopped" | "error";
export type BannerPosition = "top-left" | "top-right" | "bottom-left" | "bottom-right";
export type ReplyMode = "video_reply" | "ai_voice" | "text_only";
export type SceneKind = "host_loop" | "product_closeup" | "tvc" | "size_chart";
export type BackgroundMode = "original" | "chroma_green";

export interface StreamTarget {
  id: string;
  platform: PlatformType;
  label: string;
  rtmp_url: string;
  enabled: boolean;
  has_key: boolean;
  masked_key: string;
}

export interface StreamTargetInput {
  id?: string;
  platform: PlatformType;
  label: string;
  rtmp_url: string;
  stream_key?: string | null;
  enabled: boolean;
}

export interface SceneItem {
  id: string;
  name: string;
  title: string;
  kind: SceneKind;
  media_path: string;
  duration_sec: number;
  auto_pin_product_id?: string | null;
  background_mode: BackgroundMode;
  chroma_bg_path: string;
  order_index: number;
}

export interface BannerConfig {
  enabled: boolean;
  text: string;
  subtext: string;
  badge_text: string;
  position: BannerPosition;
  bg_color: string;
  image_path: string;
}

export interface TvcConfig {
  enabled: boolean;
  title: string;
  media_path: string;
  interval_minutes: number;
  duration_sec: number;
  is_playing: boolean;
}

export interface AiHostConfig {
  mode: string;
  voice_id: string;
  voice_speed_pct: number;
  persona_prompt: string;
  bgm_volume_db: number;
  bgm_path: string;
  show_ai_badge: boolean;
}

export interface StreamRuntimeMetrics {
  viewers: number;
  comments: number;
  orders: number;
  revenue_vnd: number;
  uptime_sec: number;
  dropped_frames: number;
  bitrate_kbps: number;
  current_fps: number;
  active_scene_name: string;
  active_reply_label: string;
  active_tvc: boolean;
}

export interface LiveStreamChannel {
  id: string;
  name: string;
  shop_id: string;
  region: string;
  status: StreamStatus;
  resolution: string;
  fps: number;
  auto_schedule_enabled: boolean;
  schedule_start_hm: string;
  schedule_end_hm: string;
  auto_rotate_sec: number;
  targets: StreamTarget[];
  scenes: SceneItem[];
  active_scene_id?: string | null;
  banner: BannerConfig;
  tvc: TvcConfig;
  ai_host: AiHostConfig;
  active_pinned_product_id?: string | null;
  dry_run: boolean;
  last_error: string;
  metrics: StreamRuntimeMetrics;
}

export interface ShopConnection {
  id: string;
  shop_name: string;
  platform: PlatformType;
  region: string;
  handle_or_uid: string;
  status: string;
  proxy_uri: string;
  auto_reply_enabled: boolean;
  auto_pin_enabled: boolean;
  default_rtmp_url: string;
  has_stream_key: boolean;
  created_at: number;
}

export interface SizeRuleRow {
  size: string;
  height_min: number;
  height_max: number;
  weight_min: number;
  weight_max: number;
}

export interface ProductVariant {
  color: string;
  size: string;
  stock: number;
  price_vnd?: number | null;
}

export interface ProductItem {
  id: string;
  shop_id: string;
  pin_index: number;
  sku_code: string;
  name: string;
  price_vnd: number;
  original_price_vnd?: number | null;
  aliases: string[];
  image_path: string;
  broll_video_path: string;
  variants: ProductVariant[];
  size_rules: SizeRuleRow[];
  size_tie_break: "larger_size" | "smaller_size";
  pinned: boolean;
  scripts: string[];
}

export interface VideoReplyRule {
  id: string;
  shop_id: string;
  name: string;
  keywords: string[];
  priority: "P0" | "P1";
  reply_mode: ReplyMode;
  video_clip_path: string;
  spoken_template: string;
  chat_template: string;
  auto_pin_product_id?: string | null;
  enabled: boolean;
}

export interface UnifiedComment {
  id: string;
  stream_id: string;
  platform: PlatformType;
  username: string;
  content: string;
  priority: string;
  matched_rule_name: string;
  matched_product_id?: string | null;
  reply_mode: ReplyMode;
  chat_reply: string;
  spoken_reply: string;
  guardrails_verdict: string;
  latency_ms: number;
  created_at: number;
}

export interface MediaAssetItem {
  name: string;
  source: "upload" | "sample";
  kind: "video" | "image" | "audio";
  path: string;
  size_kb: number;
}

export interface FalModelInfo {
  key: string;
  label: string;
  usd_per_sec: number;
  min_sec: number;
  note: string;
}

export interface FalConfig {
  configured: boolean;
  masked_key: string;
  models: FalModelInfo[];
}

export interface FalEstimate {
  model: string;
  label: string;
  usd_per_sec: number;
  billed_sec: number;
  cost_usd: number;
  audio_sec: number;
  too_long: boolean;
}

export interface FalJob {
  id: string;
  label: string;
  model: string;
  model_label: string;
  status: "queued" | "generating" | "done" | "error";
  detail: string;
  audio_sec: number;
  est_cost_usd: number;
  cost_usd: number | null;
  video_path: string;
  error: string;
  created_at: number;
  updated_at: number;
}

export interface BridgeStats {
  last_seen_ms: number;
  comments_in: number;
  chat_queued: number;
  pin_queued: number;
  acks_ok: number;
  acks_failed: number;
  last_error: string;
  extension_version: string;
  outbox: number;
}

export interface BridgeAckEntry {
  stream_id: string;
  action_id: string;
  ok: boolean;
  detail: string;
  at: number;
}

export interface BridgeStatus {
  stats: BridgeStats;
  recent_acks: BridgeAckEntry[];
}
