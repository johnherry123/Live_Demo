-- =====================================================================
-- 0002_runtime_support.sql
-- Bảng hỗ trợ runtime bắt buộc bởi SRS nhưng không liệt kê ở §6.1:
--   * filler_templates / filler_audios : Zero-Latency Filler Audio (FR-S2.3.2)
--   * guardrail_keywords               : Output Validator Guardrails (FR-S4.4)
-- =====================================================================

-- Mẫu câu đệm phản xạ (~1 giây). id chính là `filler_wav_id` trong IPC/LLM schema.
CREATE TABLE filler_templates (
    id         TEXT PRIMARY KEY CHECK (id GLOB '[a-z]*' AND id NOT GLOB '*[^a-z0-9_]*'),
    category   TEXT NOT NULL CHECK (category IN ('CHECK_SIZE','CHECK_PRICE','POLICY','GENERIC')),
    text       TEXT NOT NULL CHECK (length(trim(text)) > 0),   -- văn nói đã chuẩn hoá
    enabled    INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1))
);

-- WAV đã render sẵn theo giọng của từng shop (render ở bước Pre-cache, trước khi Live).
CREATE TABLE filler_audios (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id      INTEGER NOT NULL REFERENCES shop_profiles(id) ON DELETE CASCADE,
    filler_id    TEXT    NOT NULL REFERENCES filler_templates(id) ON DELETE CASCADE,
    wav_path     TEXT    NOT NULL CHECK (length(trim(wav_path)) > 0),
    duration_ms  INTEGER NOT NULL CHECK (duration_ms BETWEEN 200 AND 2500),  -- filler phải ngắn
    voice_hash   TEXT    NOT NULL,                      -- đổi giọng => render lại
    created_at   INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)),
    UNIQUE (shop_id, filler_id)
);

-- Danh sách chặn của Output Validator (chạy trên ĐẦU RA của LLM trước khi TTS) và
-- bộ lọc cú pháp Prompt Injection (chạy trên ĐẦU VÀO bình luận).
CREATE TABLE guardrail_keywords (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    term        TEXT    NOT NULL,
    category    TEXT    NOT NULL CHECK (category IN ('OFF_PLATFORM_CONTACT','OFF_PLATFORM_PAYMENT',
                                                    'ABSOLUTE_CLAIM','PROMPT_INJECTION')),
    -- SUBSTRING: so khớp chuỗi con không phân biệt hoa/thường & dấu (do tầng C# chuẩn hoá);
    -- REGEX    : biểu thức chính quy .NET/ECMAScript tương thích.
    match_type  TEXT    NOT NULL DEFAULT 'SUBSTRING' CHECK (match_type IN ('SUBSTRING','REGEX')),
    applies_to  TEXT    NOT NULL DEFAULT 'BOTH' CHECK (applies_to IN ('INPUT','OUTPUT','BOTH')),
    enabled     INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
    UNIQUE (term, match_type)
);
