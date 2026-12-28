"""Bridge Hub: hộp thư hai chiều giữa VPS và Chrome Extension chạy trên tab Shopee Live.

- Extension đẩy bình luận thật lên (/api/bridge/sync) -> server khử trùng lặp, phân loại & sinh hành động.
- Hành động (gõ chat trả lời, bấm Ghim sản phẩm) nằm trong outbox, extension lấy về ở lần sync kế tiếp và thực thi trên tab Shopee.
- Có chống spam: giới hạn kích thước outbox, mỗi khách tối đa 1 câu chat/30s, không ghim lặp cùng 1 sản phẩm trong 20s.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict, deque
from typing import Any

CHAT_PER_USER_COOLDOWN_SEC = 30.0
PIN_REPEAT_COOLDOWN_SEC = 20.0
OUTBOX_MAX = 12
SEEN_MAX = 800


class BridgeHub:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._seen: dict[str, OrderedDict[str, float]] = {}
        self._outbox: dict[str, deque[dict[str, Any]]] = {}
        self._stats: dict[str, dict[str, Any]] = {}
        self._last_chat_to_user: dict[tuple[str, str], float] = {}
        self._last_pin: dict[str, tuple[str, float]] = {}
        self.ack_log: deque[dict[str, Any]] = deque(maxlen=60)

    # ---------------------------------------------------------------- dedupe
    def is_new(self, stream_id: str, ext_id: str) -> bool:
        if not ext_id:
            return True
        with self._lock:
            seen = self._seen.setdefault(stream_id, OrderedDict())
            if ext_id in seen:
                return False
            seen[ext_id] = time.time()
            while len(seen) > SEEN_MAX:
                seen.popitem(last=False)
            return True

    # ---------------------------------------------------------------- stats
    def _st(self, stream_id: str) -> dict[str, Any]:
        return self._stats.setdefault(
            stream_id,
            {
                "last_seen_ms": 0,
                "comments_in": 0,
                "chat_queued": 0,
                "pin_queued": 0,
                "acks_ok": 0,
                "acks_failed": 0,
                "last_error": "",
                "extension_version": "",
            },
        )

    def touch(self, stream_id: str, new_comments: int = 0, version: str = "") -> None:
        with self._lock:
            st = self._st(stream_id)
            st["last_seen_ms"] = int(time.time() * 1000)
            st["comments_in"] += new_comments
            if version:
                st["extension_version"] = version

    def stats(self, stream_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._st(stream_id), outbox=len(self._outbox.get(stream_id, ())))

    # ---------------------------------------------------------------- actions
    def push_chat(self, stream_id: str, username: str, text: str, priority: str) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        now = time.time()
        with self._lock:
            key = (stream_id, username.lower())
            if now - self._last_chat_to_user.get(key, 0.0) < CHAT_PER_USER_COOLDOWN_SEC:
                return False
            box = self._outbox.setdefault(stream_id, deque())
            if len(box) >= OUTBOX_MAX:
                return False
            self._last_chat_to_user[key] = now
            action = {"id": f"act_{uuid.uuid4().hex[:8]}", "type": "chat", "text": text[:140], "priority": priority}
            if priority == "P0":
                box.appendleft(action)
            else:
                box.append(action)
            self._st(stream_id)["chat_queued"] += 1
            return True

    def push_pin(self, stream_id: str, product_id: str, pin_index: int, product_name: str) -> bool:
        now = time.time()
        with self._lock:
            last = self._last_pin.get(stream_id)
            if last and last[0] == product_id and now - last[1] < PIN_REPEAT_COOLDOWN_SEC:
                return False
            box = self._outbox.setdefault(stream_id, deque())
            if len(box) >= OUTBOX_MAX:
                return False
            self._last_pin[stream_id] = (product_id, now)
            box.append(
                {"id": f"act_{uuid.uuid4().hex[:8]}", "type": "pin", "pin_index": int(pin_index), "product_name": product_name}
            )
            self._st(stream_id)["pin_queued"] += 1
            return True

    def drain(self, stream_id: str, limit: int = 3) -> list[dict[str, Any]]:
        with self._lock:
            box = self._outbox.setdefault(stream_id, deque())
            out: list[dict[str, Any]] = []
            while box and len(out) < limit:
                out.append(box.popleft())
            return out

    def ack(self, stream_id: str, action_id: str, ok: bool, detail: str = "") -> None:
        with self._lock:
            st = self._st(stream_id)
            if ok:
                st["acks_ok"] += 1
            else:
                st["acks_failed"] += 1
                st["last_error"] = detail[:200]
            self.ack_log.appendleft(
                {"stream_id": stream_id, "action_id": action_id, "ok": ok, "detail": detail[:200], "at": int(time.time() * 1000)}
            )
