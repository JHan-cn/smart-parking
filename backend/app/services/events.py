"""进程内事件总线：业务线程发布 → WebSocket 协程消费，并持久化到 system_events。"""
from __future__ import annotations

import asyncio
import logging
import threading
from collections import deque
from datetime import datetime
from typing import Any, Deque, Dict, Optional, Set

from sqlalchemy.orm import Session

from app.db.models import SystemEvent

logger = logging.getLogger(__name__)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") if dt else None


class EventBus:
    def __init__(self, history: int = 100) -> None:
        self._queues: Set[asyncio.Queue] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = threading.Lock()
        self._history: Deque[Dict[str, Any]] = deque(maxlen=history)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self._lock:
            self._queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._queues.discard(queue)

    @property
    def history(self) -> list[Dict[str, Any]]:
        return list(self._history)

    def publish(self, event: Dict[str, Any]) -> None:
        event.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
        with self._lock:
            self._history.append(event)
            queues = list(self._queues)
            loop = self._loop
        if not queues:
            return
        for queue in queues:
            try:
                if loop and loop.is_running():
                    loop.call_soon_threadsafe(self._safe_put, queue, event)
                else:
                    queue.put_nowait(event)
            except Exception:  # pragma: no cover
                pass

    @staticmethod
    def _safe_put(queue: asyncio.Queue, event: Dict[str, Any]) -> None:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            try:
                queue.get_nowait()
                queue.put_nowait(event)
            except Exception:
                pass


bus = EventBus()


def emit(
    db: Session,
    *,
    type: str,
    title: str,
    message: str,
    level: str = "INFO",
    payload: Optional[Dict[str, Any]] = None,
) -> None:
    """写事件表 + 推送实时流。调用方负责 commit。"""
    record = SystemEvent(type=type, level=level, title=title, message=message, payload=payload or {})
    db.add(record)
    db.flush()
    bus.publish(
        {
            "id": record.id,
            "type": type,
            "level": level,
            "title": title,
            "message": message,
            "payload": payload or {},
            "created_at": _iso(record.created_at),
        }
    )
