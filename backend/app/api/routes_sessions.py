"""运营查询接口：停车记录、订单流水、统计报表、实时事件、系统参数。

路由总览（无统一前缀，全部需要运营人员登录态）：
- GET /sessions                 停车记录分页列表（支持状态、车牌筛选）
- GET /sessions/{session_id}    单条停车记录详情 + 当前费用试算 + 其订单列表
- GET /orders                   支付订单分页列表（支持状态、渠道筛选）
- GET /stats/overview           运营总览指标（在场数、今日收入、容量等）
- GET /stats/revenue            近 N 天收入趋势（按天分桶，含微信/支付宝拆分）
- GET /stats/hourly             今日 24 小时入场量分布
- GET /events                   系统事件流水（可按级别过滤）
- GET /system/info              计费参数、容量、识别引擎、渠道与闸机等运行时配置

这些接口只读，不写数据库，因此不调用 db.commit()。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_operator
from app.core.config import settings
from app.db.models import Operator, ParkingSession, PaymentOrder, SystemEvent, now
from app.db.session import get_db
from app.services import billing, parking, payment, vision

router = APIRouter(tags=["admin"])


@router.get("/sessions")
def list_sessions(
    status: Optional[str] = None,
    plate: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """GET /api/sessions —— 停车记录分页列表（需登录）。

    query 参数：
    - status：逗号分隔的状态过滤，如 "PARKED,PAID"（内部转大写拆分）；
    - plate：车牌模糊匹配（LIKE %plate%，自动转大写）；
    - page / page_size：分页，page ≥1，page_size 1~100，默认 1/20。

    实现要点：stmt 与 count_stmt 共用同一组 conditions，
    保证「列表」和「总数」的筛选口径完全一致；按入场时间倒序。
    返回 {items, page, page_size, total}。
    """
    stmt = select(ParkingSession)
    count_stmt = select(func.count(ParkingSession.id))
    conditions = []
    if status:
        statuses = [s.strip().upper() for s in status.split(",") if s.strip()]
        conditions.append(ParkingSession.status.in_(statuses))
    if plate:
        conditions.append(ParkingSession.plate_no.like(f"%{plate.upper()}%"))
    if conditions:
        stmt = stmt.where(*conditions)
        count_stmt = count_stmt.where(*conditions)
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(ParkingSession.entry_time.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [parking.serialize_session(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
    }


@router.get("/sessions/{session_id}")
def get_session(
    session_id: str,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """GET /api/sessions/{session_id} —— 单条停车记录详情（需登录）。

    返回三部分：
    - session：会话快照（车牌、进出场时间、状态、金额等）；
    - fee：按入场时间到现在（或实际出场时间）实时试算的费用明细，
      含计费单位数、时长文本、应付金额；
    - orders：该会话下所有支付订单（按创建时间倒序），含已取消/已过期订单。
    异常：NotFoundError（session_id 不存在）。
    """
    session = db.get(ParkingSession, session_id)
    if not session:
        from app.core.errors import NotFoundError

        raise NotFoundError("停车记录不存在")
    orders = db.scalars(
        select(PaymentOrder).where(PaymentOrder.session_id == session_id).order_by(PaymentOrder.created_at.desc())
    ).all()
    return {
        "session": parking.serialize_session(session),
        "fee": billing.quote(session.entry_time, session.exit_time or now()).to_dict(),
        "orders": [payment.serialize_order(o) for o in orders],
    }


@router.get("/orders")
def list_orders(
    status: Optional[str] = None,
    channel: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """GET /api/orders —— 支付订单分页列表（需登录）。

    query 参数：
    - status：订单状态精确过滤（PENDING/PAID/CANCELLED/EXPIRED，转大写）；
    - channel：渠道精确过滤（WECHAT/ALIPAY，转大写）；
    - page / page_size：分页，默认 1/20，page_size 上限 100。

    按创建时间倒序，返回 {items, page, page_size, total}；
    与 /sessions 一样，列表与计数共用筛选条件。
    """
    stmt = select(PaymentOrder)
    count_stmt = select(func.count(PaymentOrder.id))
    conditions = []
    if status:
        conditions.append(PaymentOrder.status == status.upper())
    if channel:
        conditions.append(PaymentOrder.channel == channel.upper())
    if conditions:
        stmt = stmt.where(*conditions)
        count_stmt = count_stmt.where(*conditions)
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(PaymentOrder.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "items": [payment.serialize_order(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
    }


@router.get("/stats/overview")
def stats_overview(
    db: Session = Depends(get_db), operator: Operator = Depends(get_current_operator)
) -> dict:
    """GET /api/stats/overview —— 运营总览指标（需登录）。

    委托 parking.overview 计算，通常含：在场车辆数、今日入场数、
    今日支付订单数与金额、平均停车时长、容量使用率、闸机状态等，
    前端仪表盘首屏用它一次性拿到全部关键指标。
    """
    return parking.overview(db)


@router.get("/stats/revenue")
def stats_revenue(
    days: int = Query(default=7, ge=1, le=30),
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """GET /api/stats/revenue —— 近 N 天收入趋势（需登录）。

    query 参数 days：1~30，默认 7，起点取 days-1 天前的 00:00:00。

    实现要点：先按天预置空桶（保证没有收入的日期也返回 0，曲线不断档），
    再把 PAID 订单按 paid_at 落入对应日期，并按渠道累加微信/支付宝金额。
    返回 {days, series, total_cents}，series 每项含 amount_cents / amount_yuan /
    orders / wechat_cents / alipay_cents。
    """
    start = (now() - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = db.execute(
        select(PaymentOrder.paid_at, PaymentOrder.amount_cents, PaymentOrder.channel).where(
            PaymentOrder.status == "PAID", PaymentOrder.paid_at >= start
        )
    ).all()
    buckets: dict[str, dict] = {}
    for offset in range(days):
        day = (start + timedelta(days=offset)).strftime("%Y-%m-%d")
        buckets[day] = {"date": day, "amount_cents": 0, "orders": 0, "wechat_cents": 0, "alipay_cents": 0}
    for paid_at, amount, channel in rows:
        if not paid_at:
            continue
        key = paid_at.strftime("%Y-%m-%d")
        bucket = buckets.get(key)
        if not bucket:
            continue
        bucket["amount_cents"] += int(amount)
        bucket["orders"] += 1
        if channel == "ALIPAY":
            bucket["alipay_cents"] += int(amount)
        else:
            bucket["wechat_cents"] += int(amount)
    series = list(buckets.values())
    for item in series:
        item["amount_yuan"] = round(item["amount_cents"] / 100, 2)
    return {"days": days, "series": series, "total_cents": sum(s["amount_cents"] for s in series)}


@router.get("/stats/hourly")
def stats_hourly(
    db: Session = Depends(get_db), operator: Operator = Depends(get_current_operator)
) -> dict:
    """GET /api/stats/hourly —— 今日 24 小时入场分布（需登录）。

    只取今天 00:00 之后创建的会话入场时间，按小时归桶计数；
    先构造 24 个空桶（hour 为 "00"~"23"），保证前端柱状图 x 轴完整。
    返回 {hours: [{hour, count}, ...]}。
    """
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = db.execute(
        select(ParkingSession.entry_time).where(ParkingSession.entry_time >= today)
    ).all()
    hourly = [{"hour": f"{h:02d}", "count": 0} for h in range(24)]
    for (entry_time,) in rows:
        hourly[entry_time.hour]["count"] += 1
    return {"hours": hourly}


@router.get("/events")
def list_events(
    limit: int = Query(default=40, ge=1, le=200),
    level: Optional[str] = None,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """GET /api/events —— 系统事件流水（需登录）。

    query 参数：
    - limit：1~200，默认 40，按 created_at 倒序取最近若干条；
    - level：可选级别过滤（INFO/WARN/ERROR，转大写）。

    每项含 id/type/level/title/message/payload(原始字典)/created_at，
    前端「实时事件」面板用它做首屏填充，后续增量由 WebSocket 推送。
    """
    stmt = select(SystemEvent)
    if level:
        stmt = stmt.where(SystemEvent.level == level.upper())
    rows = db.scalars(stmt.order_by(SystemEvent.created_at.desc()).limit(limit)).all()
    return {
        "events": [
            {
                "id": row.id,
                "type": row.type,
                "level": row.level,
                "title": row.title,
                "message": row.message,
                "payload": row.payload or {},
                "created_at": row.created_at.isoformat(timespec="seconds"),
            }
            for row in rows
        ]
    }


@router.get("/system/info")
def system_info(db: Session = Depends(get_db), operator: Operator = Depends(get_current_operator)) -> dict:
    """GET /api/system/info —— 运行时配置与能力信息（需登录）。

    汇总前端展示与排障需要的配置：计费文案与原始参数（费率、计费单位、
    免费时长、单日封顶）、车位容量、开闸持续秒数、订单过期秒数、
    当前识别引擎名称、支付渠道元数据、闸机快照、服务器当前时间。
    前端「系统设置」页用它只读展示，避免把配置硬编码进前端。
    """
    return {
        "rate_text": f"{settings.hourly_rate_cents / 100:.2f} 元 / {settings.billing_unit_minutes} 分钟",
        "hourly_rate_cents": settings.hourly_rate_cents,
        "billing_unit_minutes": settings.billing_unit_minutes,
        "free_minutes": settings.free_minutes,
        "daily_cap_cents": settings.daily_cap_cents,
        "capacity": settings.parking_capacity,
        "gate_open_seconds": settings.gate_open_seconds,
        "payment_expire_seconds": settings.payment_expire_seconds,
        "vision_engine": vision.vision_service.engine_name,
        "channels": [{"code": code, **meta} for code, meta in payment.CHANNELS.items()],
        "gates": parking.gate_snapshot(db),
        "server_time": now().isoformat(timespec="seconds"),
    }