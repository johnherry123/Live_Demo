"""Kho cấu hình nhỏ dạng JSON (fal.ai API Key, Bridge Token) lưu cạnh database, ghi nguyên tử + khoá luồng."""
from __future__ import annotations

import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._read().get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            data = self._read()
            data[key] = value
            self._write(data)

    # ------------------------------------------------------------ fal.ai
    def get_fal_key(self) -> str:
        return (os.environ.get("FAL_KEY") or str(self.get("fal_key", "") or "")).strip()

    def set_fal_key(self, key: str) -> None:
        self.set("fal_key", key.strip())

    # ------------------------------------------------------------ Bridge
    def get_bridge_token(self) -> str:
        with self._lock:
            data = self._read()
            tok = str(data.get("bridge_token") or "")
            if not tok:
                tok = "bsb_" + secrets.token_urlsafe(24)
                data["bridge_token"] = tok
                self._write(data)
            return tok

    def rotate_bridge_token(self) -> str:
        with self._lock:
            data = self._read()
            tok = "bsb_" + secrets.token_urlsafe(24)
            data["bridge_token"] = tok
            self._write(data)
            return tok


def mask_secret(value: str) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if len(v) <= 8:
        return "•" * len(v)
    return f"{v[:4]}…{v[-4:]}"
