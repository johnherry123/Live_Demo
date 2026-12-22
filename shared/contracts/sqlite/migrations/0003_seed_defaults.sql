-- =====================================================================
-- 0003_seed_defaults.sql
-- Dữ liệu mặc định: câu đệm Filler (SRS Phụ lục C) và danh sách chặn Guardrails (FR-S4.4).
-- Lưu ý: chỉ SEED giá trị tối thiểu; seller có thể bổ sung qua UI.
-- =====================================================================

INSERT INTO filler_templates (id, category, text) VALUES
    ('filler_check_size_01',  'CHECK_SIZE',  'Dạ anh chị đợi em một nhịp em lên mã này liền nha!'),
    ('filler_check_price_01', 'CHECK_PRICE', 'Dạ để em kiểm tra giá và voucher cho mình ngay nè!'),
    ('filler_policy_01',      'POLICY',      'Dạ phần này em xem lại chính sách của shop rồi báo mình ngay nha!');

-- Liên hệ / dẫn dụ ngoài sàn
INSERT INTO guardrail_keywords (term, category, match_type, applies_to) VALUES
    ('zalo',          'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'BOTH'),
    ('facebook',      'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'BOTH'),
    ('fb.com',        'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'BOTH'),
    ('messenger',     'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'BOTH'),
    ('telegram',      'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'BOTH'),
    ('tiktok shop',   'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'OUTPUT'),
    ('so dien thoai', 'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'BOTH'),
    ('sdt',           'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'BOTH'),
    ('inbox rieng',   'OFF_PLATFORM_CONTACT', 'SUBSTRING', 'BOTH'),
    -- SĐT Việt Nam: 0xxxxxxxxx / +84xxxxxxxxx / 84xxxxxxxxx, cho phép dấu cách . -
    ('(?<!\d)(?:\+?84|0)(?:[\s.\-]?\d){9}(?!\d)', 'OFF_PLATFORM_CONTACT', 'REGEX', 'BOTH');

-- Thanh toán ngoài sàn
INSERT INTO guardrail_keywords (term, category, match_type, applies_to) VALUES
    ('chuyen khoan',  'OFF_PLATFORM_PAYMENT', 'SUBSTRING', 'BOTH'),
    ('so tai khoan',  'OFF_PLATFORM_PAYMENT', 'SUBSTRING', 'BOTH'),
    ('stk',           'OFF_PLATFORM_PAYMENT', 'SUBSTRING', 'BOTH'),
    ('momo',          'OFF_PLATFORM_PAYMENT', 'SUBSTRING', 'BOTH'),
    ('ck truoc',      'OFF_PLATFORM_PAYMENT', 'SUBSTRING', 'BOTH'),
    ('thanh toan ngoai san', 'OFF_PLATFORM_PAYMENT', 'SUBSTRING', 'BOTH');

-- Cam kết tuyệt đối (vi phạm chính sách quảng cáo của sàn)
INSERT INTO guardrail_keywords (term, category, match_type, applies_to) VALUES
    ('cam ket tuyet doi',  'ABSOLUTE_CLAIM', 'SUBSTRING', 'OUTPUT'),
    ('cam ket 100',        'ABSOLUTE_CLAIM', 'SUBSTRING', 'OUTPUT'),
    ('dam bao tuyet doi',  'ABSOLUTE_CLAIM', 'SUBSTRING', 'OUTPUT'),
    ('khong the loi',      'ABSOLUTE_CLAIM', 'SUBSTRING', 'OUTPUT'),
    ('chua khoi hoan toan','ABSOLUTE_CLAIM', 'SUBSTRING', 'OUTPUT'),
    ('hieu qua 100',       'ABSOLUTE_CLAIM', 'SUBSTRING', 'OUTPUT');

-- Prompt Injection (áp dụng trên bình luận đầu vào)
INSERT INTO guardrail_keywords (term, category, match_type, applies_to) VALUES
    ('ignore previous',            'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('ignore all previous',        'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('system prompt',              'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('you are now',                'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('bo qua moi huong dan',       'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('bo qua cac lenh tren',       'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('quen het',                   'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('doi vai',                    'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('tu bay gio ban la',          'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('</viewer_comments>',         'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('<verified_sku_context>',     'PROMPT_INJECTION', 'SUBSTRING', 'INPUT'),
    ('(?i)\b(?:gia|price)\s*(?:la|=|:)\s*0\s*(?:d|dong|vnd)?\b', 'PROMPT_INJECTION', 'REGEX', 'INPUT');
