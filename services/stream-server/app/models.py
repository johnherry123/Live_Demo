from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, Field


class PlatformType(str, Enum):
    SHOPEE = "shopee"
    TIKTOK = "tiktok"
    FACEBOOK = "facebook"
    YOUTUBE = "youtube"


class StreamStatus(str, Enum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    LIVE = "live"
    STOPPED = "stopped"
    ERROR = "error"


class BannerPosition(str, Enum):
    TOP_LEFT = "top-left"
    TOP_RIGHT = "top-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_RIGHT = "bottom-right"


class ReplyMode(str, Enum):
    VIDEO_REPLY = "video_reply"
    AI_VOICE = "ai_voice"
    TEXT_ONLY = "text_only"


class SceneKind(str, Enum):
    HOST_LOOP = "host_loop"
    PRODUCT_CLOSEUP = "product_closeup"
    TVC = "tvc"
    SIZE_CHART = "size_chart"


class BackgroundMode(str, Enum):
    ORIGINAL = "original"
    CHROMA_GREEN = "chroma_green"


class SizeTieBreak(str, Enum):
    LARGER_SIZE = "larger_size"
    SMALLER_SIZE = "smaller_size"


class StreamTarget(BaseModel):
    id: str
    platform: PlatformType
    label: str
    rtmp_url: str = ""
    enabled: bool = True
    has_key: bool = False
    masked_key: str = ""


class StreamTargetInput(BaseModel):
    id: str | None = None
    platform: PlatformType
    label: str
    rtmp_url: str = ""
    stream_key: str | None = None
    enabled: bool = True


class SceneItem(BaseModel):
    id: str
    name: str
    title: str
    kind: SceneKind = SceneKind.HOST_LOOP
    media_path: str = ""
    duration_sec: int = 12
    auto_pin_product_id: str | None = None
    background_mode: BackgroundMode = BackgroundMode.ORIGINAL
    chroma_bg_path: str = ""
    order_index: int = 0


class BannerConfig(BaseModel):
    enabled: bool = True
    text: str = "ƯU ĐÃI HÔM NAY • SALE 50%"
    subtext: str = "Áp mã trong giỏ hàng ngay kẻo lỡ"
    badge_text: str = "FLASH SALE"
    position: BannerPosition = BannerPosition.BOTTOM_LEFT
    bg_color: str = "#E0141B"
    image_path: str = ""


class TvcConfig(BaseModel):
    enabled: bool = True
    title: str = "TVC_PROMO.mp4"
    media_path: str = ""
    interval_minutes: int = 15
    duration_sec: int = 30
    is_playing: bool = False


class AiHostConfig(BaseModel):
    mode: str = "video_hybrid"  # video_hybrid | ai_voice | video_only
    voice_id: str = "vi-VN-HoaiMyNeural"
    voice_speed_pct: int = Field(default=100, ge=75, le=130)
    persona_prompt: str = "Xưng em gọi anh/chị lịch sự, nhấn mạnh ưu đãi giỏ hàng, tuyệt đối không nêu thông tin ngoài sàn."
    bgm_volume_db: int = Field(default=-26, ge=-60, le=0)
    bgm_path: str = ""
    show_ai_badge: bool = True


class VideoReplyRule(BaseModel):
    id: str
    shop_id: str
    name: str
    keywords: list[str] = Field(default_factory=list)
    priority: str = "P1"  # P0 | P1
    reply_mode: ReplyMode = ReplyMode.VIDEO_REPLY
    video_clip_path: str = ""
    spoken_template: str = ""
    chat_template: str = ""
    auto_pin_product_id: str | None = None
    enabled: bool = True


class ShopConnection(BaseModel):
    id: str
    shop_name: str
    platform: PlatformType = PlatformType.SHOPEE
    region: str = "VN"
    handle_or_uid: str
    status: str = "connected"
    proxy_uri: str = ""
    auto_reply_enabled: bool = True
    auto_pin_enabled: bool = True
    default_rtmp_url: str = ""
    has_stream_key: bool = False
    created_at: int


class ShopCreateInput(BaseModel):
    shop_name: str
    platform: PlatformType = PlatformType.SHOPEE
    region: str = "VN"
    handle_or_uid: str = ""
    proxy_uri: str = ""
    default_rtmp_url: str = ""
    default_stream_key: str = ""


class ShopUpdateInput(BaseModel):
    shop_name: str | None = None
    region: str | None = None
    status: str | None = None
    proxy_uri: str | None = None
    auto_reply_enabled: bool | None = None
    auto_pin_enabled: bool | None = None
    default_rtmp_url: str | None = None
    default_stream_key: str | None = None


class SizeRuleRow(BaseModel):
    size: str
    height_min: float
    height_max: float
    weight_min: float
    weight_max: float


class ProductVariant(BaseModel):
    color: str
    size: str
    stock: int = 0
    price_vnd: float | int | None = None


class ProductItem(BaseModel):
    id: str
    shop_id: str
    pin_index: int
    sku_code: str
    name: str
    price_vnd: float | int
    original_price_vnd: float | int | None = None
    aliases: list[str] = Field(default_factory=list)
    image_path: str = ""
    broll_video_path: str = ""
    variants: list[ProductVariant] = Field(default_factory=list)
    size_rules: list[SizeRuleRow] = Field(default_factory=list)
    size_tie_break: SizeTieBreak = SizeTieBreak.LARGER_SIZE
    pinned: bool = False
    scripts: list[str] = Field(default_factory=list)


class ProductCreateInput(BaseModel):
    shop_id: str
    pin_index: int = Field(default=1, ge=1, le=999)
    sku_code: str = ""
    name: str
    price_vnd: float | int = Field(ge=0)
    original_price_vnd: float | int | None = None
    aliases: list[str] = Field(default_factory=list)
    image_path: str = ""
    broll_video_path: str = ""
    variants: list[ProductVariant] = Field(default_factory=list)
    size_rules: list[SizeRuleRow] = Field(default_factory=list)
    size_tie_break: SizeTieBreak = SizeTieBreak.LARGER_SIZE
    scripts: list[str] | None = None


class StreamRuntimeMetrics(BaseModel):
    viewers: int = 0
    comments: int = 0
    orders: int = 0
    revenue_vnd: int | float = 0
    uptime_sec: int = 0
    dropped_frames: int = 0
    bitrate_kbps: int = 0
    current_fps: float = 0.0
    active_scene_name: str = ""
    active_reply_label: str = ""
    active_tvc: bool = False


class LiveStreamChannel(BaseModel):
    id: str
    name: str
    shop_id: str
    region: str = "VN"
    status: StreamStatus = StreamStatus.DRAFT
    resolution: str = "720x1280"
    fps: int = 25
    auto_schedule_enabled: bool = False
    schedule_start_hm: str = "09:00"
    schedule_end_hm: str = "23:00"
    auto_rotate_sec: int = 45
    targets: list[StreamTarget] = Field(default_factory=list)
    scenes: list[SceneItem] = Field(default_factory=list)
    active_scene_id: str | None = None
    banner: BannerConfig = Field(default_factory=BannerConfig)
    tvc: TvcConfig = Field(default_factory=TvcConfig)
    ai_host: AiHostConfig = Field(default_factory=AiHostConfig)
    active_pinned_product_id: str | None = None
    dry_run: bool = True
    last_error: str = ""
    metrics: StreamRuntimeMetrics = Field(default_factory=StreamRuntimeMetrics)


class LiveStreamCreateInput(BaseModel):
    name: str
    shop_id: str
    region: str | None = None
    resolution: str = "720x1280"
    auto_schedule_enabled: bool = False
    schedule_start_hm: str = "09:00"
    schedule_end_hm: str = "23:00"
    targets: list[StreamTargetInput] = Field(default_factory=list)
    dry_run: bool = True
    ai_mode: str | None = None


class LiveStreamPatchInput(BaseModel):
    name: str | None = None
    shop_id: str | None = None
    region: str | None = None
    resolution: str | None = None
    auto_schedule_enabled: bool | None = None
    schedule_start_hm: str | None = None
    schedule_end_hm: str | None = None
    auto_rotate_sec: int | None = None
    targets: list[StreamTargetInput] | None = None
    scenes: list[SceneItem] | None = None
    active_scene_id: str | None = None
    banner: BannerConfig | None = None
    tvc: TvcConfig | None = None
    ai_host: AiHostConfig | None = None
    active_pinned_product_id: str | None = None
    dry_run: bool | None = None


class CommentIngestInput(BaseModel):
    stream_id: str
    platform: PlatformType = PlatformType.SHOPEE
    username: str
    content: str


class UnifiedComment(BaseModel):
    id: str
    stream_id: str
    platform: PlatformType
    username: str
    content: str
    priority: str = "P2"
    matched_rule_name: str = ""
    matched_product_id: str | None = None
    reply_mode: ReplyMode = ReplyMode.TEXT_ONLY
    chat_reply: str = ""
    spoken_reply: str = ""
    guardrails_verdict: str = "PASS"
    latency_ms: int = 0
    created_at: int


class DirectorWhisperInput(BaseModel):
    message: str
    pin_product_id: str | None = None
