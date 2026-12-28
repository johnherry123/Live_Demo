"""SQLite persistence & First-run Demo Seeder cho ByStream Center Server."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .core.regions import get_region_spec
from .core.tts_normalizer import dedup_preserve, build_5_scripts
from .models import (
    AiHostConfig,
    BackgroundMode,
    BannerConfig,
    BannerPosition,
    LiveStreamChannel,
    LiveStreamCreateInput,
    LiveStreamPatchInput,
    PlatformType,
    ProductCreateInput,
    ProductItem,
    ProductVariant,
    ReplyMode,
    SceneItem,
    SceneKind,
    ShopConnection,
    ShopCreateInput,
    ShopUpdateInput,
    SizeRuleRow,
    SizeTieBreak,
    StreamRuntimeMetrics,
    StreamStatus,
    StreamTarget,
    StreamTargetInput,
    TvcConfig,
    UnifiedComment,
    VideoReplyRule,
)


def find_repo_root() -> Path:
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "assets").is_dir() or (p / "services").is_dir():
            return p
    return here.parents[2]


REPO_ROOT = find_repo_root()


def _now_ms() -> int:
    return int(time.time() * 1000)


def mask_stream_key(key: str | None) -> str:
    if not key:
        return ""
    s = key.strip()
    if len(s) <= 4:
        return "****"
    return f"{s[:2]}***{s[-4:]}"


class Database:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._migrate()
        self.seed_demo_if_empty()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _migrate(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS shops (
                    id TEXT PRIMARY KEY,
                    shop_name TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    handle_or_uid TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'connected',
                    proxy_uri TEXT NOT NULL DEFAULT '',
                    auto_reply_enabled INTEGER NOT NULL DEFAULT 1,
                    auto_pin_enabled INTEGER NOT NULL DEFAULT 1,
                    default_rtmp_url TEXT NOT NULL DEFAULT '',
                    default_stream_key TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS products (
                    id TEXT PRIMARY KEY,
                    shop_id TEXT NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    pin_index INTEGER NOT NULL,
                    sku_code TEXT NOT NULL,
                    name TEXT NOT NULL,
                    price_vnd INTEGER NOT NULL,
                    original_price_vnd INTEGER,
                    aliases_json TEXT NOT NULL DEFAULT '[]',
                    image_path TEXT NOT NULL DEFAULT '',
                    broll_video_path TEXT NOT NULL DEFAULT '',
                    variants_json TEXT NOT NULL DEFAULT '[]',
                    size_rules_json TEXT NOT NULL DEFAULT '[]',
                    size_tie_break TEXT NOT NULL DEFAULT 'larger_size',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    scripts_json TEXT NOT NULL DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS streams (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    shop_id TEXT NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    status TEXT NOT NULL DEFAULT 'draft',
                    resolution TEXT NOT NULL DEFAULT '720x1280',
                    fps INTEGER NOT NULL DEFAULT 25,
                    auto_schedule_enabled INTEGER NOT NULL DEFAULT 0,
                    schedule_start_hm TEXT NOT NULL DEFAULT '09:00',
                    schedule_end_hm TEXT NOT NULL DEFAULT '23:00',
                    auto_rotate_sec INTEGER NOT NULL DEFAULT 45,
                    targets_json TEXT NOT NULL DEFAULT '[]',
                    scenes_json TEXT NOT NULL DEFAULT '[]',
                    active_scene_id TEXT,
                    banner_json TEXT NOT NULL DEFAULT '{}',
                    tvc_json TEXT NOT NULL DEFAULT '{}',
                    ai_host_json TEXT NOT NULL DEFAULT '{}',
                    active_pinned_product_id TEXT,
                    dry_run INTEGER NOT NULL DEFAULT 1,
                    last_error TEXT NOT NULL DEFAULT '',
                    metrics_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS reply_rules (
                    id TEXT PRIMARY KEY,
                    shop_id TEXT NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    keywords_json TEXT NOT NULL DEFAULT '[]',
                    priority TEXT NOT NULL DEFAULT 'P1',
                    reply_mode TEXT NOT NULL DEFAULT 'video_reply',
                    video_clip_path TEXT NOT NULL DEFAULT '',
                    spoken_template TEXT NOT NULL DEFAULT '',
                    chat_template TEXT NOT NULL DEFAULT '',
                    auto_pin_product_id TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS comments (
                    id TEXT PRIMARY KEY,
                    stream_id TEXT NOT NULL REFERENCES streams(id) ON DELETE CASCADE,
                    platform TEXT NOT NULL,
                    username TEXT NOT NULL,
                    content TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    matched_rule_name TEXT NOT NULL DEFAULT '',
                    matched_product_id TEXT,
                    reply_mode TEXT NOT NULL DEFAULT 'text_only',
                    chat_reply TEXT NOT NULL DEFAULT '',
                    spoken_reply TEXT NOT NULL DEFAULT '',
                    guardrails_verdict TEXT NOT NULL DEFAULT 'PASS',
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL
                );
                """
            )
            self._ensure_column("shops", "region", "TEXT NOT NULL DEFAULT 'VN'")
            self._ensure_column("streams", "region", "TEXT NOT NULL DEFAULT 'VN'")
            self._conn.commit()

    def _ensure_column(self, table: str, column: str, col_def: str) -> None:
        cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")

    def _rel_asset(self, *parts: str) -> str:
        cand = REPO_ROOT / "assets" / Path(*parts)
        return str(cand) if cand.exists() else ""

    def seed_demo_if_empty(self) -> None:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM shops").fetchone()
            if row and int(row["cnt"]) > 0:
                return

            now = _now_ms()
            shop1_id = "shop_shopee_main"
            shop2_id = "shop_tiktok_main"
            self._conn.execute(
                """INSERT INTO shops(id, shop_name, platform, handle_or_uid, status, proxy_uri, auto_reply_enabled, auto_pin_enabled, default_rtmp_url, default_stream_key, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (shop1_id, "Maison Studio VN", "shopee", "shopee_vn_882910", "connected", "", 1, 1, "rtmp://push.shopee.vn/live/", "", now),
            )
            self._conn.execute(
                """INSERT INTO shops(id, shop_name, platform, handle_or_uid, status, proxy_uri, auto_reply_enabled, auto_pin_enabled, default_rtmp_url, default_stream_key, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (shop2_id, "Maison Official TikTok", "tiktok", "@maison.official", "connected", "", 1, 1, "rtmp://push.tiktokv.com/live/", "", now),
            )

            img_comp = self._rel_asset("composites", "host_with_product_1080x1920.png")
            img_host1 = self._rel_asset("avatar_keyframes", "vietnamese_host_livestream_keyframe_1797904181051_1080x1920.png") or self._rel_asset("avatar_keyframes", "vietnamese_host_livestream_keyframe_1797904181051.jpg")
            img_host2 = self._rel_asset("avatar_keyframes", "host_variant_1_pastel_blouse_1797904257955_1080x1920.png") or self._rel_asset("avatar_keyframes", "host_variant_1_pastel_blouse_1797904257955.jpg")
            vid_loop = self._rel_asset("video", "_synthetic_test", "idle", "idle_listening_pingpong_25fps.mp4")
            vid_tvc = self._rel_asset("video", "_synthetic_test", "synthetic_raw.mp4") or vid_loop

            p1 = ProductItem(
                id="prod_01", shop_id=shop1_id, pin_index=1, sku_code="SERUM-01",
                name="Serum Dưỡng Ẩm Phục Hồi Bystream Beauty", price_vnd=299000, original_price_vnd=450000,
                aliases=["serum", "duong am", "ma 1", "ma 01"],
                image_path=img_host1, broll_video_path=vid_tvc,
                variants=[ProductVariant(color="30ml Standard", size="Freesize", stock=42), ProductVariant(color="50ml Plus", size="Freesize", stock=18)],
                pinned=True,
            )
            p1.scripts = build_5_scripts(p1)

            p2 = ProductItem(
                id="prod_02", shop_id=shop1_id, pin_index=2, sku_code="QUAN-SLIM-02",
                name="Quần Tây Nam Co Giãn Slimfit", price_vnd=349000, original_price_vnd=499000,
                aliases=["quan tay", "quan au", "ma 2", "ma 02"],
                image_path=img_host2, broll_video_path=vid_tvc,
                variants=[ProductVariant(color="Đen", size="M", stock=15), ProductVariant(color="Xám", size="L", stock=9)],
                size_rules=[
                    SizeRuleRow(size="M", height_min=158, height_max=168, weight_min=48, weight_max=59),
                    SizeRuleRow(size="L", height_min=167, height_max=176, weight_min=60, weight_max=69),
                ],
                pinned=False,
            )
            p2.scripts = build_5_scripts(p2)

            p3 = ProductItem(
                id="prod_03", shop_id=shop1_id, pin_index=3, sku_code="POLO-PIQUE-03",
                name="Áo Polo Basic Cotton Pique Cao Cấp", price_vnd=599000, original_price_vnd=790000,
                aliases=["ao polo", "polo basic", "ma 3", "ma 03"],
                image_path=img_host2 or img_host1, broll_video_path=vid_tvc,
                variants=[
                    ProductVariant(color="Đen", size="XL", stock=0),
                    ProductVariant(color="Ghi tàn", size="XL", stock=5),
                    ProductVariant(color="Ghi tàn", size="L", stock=12),
                    ProductVariant(color="Trắng kem", size="M", stock=8),
                ],
                size_rules=[
                    SizeRuleRow(size="M", height_min=158, height_max=166, weight_min=48, weight_max=59),
                    SizeRuleRow(size="L", height_min=165, height_max=174, weight_min=60, weight_max=67),
                    SizeRuleRow(size="XL", height_min=170, height_max=178, weight_min=68, weight_max=76),
                    SizeRuleRow(size="2XL", height_min=175, height_max=186, weight_min=77, weight_max=90),
                ],
                pinned=False,
            )
            p3.scripts = build_5_scripts(p3)

            for p in (p1, p2, p3):
                self._insert_product_raw(p)

            scenes = [
                SceneItem(id="sc_1", name="CẢNH 1", title="MC Chính • AI Cử động & Nói", kind=SceneKind.HOST_LOOP, media_path=img_host1 or vid_loop, duration_sec=20, auto_pin_product_id=p1.id, order_index=0),
                SceneItem(id="sc_2", name="CẢNH 2", title="MC Pastel • Chốt đơn & Bảng Size", kind=SceneKind.PRODUCT_CLOSEUP, media_path=img_host2 or img_comp, duration_sec=15, auto_pin_product_id=p3.id, order_index=1),
                SceneItem(id="sc_3", name="CẢNH 3", title="MC Tách nền Studio mới", kind=SceneKind.HOST_LOOP, media_path=img_host2 or img_host1, duration_sec=15, background_mode=BackgroundMode.CHROMA_GREEN, chroma_bg_path=img_host1, auto_pin_product_id=p2.id, order_index=2),
            ]
            targets = [
                {"id": "tgt_shopee", "platform": "shopee", "label": "Shopee Live VN", "rtmp_url": "rtmp://push.shopee.vn/live/", "stream_key": "", "enabled": True},
                {"id": "tgt_tiktok", "platform": "tiktok", "label": "TikTok Shop Live", "rtmp_url": "rtmp://push.tiktokv.com/live/", "stream_key": "", "enabled": False},
                {"id": "tgt_fb", "platform": "facebook", "label": "Facebook Fanpage", "rtmp_url": "rtmps://live-api-s.facebook.com:443/rtmp/", "stream_key": "", "enabled": False},
            ]
            banner = BannerConfig(enabled=True, text="ƯU ĐÃI HÔM NAY • SALE 50%", subtext="Bấm giỏ hàng áp voucher Freeship", badge_text="FLASH SALE", position=BannerPosition.BOTTOM_LEFT)
            tvc = TvcConfig(enabled=True, title="TVC_PROMO.mp4", media_path=vid_tvc, interval_minutes=15, duration_sec=15)
            ai_host = AiHostConfig()
            metrics = StreamRuntimeMetrics(viewers=1280, comments=46, orders=89, revenue_vnd=26800000, active_scene_name="CẢNH 1")

            self._conn.execute(
                """INSERT INTO streams(id, name, shop_id, status, resolution, fps, auto_schedule_enabled, schedule_start_hm, schedule_end_hm, auto_rotate_sec, targets_json, scenes_json, active_scene_id, banner_json, tvc_json, ai_host_json, active_pinned_product_id, dry_run, last_error, metrics_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "stream_main_01", "Luồng Live Chính — Flash Sale 24/7", shop1_id, StreamStatus.STOPPED.value, "720x1280", 25,
                    0, "09:00", "23:00", 30, json.dumps(targets), json.dumps([s.model_dump() for s in scenes]), scenes[0].id,
                    banner.model_dump_json(), tvc.model_dump_json(), ai_host.model_dump_json(), p1.id, 1, "", metrics.model_dump_json(),
                ),
            )

            rules = [
                VideoReplyRule(
                    id="rule_freeship", shop_id=shop1_id, name="Tự động trả lời Freeship / Ship",
                    keywords=["freeship", "free ship", "phi ship", "ship", "voucher", "mã giảm"],
                    priority="P1", reply_mode=ReplyMode.VIDEO_REPLY, video_clip_path=vid_tvc,
                    spoken_template="Dạ đơn từ 150 cành trở lên trong phiên live được miễn phí vận chuyển toàn quốc ạ! Anh chị bấm vào giỏ hàng áp thêm voucher sàn nha.",
                    chat_template="Dạ đơn từ 150k được Freeship toàn quốc + voucher trong Giỏ Hàng ạ!",
                ),
                VideoReplyRule(
                    id="rule_price_p0", shop_id=shop1_id, name="Hỏi Giá / Chốt đơn (Ghim Mã 01)",
                    keywords=["gia bn", "bao nhieu", "gia sao", "chot don", "serum"],
                    priority="P0", reply_mode=ReplyMode.AI_VOICE, video_clip_path=vid_tvc,
                    spoken_template="Dạ Serum dưỡng ẩm phục hồi mã một hôm nay giá live chỉ còn hai trăm chín mươi chín cành thôi ạ, anh chị bấm giỏ hàng chốt ngay kẻo hết suất!",
                    chat_template="Serum mã 01 giá live 299.000đ (giá gốc 450k), em đã ghim trên màn hình ạ!",
                    auto_pin_product_id=p1.id,
                ),
                VideoReplyRule(
                    id="rule_chatlieu", shop_id=shop1_id, name="Hỏi Chất vải / Nguồn gốc",
                    keywords=["chat gi", "vai gi", "co nhan khong", "chinh hang"],
                    priority="P1", reply_mode=ReplyMode.VIDEO_REPLY, video_clip_path=vid_tvc,
                    spoken_template="Dạ hàng chuẩn chính hãng kiểm định đầy đủ, chất vải thoáng mát thấm hút mồ hôi siêu tốt ạ!",
                    chat_template="Dạ hàng chuẩn chính hãng, kiểm định đầy đủ, đổi trả 15 ngày trên sàn ạ!",
                ),
            ]
            for r in rules:
                self._conn.execute(
                    """INSERT INTO reply_rules(id, shop_id, name, keywords_json, priority, reply_mode, video_clip_path, spoken_template, chat_template, auto_pin_product_id, enabled)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (r.id, r.shop_id, r.name, json.dumps(r.keywords), r.priority, r.reply_mode.value, r.video_clip_path, r.spoken_template, r.chat_template, r.auto_pin_product_id, 1),
                )
            self._conn.commit()

    # ------------------------------------------------------------------ SHOPS
    def list_shops(self) -> list[ShopConnection]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM shops ORDER BY created_at DESC").fetchall()
            return [self._row_to_shop(r) for r in rows]

    def get_shop(self, shop_id: str) -> ShopConnection | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM shops WHERE id = ?", (shop_id,)).fetchone()
            return self._row_to_shop(row) if row else None

    def create_shop(self, payload: ShopCreateInput) -> ShopConnection:
        sid = f"shop_{uuid.uuid4().hex[:8]}"
        region = get_region_spec(payload.region).code
        uid = payload.handle_or_uid.strip() or f"{payload.platform.value}_{region.lower()}_{uuid.uuid4().hex[:6]}"
        rtmp_default = payload.default_rtmp_url.strip()
        now = _now_ms()
        with self._lock:
            self._conn.execute(
                """INSERT INTO shops(id, shop_name, platform, region, handle_or_uid, status, proxy_uri, default_rtmp_url, default_stream_key, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (sid, payload.shop_name.strip(), payload.platform.value, region, uid, "connected", payload.proxy_uri.strip(), rtmp_default, payload.default_stream_key.strip(), now),
            )
            self._conn.commit()
            return self.get_shop(sid)  # type: ignore[return-value]

    def update_shop(self, shop_id: str, patch: ShopUpdateInput) -> ShopConnection | None:
        with self._lock:
            existing = self._conn.execute("SELECT * FROM shops WHERE id = ?", (shop_id,)).fetchone()
            if not existing:
                return None
            new_region = get_region_spec(patch.region).code if patch.region is not None else existing["region"]
            self._conn.execute(
                """UPDATE shops SET shop_name=?, region=?, status=?, proxy_uri=?, auto_reply_enabled=?, auto_pin_enabled=?, default_rtmp_url=?, default_stream_key=? WHERE id=?""",
                (
                    patch.shop_name.strip() if patch.shop_name is not None else existing["shop_name"],
                    new_region,
                    patch.status if patch.status is not None else existing["status"],
                    patch.proxy_uri.strip() if patch.proxy_uri is not None else existing["proxy_uri"],
                    int(patch.auto_reply_enabled) if patch.auto_reply_enabled is not None else existing["auto_reply_enabled"],
                    int(patch.auto_pin_enabled) if patch.auto_pin_enabled is not None else existing["auto_pin_enabled"],
                    patch.default_rtmp_url.strip() if patch.default_rtmp_url is not None else existing["default_rtmp_url"],
                    patch.default_stream_key.strip() if patch.default_stream_key is not None else existing["default_stream_key"],
                    shop_id,
                ),
            )
            self._conn.commit()
            return self.get_shop(shop_id)

    def delete_shop(self, shop_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM shops WHERE id = ?", (shop_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def _row_to_shop(self, r: sqlite3.Row) -> ShopConnection:
        region = r["region"] if "region" in r.keys() else "VN"
        return ShopConnection(
            id=r["id"], shop_name=r["shop_name"], platform=PlatformType(r["platform"]), region=region, handle_or_uid=r["handle_or_uid"],
            status=r["status"], proxy_uri=r["proxy_uri"], auto_reply_enabled=bool(r["auto_reply_enabled"]),
            auto_pin_enabled=bool(r["auto_pin_enabled"]), default_rtmp_url=r["default_rtmp_url"],
            has_stream_key=bool(r["default_stream_key"]), created_at=r["created_at"],
        )

    # ------------------------------------------------------------------ PRODUCTS
    def list_products(self, shop_id: str | None = None) -> list[ProductItem]:
        with self._lock:
            q = "SELECT * FROM products WHERE shop_id = ? ORDER BY pin_index ASC" if shop_id else "SELECT * FROM products ORDER BY shop_id, pin_index ASC"
            rows = self._conn.execute(q, (shop_id,) if shop_id else ()).fetchall()
            return [self._row_to_product(r) for r in rows]

    def get_product(self, product_id: str) -> ProductItem | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
            return self._row_to_product(row) if row else None

    def upsert_product(self, payload: ProductCreateInput, product_id: str | None = None) -> ProductItem:
        pid = product_id or f"prod_{uuid.uuid4().hex[:8]}"
        sku_code = payload.sku_code.strip() or f"SKU-{payload.pin_index:02d}"
        temp = ProductItem(
            id=pid, shop_id=payload.shop_id, pin_index=payload.pin_index, sku_code=sku_code,
            name=payload.name.strip(), price_vnd=payload.price_vnd, original_price_vnd=payload.original_price_vnd,
            aliases=dedup_preserve(payload.aliases), image_path=payload.image_path, broll_video_path=payload.broll_video_path,
            variants=payload.variants, size_rules=payload.size_rules, size_tie_break=payload.size_tie_break,
            pinned=False, scripts=payload.scripts or [],
        )
        if not temp.scripts:
            shop = self.get_shop(payload.shop_id)
            temp.scripts = build_5_scripts(temp, region=shop.region if shop else "VN")
        with self._lock:
            existing = self.get_product(pid) if product_id else None
            if existing:
                temp.pinned = existing.pinned
                self._conn.execute(
                    """UPDATE products SET shop_id=?, pin_index=?, sku_code=?, name=?, price_vnd=?, original_price_vnd=?,
                       aliases_json=?, image_path=?, broll_video_path=?, variants_json=?, size_rules_json=?, size_tie_break=?, scripts_json=?
                       WHERE id=?""",
                    (
                        temp.shop_id, temp.pin_index, temp.sku_code, temp.name, temp.price_vnd, temp.original_price_vnd,
                        json.dumps(temp.aliases), temp.image_path, temp.broll_video_path,
                        json.dumps([v.model_dump() for v in temp.variants]),
                        json.dumps([s.model_dump() for s in temp.size_rules]),
                        temp.size_tie_break.value, json.dumps(temp.scripts), pid,
                    ),
                )
            else:
                self._insert_product_raw(temp)
            self._conn.commit()
            return self.get_product(pid)  # type: ignore[return-value]

    def _insert_product_raw(self, p: ProductItem) -> None:
        self._conn.execute(
            """INSERT INTO products(id, shop_id, pin_index, sku_code, name, price_vnd, original_price_vnd, aliases_json, image_path, broll_video_path, variants_json, size_rules_json, size_tie_break, pinned, scripts_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                p.id, p.shop_id, p.pin_index, p.sku_code, p.name, p.price_vnd, p.original_price_vnd,
                json.dumps(p.aliases), p.image_path, p.broll_video_path,
                json.dumps([v.model_dump() for v in p.variants]),
                json.dumps([s.model_dump() for s in p.size_rules]),
                p.size_tie_break.value, int(p.pinned), json.dumps(p.scripts),
            ),
        )

    def delete_product(self, product_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def pin_product_for_stream(self, stream_id: str, product_id: str | None) -> None:
        with self._lock:
            stream = self.get_stream(stream_id)
            if not stream:
                return
            self._conn.execute("UPDATE products SET pinned = 0 WHERE shop_id = ?", (stream.shop_id,))
            if product_id:
                self._conn.execute("UPDATE products SET pinned = 1 WHERE id = ?", (product_id,))
            self._conn.execute("UPDATE streams SET active_pinned_product_id = ? WHERE id = ?", (product_id, stream_id))
            self._conn.commit()

    def _row_to_product(self, r: sqlite3.Row) -> ProductItem:
        return ProductItem(
            id=r["id"], shop_id=r["shop_id"], pin_index=r["pin_index"], sku_code=r["sku_code"],
            name=r["name"], price_vnd=r["price_vnd"], original_price_vnd=r["original_price_vnd"],
            aliases=json.loads(r["aliases_json"]), image_path=r["image_path"], broll_video_path=r["broll_video_path"],
            variants=[ProductVariant(**v) for v in json.loads(r["variants_json"])],
            size_rules=[SizeRuleRow(**s) for s in json.loads(r["size_rules_json"])],
            size_tie_break=SizeTieBreak(r["size_tie_break"]), pinned=bool(r["pinned"]),
            scripts=json.loads(r["scripts_json"]),
        )

    # ------------------------------------------------------------------ STREAMS
    def list_streams(self) -> list[LiveStreamChannel]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM streams ORDER BY rowid DESC").fetchall()
            return [self._row_to_stream(r) for r in rows]

    def get_stream(self, stream_id: str) -> LiveStreamChannel | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM streams WHERE id = ?", (stream_id,)).fetchone()
            return self._row_to_stream(row) if row else None

    def get_raw_targets(self, stream_id: str) -> list[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT targets_json FROM streams WHERE id = ?", (stream_id,)).fetchone()
            return json.loads(row["targets_json"]) if row else []

    def create_stream(self, payload: LiveStreamCreateInput) -> LiveStreamChannel:
        sid = f"stream_{uuid.uuid4().hex[:8]}"
        shop = self.get_shop(payload.shop_id)
        spec = get_region_spec(payload.region or (shop.region if shop else "VN"))

        img_host1 = self._rel_asset("avatar_keyframes", "vietnamese_host_livestream_keyframe_1797904181051_1080x1920.png") or self._rel_asset("avatar_keyframes", "vietnamese_host_livestream_keyframe_1797904181051.jpg")
        img_host2 = self._rel_asset("avatar_keyframes", "host_variant_1_pastel_blouse_1797904257955_1080x1920.png") or self._rel_asset("avatar_keyframes", "host_variant_1_pastel_blouse_1797904257955.jpg")
        vid_loop = self._rel_asset("video", "_synthetic_test", "idle", "idle_listening_pingpong_25fps.mp4")
        vid_tvc = self._rel_asset("video", "_synthetic_test", "synthetic_raw.mp4") or vid_loop
        prods = self.list_products(payload.shop_id)
        first_prod_id = prods[0].id if prods else None

        targets = [
            {
                "id": t.id or f"tgt_{uuid.uuid4().hex[:6]}",
                "platform": t.platform.value,
                "label": t.label,
                "rtmp_url": t.rtmp_url.strip(),
                "stream_key": (t.stream_key or "").strip(),
                "enabled": t.enabled,
            }
            for t in payload.targets
        ]
        scenes = [
            SceneItem(id="sc_1", name="CẢNH 1", title="MC Chính / Video gốc", kind=SceneKind.HOST_LOOP, media_path=img_host1 or vid_loop, duration_sec=20, auto_pin_product_id=first_prod_id, order_index=0),
            SceneItem(id="sc_2", name="CẢNH 2", title="MC Biến thể / Cận cảnh", kind=SceneKind.PRODUCT_CLOSEUP, media_path=img_host2 or img_host1, duration_sec=15, order_index=1),
        ]
        banner = (
            BannerConfig()
            if spec.is_vietnamese
            else BannerConfig(
                enabled=True,
                text="LIVE FLASH DEAL • UP TO 50% OFF",
                subtext="Tap the orange bag below to claim voucher",
                badge_text="FLASH SALE",
                position=BannerPosition.BOTTOM_LEFT,
            )
        )
        ai_mode = payload.ai_mode if payload.ai_mode in ("video_hybrid", "ai_voice", "video_only") else "video_hybrid"
        ai_host = AiHostConfig(mode=ai_mode, voice_id=spec.default_voice)
        with self._lock:
            self._conn.execute(
                """INSERT INTO streams(id, name, shop_id, region, status, resolution, fps, auto_schedule_enabled, schedule_start_hm, schedule_end_hm, auto_rotate_sec, targets_json, scenes_json, active_scene_id, banner_json, tvc_json, ai_host_json, active_pinned_product_id, dry_run, last_error, metrics_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    sid, payload.name.strip(), payload.shop_id, spec.code, StreamStatus.SCHEDULED.value if payload.auto_schedule_enabled else StreamStatus.DRAFT.value,
                    payload.resolution, 25, int(payload.auto_schedule_enabled), payload.schedule_start_hm, payload.schedule_end_hm, 30,
                    json.dumps(targets), json.dumps([s.model_dump() for s in scenes]), scenes[0].id,
                    banner.model_dump_json(), TvcConfig(media_path=vid_tvc).model_dump_json(),
                    ai_host.model_dump_json(), first_prod_id, int(payload.dry_run), "",
                    StreamRuntimeMetrics(active_scene_name=scenes[0].name).model_dump_json(),
                ),
            )
            self._conn.commit()
            return self.get_stream(sid)  # type: ignore[return-value]

    def patch_stream(self, stream_id: str, patch: LiveStreamPatchInput) -> LiveStreamChannel | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM streams WHERE id = ?", (stream_id,)).fetchone()
            if not row:
                return None

            existing_targets = {t["id"]: t for t in json.loads(row["targets_json"])}
            if patch.targets is not None:
                merged_targets = []
                for t in patch.targets:
                    tid = t.id or f"tgt_{uuid.uuid4().hex[:6]}"
                    old = existing_targets.get(tid, {})
                    key = old.get("stream_key", "") if t.stream_key is None else t.stream_key.strip()
                    merged_targets.append({
                        "id": tid, "platform": t.platform.value, "label": t.label,
                        "rtmp_url": t.rtmp_url.strip(), "stream_key": key, "enabled": t.enabled,
                    })
                targets_json = json.dumps(merged_targets)
            else:
                targets_json = row["targets_json"]

            cur_region = row["region"] if "region" in row.keys() else "VN"
            new_region = get_region_spec(patch.region).code if patch.region is not None else cur_region

            self._conn.execute(
                """UPDATE streams SET name=?, shop_id=?, region=?, resolution=?, auto_schedule_enabled=?, schedule_start_hm=?, schedule_end_hm=?,
                   auto_rotate_sec=?, targets_json=?, scenes_json=?, active_scene_id=?, banner_json=?, tvc_json=?, ai_host_json=?,
                   active_pinned_product_id=?, dry_run=? WHERE id=?""",
                (
                    patch.name.strip() if patch.name is not None else row["name"],
                    patch.shop_id if patch.shop_id is not None else row["shop_id"],
                    new_region,
                    patch.resolution if patch.resolution is not None else row["resolution"],
                    int(patch.auto_schedule_enabled) if patch.auto_schedule_enabled is not None else row["auto_schedule_enabled"],
                    patch.schedule_start_hm if patch.schedule_start_hm is not None else row["schedule_start_hm"],
                    patch.schedule_end_hm if patch.schedule_end_hm is not None else row["schedule_end_hm"],
                    patch.auto_rotate_sec if patch.auto_rotate_sec is not None else row["auto_rotate_sec"],
                    targets_json,
                    json.dumps([s.model_dump() for s in patch.scenes]) if patch.scenes is not None else row["scenes_json"],
                    patch.active_scene_id if patch.active_scene_id is not None else row["active_scene_id"],
                    patch.banner.model_dump_json() if patch.banner is not None else row["banner_json"],
                    patch.tvc.model_dump_json() if patch.tvc is not None else row["tvc_json"],
                    patch.ai_host.model_dump_json() if patch.ai_host is not None else row["ai_host_json"],
                    patch.active_pinned_product_id if patch.active_pinned_product_id is not None else row["active_pinned_product_id"],
                    int(patch.dry_run) if patch.dry_run is not None else row["dry_run"],
                    stream_id,
                ),
            )
            self._conn.commit()
            return self.get_stream(stream_id)

    def set_stream_runtime(self, stream_id: str, status: StreamStatus, metrics: StreamRuntimeMetrics | None = None, last_error: str | None = None, active_scene_id: str | None = None) -> None:
        with self._lock:
            row = self._conn.execute("SELECT metrics_json, last_error, active_scene_id FROM streams WHERE id = ?", (stream_id,)).fetchone()
            if not row:
                return
            self._conn.execute(
                "UPDATE streams SET status=?, metrics_json=?, last_error=?, active_scene_id=? WHERE id=?",
                (
                    status.value,
                    metrics.model_dump_json() if metrics is not None else row["metrics_json"],
                    last_error if last_error is not None else row["last_error"],
                    active_scene_id if active_scene_id is not None else row["active_scene_id"],
                    stream_id,
                ),
            )
            self._conn.commit()

    def delete_stream(self, stream_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM streams WHERE id = ?", (stream_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def _row_to_stream(self, r: sqlite3.Row) -> LiveStreamChannel:
        raw_targets = json.loads(r["targets_json"])
        targets = [
            StreamTarget(
                id=t["id"], platform=PlatformType(t["platform"]), label=t["label"], rtmp_url=t.get("rtmp_url", ""),
                enabled=bool(t.get("enabled", True)), has_key=bool(t.get("stream_key")),
                masked_key=mask_stream_key(t.get("stream_key")),
            )
            for t in raw_targets
        ]
        scenes = [SceneItem(**s) for s in json.loads(r["scenes_json"])]
        banner = BannerConfig(**json.loads(r["banner_json"])) if r["banner_json"] else BannerConfig()
        tvc = TvcConfig(**json.loads(r["tvc_json"])) if r["tvc_json"] else TvcConfig()
        ai_host = AiHostConfig(**json.loads(r["ai_host_json"])) if r["ai_host_json"] else AiHostConfig()
        metrics = StreamRuntimeMetrics(**json.loads(r["metrics_json"])) if r["metrics_json"] else StreamRuntimeMetrics()
        return LiveStreamChannel(
            id=r["id"], name=r["name"], shop_id=r["shop_id"],
            region=r["region"] if "region" in r.keys() else "VN",
            status=StreamStatus(r["status"]),
            resolution=r["resolution"], fps=r["fps"], auto_schedule_enabled=bool(r["auto_schedule_enabled"]),
            schedule_start_hm=r["schedule_start_hm"], schedule_end_hm=r["schedule_end_hm"], auto_rotate_sec=r["auto_rotate_sec"],
            targets=targets, scenes=scenes, active_scene_id=r["active_scene_id"], banner=banner, tvc=tvc,
            ai_host=ai_host, active_pinned_product_id=r["active_pinned_product_id"], dry_run=bool(r["dry_run"]),
            last_error=r["last_error"], metrics=metrics,
        )

    # ------------------------------------------------------------------ REPLY RULES & COMMENTS
    def list_reply_rules(self, shop_id: str | None = None) -> list[VideoReplyRule]:
        with self._lock:
            q = "SELECT * FROM reply_rules WHERE shop_id = ? ORDER BY rowid" if shop_id else "SELECT * FROM reply_rules ORDER BY rowid"
            rows = self._conn.execute(q, (shop_id,) if shop_id else ()).fetchall()
            return [
                VideoReplyRule(
                    id=r["id"], shop_id=r["shop_id"], name=r["name"], keywords=json.loads(r["keywords_json"]),
                    priority=r["priority"], reply_mode=ReplyMode(r["reply_mode"]), video_clip_path=r["video_clip_path"],
                    spoken_template=r["spoken_template"], chat_template=r["chat_template"],
                    auto_pin_product_id=r["auto_pin_product_id"], enabled=bool(r["enabled"]),
                )
                for r in rows
            ]

    def upsert_reply_rule(self, rule: VideoReplyRule) -> VideoReplyRule:
        rid = rule.id or f"rule_{uuid.uuid4().hex[:8]}"
        rule.id = rid
        with self._lock:
            self._conn.execute(
                """INSERT INTO reply_rules(id, shop_id, name, keywords_json, priority, reply_mode, video_clip_path, spoken_template, chat_template, auto_pin_product_id, enabled)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, keywords_json=excluded.keywords_json, priority=excluded.priority,
                   reply_mode=excluded.reply_mode, video_clip_path=excluded.video_clip_path, spoken_template=excluded.spoken_template,
                   chat_template=excluded.chat_template, auto_pin_product_id=excluded.auto_pin_product_id, enabled=excluded.enabled""",
                (
                    rid, rule.shop_id, rule.name, json.dumps(dedup_preserve(rule.keywords)), rule.priority,
                    rule.reply_mode.value, rule.video_clip_path, rule.spoken_template, rule.chat_template,
                    rule.auto_pin_product_id, int(rule.enabled),
                ),
            )
            self._conn.commit()
            return rule

    def delete_reply_rule(self, rule_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM reply_rules WHERE id = ?", (rule_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def add_comment(self, comment: UnifiedComment) -> UnifiedComment:
        with self._lock:
            self._conn.execute(
                """INSERT INTO comments(id, stream_id, platform, username, content, priority, matched_rule_name, matched_product_id, reply_mode, chat_reply, spoken_reply, guardrails_verdict, latency_ms, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    comment.id, comment.stream_id, comment.platform.value, comment.username, comment.content,
                    comment.priority, comment.matched_rule_name, comment.matched_product_id, comment.reply_mode.value,
                    comment.chat_reply, comment.spoken_reply, comment.guardrails_verdict, comment.latency_ms, comment.created_at,
                ),
            )
            self._conn.commit()
            return comment

    def list_comments(self, stream_id: str | None = None, limit: int = 80) -> list[UnifiedComment]:
        with self._lock:
            if stream_id:
                rows = self._conn.execute("SELECT * FROM comments WHERE stream_id = ? ORDER BY created_at DESC LIMIT ?", (stream_id, limit)).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM comments ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            return [
                UnifiedComment(
                    id=r["id"], stream_id=r["stream_id"], platform=PlatformType(r["platform"]),
                    username=r["username"], content=r["content"], priority=r["priority"],
                    matched_rule_name=r["matched_rule_name"], matched_product_id=r["matched_product_id"],
                    reply_mode=ReplyMode(r["reply_mode"]), chat_reply=r["chat_reply"],
                    spoken_reply=r["spoken_reply"], guardrails_verdict=r["guardrails_verdict"],
                    latency_ms=r["latency_ms"], created_at=r["created_at"],
                )
                for r in rows
            ]
