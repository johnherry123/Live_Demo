"""Xác thực nhẹ bằng Signed HttpOnly Cookie cho Web & WebSocket khi bật BYSTREAM_AUTH_PASS trên VPS."""
from __future__ import annotations

import hashlib
import hmac
import os
import time

COOKIE_NAME = "bystream_session"
SESSION_TTL_SEC = 30 * 24 * 3600


def get_auth_user() -> str:
    return (os.environ.get("BYSTREAM_AUTH_USER") or "admin").strip() or "admin"


def get_auth_pass() -> str:
    return os.environ.get("BYSTREAM_AUTH_PASS") or ""


def auth_enabled() -> bool:
    return bool(get_auth_pass())


def _secret_key() -> bytes:
    pw = get_auth_pass()
    custom = os.environ.get("BYSTREAM_AUTH_SECRET") or ""
    raw = custom if custom else f"bystream-hmac:{pw}"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def verify_credentials(username: str, password: str) -> bool:
    if not auth_enabled():
        return True
    u_ok = hmac.compare_digest((username or "").strip(), get_auth_user())
    p_ok = hmac.compare_digest(password or "", get_auth_pass())
    return u_ok and p_ok


def create_session_token(username: str) -> str:
    exp = int(time.time()) + SESSION_TTL_SEC
    payload = f"{username}|{exp}"
    sig = hmac.new(_secret_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}|{sig}"


def verify_session_token(token: str | None) -> str | None:
    if not auth_enabled():
        return get_auth_user()
    if not token:
        return None
    parts = token.split("|")
    if len(parts) != 3:
        return None
    user, exp_str, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return None
    if exp < int(time.time()):
        return None
    payload = f"{user}|{exp}"
    expected = hmac.new(_secret_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    return user
