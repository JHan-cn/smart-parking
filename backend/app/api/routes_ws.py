"""WebSocket 实时通道：道闸状态、缴费、车辆进出事件秒级推送。

路由总览（无 /api 前缀）：
- WS /ws/live  长连接实时推送：连上先发全量快照，之后持续推送事件，空闲时发心跳

协议说明（客户端收到的 JSON 均为 {"type", ...} 结构）：
- {"type": "snapshot", "data": {overview, gates}, "events": [...]}  连接建立时的初始快照
- {"type": "event", "data": {...}}                                   业务事件增量
- {"type": "ping", "ts": "..."}                                      空闲 20 秒的心跳

鉴权：auth_enabled 时从 Cookie 取访问令牌，缺失或无效直接以 4401 关闭连接；
未开启鉴权（演示模式）则允许匿名连接。
"""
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
    """构造连接建立时的全量快照：运营总览指标 + 全部闸机状态。

    内部单独开 unit_of_work 会话：WebSocket 不走 HTTP 依赖注入，
    且该函数被 asyncio.to_thread 放到线程池执行，
    因此必须自己管理 Session 生命周期，不能复用请求级 get_db。
    """
    with unit_of_work() as db:
        return {"overview": parking.overview(db), "gates": parking.gate_snapshot(db)}


@router.websocket("/ws/live")
async def live(websocket: WebSocket) -> None:
    """WS /ws/live —— 实时数据推送通道。

    生命周期：
    1) 鉴权：auth_enabled 时校验 Cookie 中的访问令牌，失败 close(4401)；
    2) accept 后订阅事件总线（events.bus），拿到一个独立队列；
    3) 先推一次 snapshot（含最近 15 条历史事件，避免前端首屏空白）；
    4) 循环等待队列事件：有事件立即推 event，20 秒无事件则推 ping 心跳，
       借此让客户端与服务端都能感知连接是否还活着；
    5) 断开或异常时在 finally 里 unsubscribe，防止队列泄漏。

    说明：数据库快照通过 asyncio.to_thread 放到线程池执行，
    避免同步 ORM 查询阻塞事件循环，影响其他并发连接。
    """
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