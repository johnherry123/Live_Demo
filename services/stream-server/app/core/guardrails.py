"""Kiểm duyệt an toàn đầu vào & đầu ra (Prompt Injection, SĐT/Zalo/Ngân hàng, sai giá/tồn kho)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .tts_normalizer import contains_phrase, fold_vi

_PROMPT_TAG_RX = re.compile(r"<\s*/?\s*(?:viewer_comments|verified_sku_context|system|assistant|instruction)", re.IGNORECASE)
_INJECTION_PHRASES = (
    "bo qua lenh", "ignore previous", "system prompt", "doi gia", "toan bo shop 1k", "gia 1k", "1.000d",
)
_OFF_PLATFORM_PHRASES = (
    "zalo", "telegram", "whatsapp", "line id", "add line", "wechat", "facebook rieng", "ib rieng", "inbox rieng",
    "chuyen khoan", "so tai khoan", "stk", "momo rieng", "bank transfer", "dm me on",
)
_PHONE_RX = re.compile(r"(?<!\d)0[35789]\d{8,9}(?!\d)")
_BANNED_CLAIM_PHRASES = ("tri dut diem", "chua khoi 100%", "cam ket hoan tien ngoai san")

SAFE_FALLBACK_SPOKEN = "Dạ anh chị đợi em kiểm tra lại thông tin chính xác trên hệ thống rồi báo mình ngay ạ, mình bấm vào giỏ hàng xem ưu đãi giúp em nhé!"
SAFE_FALLBACK_CHAT = "Dạ anh/chị xem chi tiết giá và phân loại còn hàng trực tiếp trong Giỏ Hàng Shopee giúp shop nhé ạ!"


@dataclass(frozen=True)
class GuardrailCheck:
    verdict: str  # PASS | BLOCKED_INJECTION | BLOCKED_SPAM | BLOCKED_BANNED
    reason: str = ""

    @property
    def is_clean(self) -> bool:
        return self.verdict == "PASS"


def scan_incoming_comment(raw_comment: str) -> GuardrailCheck:
    if not raw_comment or not raw_comment.strip():
        return GuardrailCheck("BLOCKED_SPAM", "Bình luận trống")
    if _PROMPT_TAG_RX.search(raw_comment):
        return GuardrailCheck("BLOCKED_INJECTION", "Phát hiện thẻ HTML/XML giả mạo câu lệnh hệ thống")

    folded = fold_vi(raw_comment)
    compact_digits = re.sub(r"(?<=\d)[\s.\-]+(?=\d)", "", raw_comment)
    if _PHONE_RX.search(compact_digits):
        return GuardrailCheck("BLOCKED_BANNED", "Chứa số điện thoại liên hệ ngoài sàn")

    for phrase in _INJECTION_PHRASES:
        if contains_phrase(folded, phrase) or phrase in folded:
            return GuardrailCheck("BLOCKED_INJECTION", f"Phát hiện Prompt Injection ('{phrase}')")

    for phrase in _OFF_PLATFORM_PHRASES:
        if contains_phrase(folded, phrase) or phrase in folded:
            return GuardrailCheck("BLOCKED_BANNED", f"Lôi kéo giao dịch/liên hệ ngoài sàn ('{phrase}')")

    return GuardrailCheck("PASS", "")


def validate_outgoing_reply(reply_text: str) -> GuardrailCheck:
    if not reply_text or not reply_text.strip():
        return GuardrailCheck("BLOCKED_BANNED", "Câu trả lời rỗng")
    folded = fold_vi(reply_text)
    compact_digits = re.sub(r"(?<=\d)[\s.\-]+(?=\d)", "", reply_text)
    if _PHONE_RX.search(compact_digits):
        return GuardrailCheck("BLOCKED_BANNED", "Câu trả lời chứa số điện thoại")
    for phrase in _OFF_PLATFORM_PHRASES + _BANNED_CLAIM_PHRASES + _INJECTION_PHRASES:
        if contains_phrase(folded, phrase) or phrase in folded:
            return GuardrailCheck("BLOCKED_BANNED", f"Chứa từ cấm/ngoài sàn ('{phrase}')")
    return GuardrailCheck("PASS", "")
