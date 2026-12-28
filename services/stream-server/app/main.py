"""Entry point FastAPI Server cho ByStream Center (24/7 Live Streaming & Automation)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hmac
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .core.auth import (
    COOKIE_NAME,
    SESSION_TTL_SEC,
    auth_enabled,
    create_session_token,
    get_auth_pass,
    get_auth_user,
    verify_credentials,
    verify_session_token,
)
from .core.bridge_hub import BridgeHub
from .core.fal_client import FalJobManager
from .core.scheduler import StreamSupervisor
from .core.settings_store import SettingsStore
from .db import Database
from .routers import bridge, fal, products, shops, streams, studio, ws


class _LoginPayload(BaseModel):
    username: str
    password: str


_PUBLIC_PATHS = {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"}


def create_app(data_dir: Path | None = None) -> FastAPI:
    base_dir = data_dir or Path(os.environ.get("BYSTREAM_DATA_DIR", str(Path(__file__).resolve().parents[1] / "data")))
    base_dir.mkdir(parents=True, exist_ok=True)
    db = Database(base_dir / "bystream_center.db")
    supervisor = StreamSupervisor(db, base_dir)
    settings = SettingsStore(base_dir / "settings.json")
    bridge_hub = BridgeHub()
    fal_manager = FalJobManager(settings, supervisor.uploads_dir, supervisor.tts_cache_dir, base_dir / "fal_jobs.json")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        supervisor.attach_loop(asyncio.get_running_loop())
        fal_manager.resume_pending()
        try:
            yield
        finally:
            await supervisor.shutdown()
            db.close()

    app = FastAPI(title="ByStream Center Streaming Server", version="1.0.0", lifespan=lifespan)
    app.state.db = db
    app.state.supervisor = supervisor
    app.state.settings = settings
    app.state.bridge = bridge_hub
    app.state.fal = fal_manager

    @app.middleware("http")
    async def auth_gate(request: Request, call_next):
        if auth_enabled() and request.method != "OPTIONS" and request.url.path.startswith("/api/"):
            if request.url.path not in _PUBLIC_PATHS:
                tok = request.cookies.get(COOKIE_NAME)
                api_key = request.headers.get("x-api-key") or ""
                key_ok = bool(api_key) and hmac.compare_digest(api_key, get_auth_pass())
                bridge_tok = request.headers.get("x-bridge-token") or ""
                bridge_ok = (
                    request.url.path.startswith("/api/bridge/")
                    and bool(bridge_tok)
                    and hmac.compare_digest(bridge_tok, settings.get_bridge_token())
                )
                if not key_ok and not bridge_ok and not verify_session_token(tok):
                    return JSONResponse({"detail": "Vui lòng đăng nhập để sử dụng hệ thống"}, status_code=401)
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, object]:
        all_streams = db.list_streams()
        live_count = sum(1 for s in all_streams if s.status.value == "live")
        return {"ok": True, "service": "bystream-center-server", "streams": len(all_streams), "live_now": live_count}

    @app.get("/api/auth/status")
    def auth_status(request: Request) -> dict[str, object]:
        enabled = auth_enabled()
        if not enabled:
            return {"auth_enabled": False, "authenticated": True, "user": get_auth_user()}
        user = verify_session_token(request.cookies.get(COOKIE_NAME))
        return {"auth_enabled": True, "authenticated": user is not None, "user": user or ""}

    @app.post("/api/auth/login")
    def auth_login(payload: _LoginPayload, request: Request) -> JSONResponse:
        if not verify_credentials(payload.username, payload.password):
            raise HTTPException(status_code=401, detail="Sai tên đăng nhập hoặc mật khẩu")
        tok = create_session_token(get_auth_user())
        res = JSONResponse({"ok": True, "user": get_auth_user()})
        is_https = (request.headers.get("x-forwarded-proto") or request.url.scheme) == "https"
        res.set_cookie(
            key=COOKIE_NAME,
            value=tok,
            max_age=SESSION_TTL_SEC,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )
        return res

    @app.post("/api/auth/logout")
    def auth_logout() -> JSONResponse:
        res = JSONResponse({"ok": True})
        res.delete_cookie(key=COOKIE_NAME, path="/")
        return res

    app.include_router(streams.router)
    app.include_router(products.router)
    app.include_router(shops.router)
    app.include_router(studio.router)
    app.include_router(ws.router)
    app.include_router(bridge.router)
    app.include_router(fal.router)
    return app


app = create_app()
