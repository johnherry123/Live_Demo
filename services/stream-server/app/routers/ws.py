from __future__ import annotations

import asyncio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..core.auth import COOKIE_NAME, auth_enabled, verify_session_token

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/live")
async def websocket_live(ws: WebSocket) -> None:
    if auth_enabled():
        user = verify_session_token(ws.cookies.get(COOKIE_NAME))
        if not user:
            await ws.close(code=4401)
            return
    await ws.accept()
    sup = ws.app.state.supervisor
    q = sup.subscribe_ws()
    try:
        while True:
            try:
                evt = await asyncio.wait_for(q.get(), timeout=15.0)
                await ws.send_json(evt)
            except asyncio.TimeoutError:
                await ws.send_json({"type": "heartbeat"})
    except WebSocketDisconnect:
        pass
    finally:
        sup.unsubscribe_ws(q)
