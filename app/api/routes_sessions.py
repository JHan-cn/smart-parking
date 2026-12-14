"""运营查询接口：停车记录、订单流水、统计报表、实时事件、系统参数。"""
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
    return parking.overview(db)


@router.get("/stats/revenue")
def stats_revenue(
    days: int = Query(default=7, ge=1, le=30),
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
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
