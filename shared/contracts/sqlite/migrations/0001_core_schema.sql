-- =====================================================================
-- 0001_core_schema.sql
-- SRS v3.0 §6.1 — Lược đồ SQLite lõi (5 bảng bắt buộc + live_sessions).
-- Quy ước:
--   * Thời gian = epoch milliseconds (INTEGER, UTC).
--   * Tiền tệ   = VND, số nguyên (không dùng REAL).
--   * Cột *_json = JSON hợp lệ (json_valid) và đúng kiểu gốc; cấu trúc chi
--     tiết được định nghĩa tại /shared/contracts/schemas/db/*.schema.json.
--   * Mọi secret (Stream Key, cookie) KHÔNG được lưu trong DB.
-- Runner (C# & Python) bật sẵn: PRAGMA foreign_keys = ON.
-- =====================================================================

-- ---------------------------------------------------------------------
-- shop_profiles: mỗi gian hàng = 1 phiên WebView2 cô lập (Cookie + Proxy)
-- ---------------------------------------------------------------------
CREATE TABLE shop_profiles (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_name         TEXT    NOT NULL CHECK (length(trim(shop_name)) > 0),
    -- Định danh gian hàng, trùng với avpkg manifest.bound_shop_id. VD: shopee_vn_882910
    shopee_uid        TEXT    NOT NULL UNIQUE CHECK (shopee_uid GLOB 'shopee_vn_[0-9]*'),
    -- Thư mục UserDataFolder riêng của WebView2 -> cô lập tuyệt đối Cookie/Cache.
    webview_data_dir  TEXT    NOT NULL UNIQUE CHECK (length(trim(webview_data_dir)) > 0),
    -- http://host:port | https://host:port | socks5://[user:pass@]host:port ; NULL = đi thẳng.
    proxy_uri         TEXT    CHECK (proxy_uri IS NULL
                                     OR proxy_uri GLOB 'http://?*'
                                     OR proxy_uri GLOB 'https://?*'
                                     OR proxy_uri GLOB 'socks5://?*'),
    status            TEXT    NOT NULL DEFAULT 'LOGIN_REQUIRED'
                              CHECK (status IN ('LOGIN_REQUIRED','ACTIVE','SUSPENDED','ARCHIVED')),
    created_at        INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)),
    updated_at        INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER))
);

-- ---------------------------------------------------------------------
-- avatars: 1-Shop-1-Unique-Avatar (FR-S1.1.3)
--   * shop_id UNIQUE      -> mỗi shop đúng 1 avatar.
--   * face_hash UNIQUE    -> không thể gán cùng một gương mặt cho 2 shop.
-- ---------------------------------------------------------------------
CREATE TABLE avatars (
    id               TEXT    PRIMARY KEY CHECK (id GLOB '[a-z]*' AND length(id) BETWEEN 3 AND 64), -- = manifest.avatar_id
    shop_id          INTEGER NOT NULL UNIQUE REFERENCES shop_profiles(id) ON DELETE CASCADE,
    avpkg_path       TEXT    NOT NULL CHECK (length(trim(avpkg_path)) > 0),
    engine_type      TEXT    NOT NULL DEFAULT 'musetalk_v15_fp16'
                             CHECK (engine_type IN ('musetalk_v15_fp16','ditto_trt','ultralight_onnx')),
    voice_ref_wav    TEXT,   -- đường dẫn WAV mẫu 15-30s cho Instant Voice Cloning (VieNeu-TTS)
    face_hash        TEXT    NOT NULL UNIQUE CHECK (length(face_hash) = 64 AND face_hash NOT GLOB '*[^0-9a-f]*'), -- sha256 hex
    manifest_version TEXT    NOT NULL DEFAULT '1.0',
    created_at       INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER))
);

-- ---------------------------------------------------------------------
-- products_sku: giỏ hàng live đồng bộ từ Shopee + dữ liệu tra cứu xác định
-- ---------------------------------------------------------------------
CREATE TABLE products_sku (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id             INTEGER NOT NULL REFERENCES shop_profiles(id) ON DELETE CASCADE,
    -- Số thứ tự ghim trong giỏ live (1-based). KHÔNG unique: seller đổi thứ tự có thể
    -- tạo xung đột tạm thời khi upsert; tính duy nhất do SalesBrain/CdpBridge bảo đảm.
    pin_index           INTEGER NOT NULL CHECK (pin_index >= 1),
    shopee_item_id      INTEGER NOT NULL,
    product_name        TEXT    NOT NULL CHECK (length(trim(product_name)) > 0),
    -- Danh sách alias khách hay gọi: ["áo thun polo","polo basic"]
    aliases_json        TEXT    NOT NULL DEFAULT '[]'
                                CHECK (json_valid(aliases_json) AND json_type(aliases_json) = 'array'),
    live_price          INTEGER NOT NULL CHECK (live_price >= 0),     -- VND, giá hiển thị live
    -- {"synced_at_ms":..., "variants":[{"model_id":..,"color":..,"size":..,"stock":..,"price_vnd":..}]}
    variants_stock_json TEXT    NOT NULL DEFAULT '{"synced_at_ms":0,"variants":[]}'
                                CHECK (json_valid(variants_stock_json) AND json_type(variants_stock_json) = 'object'),
    -- Ma trận size_chart_rules (NULL nếu sản phẩm không có size)
    size_rules_json     TEXT    CHECK (size_rules_json IS NULL
                                       OR (json_valid(size_rules_json) AND json_type(size_rules_json) = 'object')),
    -- {"entries":[{"key":"ghi_tan","media_path":"assets/..","media_type":"VIDEO"}]}
    broll_map_json      TEXT    NOT NULL DEFAULT '{"entries":[]}'
                                CHECK (json_valid(broll_map_json) AND json_type(broll_map_json) = 'object'),
    is_active           INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    synced_at           INTEGER,
    created_at          INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)),
    updated_at          INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)),
    UNIQUE (shop_id, shopee_item_id)
);
CREATE INDEX ix_products_sku_shop_pin ON products_sku (shop_id, pin_index);

-- ---------------------------------------------------------------------
-- product_scripts: kịch bản gốc (variant_no = 0) + 3-4 biến thể chống lặp
-- ---------------------------------------------------------------------
CREATE TABLE product_scripts (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    sku_id               INTEGER NOT NULL REFERENCES products_sku(id) ON DELETE CASCADE,
    variant_no           INTEGER NOT NULL CHECK (variant_no BETWEEN 0 AND 4),
    script_text          TEXT    NOT NULL CHECK (length(trim(script_text)) > 0),
    -- Văn nói đã chuẩn hoá cho TTS (số/ký hiệu -> chữ). NULL = chưa chuẩn hoá.
    tts_text_normalized  TEXT,
    -- sha256(tts_text_normalized): đổi text => cache PCM cũ vô hiệu.
    text_sha256          TEXT    CHECK (text_sha256 IS NULL OR length(text_sha256) = 64),
    cached_pcm_path      TEXT,
    pcm_duration_ms      INTEGER CHECK (pcm_duration_ms IS NULL OR pcm_duration_ms > 0),
    created_at           INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)),
    updated_at           INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)),
    UNIQUE (sku_id, variant_no)
);

-- ---------------------------------------------------------------------
-- live_sessions: 1 hàng / 1 lần bấm Live (khoá ngoại cho comment_logs)
-- ---------------------------------------------------------------------
CREATE TABLE live_sessions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id            INTEGER NOT NULL REFERENCES shop_profiles(id) ON DELETE CASCADE,
    shopee_session_id  TEXT,                       -- session id phòng live do Shopee cấp (bắt qua CDP)
    rtmp_host          TEXT,                       -- chỉ lưu host để chẩn đoán; KHÔNG lưu stream key
    status             TEXT    NOT NULL DEFAULT 'CREATED'
                               CHECK (status IN ('CREATED','STARTING','LIVE','RECONNECTING','ENDED','FAILED')),
    started_at         INTEGER,
    ended_at           INTEGER,
    end_reason         TEXT,
    created_at         INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)),
    CHECK (ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at)
);
CREATE INDEX ix_live_sessions_shop ON live_sessions (shop_id, created_at);

-- ---------------------------------------------------------------------
-- comment_logs: nhật ký bình luận + phân tầng ưu tiên + độ trễ phản hồi
-- ---------------------------------------------------------------------
CREATE TABLE comment_logs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id        INTEGER NOT NULL REFERENCES live_sessions(id) ON DELETE CASCADE,
    trace_id          TEXT    NOT NULL UNIQUE,     -- vd cmt_20261222_00918; xuyên suốt C# -> IPC -> Python
    viewer_name       TEXT    NOT NULL,
    raw_text          TEXT    NOT NULL,
    priority_tier     TEXT    NOT NULL CHECK (priority_tier IN ('P0','P1','P2','IGNORE')),
    matched_sku_id    INTEGER REFERENCES products_sku(id) ON DELETE SET NULL,  -- thống kê mật độ theo mã ghim
    guardrail_verdict TEXT    NOT NULL DEFAULT 'NOT_EVALUATED'
                              CHECK (guardrail_verdict IN ('NOT_EVALUATED','PASS','BLOCKED_INJECTION',
                                     'BLOCKED_PRICE_MISMATCH','BLOCKED_BANNED_KEYWORD',
                                     'BLOCKED_SIZE_MISMATCH','BLOCKED_STOCK_MISMATCH','BLOCKED_SCHEMA')),
    ai_spoken_reply   TEXT,
    ai_chat_reply     TEXT,
    latency_ms        INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
    created_at        INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER))
);
CREATE INDEX ix_comment_logs_session_time ON comment_logs (session_id, created_at);
CREATE INDEX ix_comment_logs_sku          ON comment_logs (matched_sku_id) WHERE matched_sku_id IS NOT NULL;

-- ---------------------------------------------------------------------
-- Trigger tự cập nhật updated_at (recursive_triggers mặc định OFF -> an toàn)
-- ---------------------------------------------------------------------
CREATE TRIGGER trg_shop_profiles_touch AFTER UPDATE ON shop_profiles
WHEN NEW.updated_at = OLD.updated_at
BEGIN
    UPDATE shop_profiles SET updated_at = CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER) WHERE id = NEW.id;
END;

CREATE TRIGGER trg_products_sku_touch AFTER UPDATE ON products_sku
WHEN NEW.updated_at = OLD.updated_at
BEGIN
    UPDATE products_sku SET updated_at = CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER) WHERE id = NEW.id;
END;

CREATE TRIGGER trg_product_scripts_touch AFTER UPDATE ON product_scripts
WHEN NEW.updated_at = OLD.updated_at
BEGIN
    UPDATE product_scripts SET updated_at = CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER) WHERE id = NEW.id;
END;
