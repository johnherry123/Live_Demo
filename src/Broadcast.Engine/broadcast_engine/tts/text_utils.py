"""Tiện ích văn bản tiếng Việt dùng chung: đếm âm tiết, ước lượng thời lượng, tách câu 3-5 s."""
from __future__ import annotations

import re

#: Tốc độ nói trung bình ~4.5 âm tiết/giây (SyntheticTts và ước lượng độ dài câu).
SYLLABLES_PER_SECOND = 4.5

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_SENT_END = re.compile(r"(?<=[.!?…;])\s+")
_CLAUSE = re.compile(r"(?<=[,:—–])\s+")


def count_syllables(text: str) -> int:
    """Tiếng Việt đơn âm tiết: mỗi từ cách nhau bởi khoảng trắng/dấu gạch = 1 âm tiết."""
    return len(_WORD.findall(text))


def estimate_speech_seconds(text: str, syllables_per_second: float = SYLLABLES_PER_SECOND) -> float:
    return count_syllables(text) / syllables_per_second


def split_script(text: str, min_seconds: float = 3.0, max_seconds: float = 5.0,
                 syllables_per_second: float = SYLLABLES_PER_SECOND) -> list[tuple[str, float]]:
    """Tách kịch bản thành các câu dài ~3-5 s (ước lượng theo âm tiết).

    1. cắt theo dấu kết câu; 2. gộp các câu ngắn liền kề (<min) tới tối đa ``max``;
    3. câu dài hơn ``max`` được cắt tại dấu phẩy rồi tại ranh giới từ.
    Trả về danh sách ``(văn bản, thời lượng ước lượng giây)``.
    """
    max_syll = max(1, int(max_seconds * syllables_per_second))
    min_syll = max(1, int(min_seconds * syllables_per_second))

    pieces: list[str] = []
    for sent in (s.strip() for s in _SENT_END.split(text.strip()) if s.strip()):
        if count_syllables(sent) <= max_syll:
            pieces.append(sent)
            continue
        cur = ""
        for clause in (c.strip() for c in _CLAUSE.split(sent) if c.strip()):
            cand = f"{cur} {clause}".strip()
            if cur and count_syllables(cand) > max_syll:
                pieces.append(cur)
                cur = clause
            else:
                cur = cand
            while count_syllables(cur) > max_syll:  # mệnh đề vẫn quá dài -> cắt theo từ
                words = cur.split()
                head: list[str] = []
                while words and count_syllables(" ".join(head + [words[0]])) <= max_syll:
                    head.append(words.pop(0))
                if not head:  # từ đơn dài bất thường
                    head.append(words.pop(0))
                pieces.append(" ".join(head))
                cur = " ".join(words)
        if cur:
            pieces.append(cur)

    merged: list[str] = []
    for p in pieces:
        if merged and count_syllables(merged[-1]) < min_syll and \
                count_syllables(merged[-1]) + count_syllables(p) <= max_syll:
            merged[-1] = f"{merged[-1]} {p}"
        else:
            merged.append(p)
    return [(m, estimate_speech_seconds(m, syllables_per_second)) for m in merged]
