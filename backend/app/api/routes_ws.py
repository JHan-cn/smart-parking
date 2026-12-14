"""WebSocket 实时通道：道闸状态、缴费、车辆进出事件秒级推送。"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.deps import ACCESS_COOKIE
from app.core.config import settings
from app.core.security import decode_token
from app.db.session import unit_of_work
from app.services import events, parking

router = APIRouter()
logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 20


def _snapshot() -> dict:
    with unit_of_work() as db:
        return {"overview": parking.overview(db), "gates": parking.gate_snapshot(db)}


@router.websocket("/ws/live")
async def live(websocket: WebSocket) -> None:
    if settings.auth_enabled:
        token = websocket.cookies.get(ACCESS_COOKIE)
        if not token:
            await websocket.close(code=4401)
            return
        try:
            decode_token(token, "access")
        except jwt.InvalidTokenError:
            await websocket.close(code=4401)
            return

    await websocket.accept()
    queue = events.bus.subscribe()
    try:
        snapshot = await asyncio.to_thread(_snapshot)
        await websocket.send_json(
            {"type": "snapshot", "data": snapshot, "events": events.bus.history[-15:]}
        )
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                await websocket.send_json({"type": "event", "data": event})
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping", "ts": datetime.now().isoformat(timespec="seconds")})
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # pragma: no cover
        logger.warning("websocket closed: %s", exc)
    finally:
        events.bus.unsubscribe(queue)
