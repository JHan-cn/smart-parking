"""进程内事件总线：业务线程发布 → WebSocket 协程消费，并持久化到 system_events。

工作模型：
- 业务代码在同步路由里调用 emit()，既写库（system_events 表）又调用 bus.publish；
- WebSocket 协程通过 bus.subscribe() 拿到一个 asyncio.Queue，持续消费推送；
- 由于「发布」发生在工作线程（同步路由跑在线程池里），而「消费」发生在事件循环，
  所以 publish 必须通过 loop.call_soon_threadsafe 把入队动作切回事件循环线程，
  否则会触发 asyncio.Queue 的跨线程不安全访问。

可靠性取舍：这是单进程内存总线，进程重启后队列与历史丢失（历史仅保留最近 100 条）；
持久化部分由 system_events 表兜底，前端可用 GET /api/events 回补。
"""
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
    """时间转 ISO 字符串（精确到秒）；None 原样返回，便于直接进 JSON。

    统一截断到秒，避免前端拿到带微秒的字符串后格式化不一致。
    """
    return dt.isoformat(timespec="seconds") if dt else None


class EventBus:
    """单进程内的发布/订阅总线，带固定长度的历史环形缓冲。

    线程安全说明：_queues 与 _history 的读写都在 _lock 保护下进行，
    但「向 asyncio.Queue 写入」本身不是线程安全的，因此 publish 中
    先复制队列快照、释放锁，再通过 call_soon_threadsafe 投递。
    """

    def __init__(self, history: int = 100) -> None:
        """初始化总线。

        history：历史缓冲长度，deque(maxlen=history) 自动丢弃最旧事件，
        既避免内存无限增长，也供 WebSocket 建连时回填首屏事件列表。
        """
        self._queues: Set[asyncio.Queue] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = threading.Lock()
        self._history: Deque[Dict[str, Any]] = deque(maxlen=history)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """绑定当前运行的事件循环，供 publish 跨线程投递使用。

        必须在应用启动时调用一次（main.py 的 lifespan 里），
        否则工作线程发布事件时会退化为直接 put_nowait，存在线程安全隐患。
        """
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        """新建一个订阅队列并登记，供一个 WebSocket 连接独占消费。

        maxsize=200 做背压保护：消费端跟不上时队列满，
        _safe_put 会丢弃最旧的一条而不是无限堆积。
        调用方必须在连接结束时调用 unsubscribe，否则队列会泄漏在 _queues 里。
        """
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self._lock:
            self._queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        """注销订阅队列（WebSocket 断开时在 finally 中调用，防止泄漏）。"""
        with self._lock:
            self._queues.discard(queue)

    @property
    def history(self) -> list[Dict[str, Any]]:
        """最近若干条事件快照（只读副本，调用方修改不影响内部缓冲）。"""
        return list(self._history)

    def publish(self, event: Dict[str, Any]) -> None:
        """发布一条事件：补时间戳 → 写入历史 → 广播给所有订阅者。

        步骤：
        1) 若调用方未提供 ts，自动补当前时间；
        2) 持锁把事件追加到历史，并复制当前队列集合与事件循环引用；
        3) 释放锁后逐个投递：事件循环可用则用 call_soon_threadsafe（线程安全），
           否则退回 put_nowait（仅在无事件循环的同步测试场景）；
        4) 单个队列投递失败被忽略，不影响其他订阅者。

        无订阅者时仍然写历史，保证 WebSocket 后续建连能回填。
        """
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
        """非阻塞入队；队列满时丢弃最旧一条后重试，保证推送「最新优先」。

        用于事件循环线程内执行（由 call_soon_threadsafe 调度）。
        消费端极慢时宁可丢历史也不能阻塞业务线程。
        """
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
    """写事件表 + 推送实时流。调用方负责 commit。

    入参：
    - db：当前请求/事务的 Session，用于持久化 SystemEvent；
    - type：事件分类（ENTRY/EXIT/PAYMENT/GATE/SYSTEM 等），前端按此分组着色；
    - title：一句话标题；message：详细描述；
    - level：INFO/WARN/ERROR，决定前端提示样式与筛选；
    - payload：结构化附加数据（订单号、车牌、闸机编码等），便于前端做跳转。

    关键点：
    1) db.flush() 而非 commit —— 让主键 id 与 created_at 立即可用（推送需要），
       但事务边界仍交给调用方，保证业务写库与事件写库同生共死；
    2) 推送内容与库中记录字段保持一致，前端无论从 WS 还是 GET /api/events
       拿到的结构都一样，可以复用同一套渲染逻辑。
    """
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