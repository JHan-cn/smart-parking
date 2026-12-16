"""停车业务编排：入场建档、出场报价、支付成功放行、车辆离场归档。

事务边界：所有写操作在同一 Session 内完成，路由层统一提交；
跨表写入（会话 + 车辆 + 事件 + 道闸）依靠 unit_of_work 保证原子性。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError
from app.db.models import Gate, ParkingSession, PaymentOrder, Vehicle, now
from app.services import billing, events, gate as gate_service
from app.services.billing import FeeQuote

logger = logging.getLogger(__name__)

STATUS_PARKED = "PARKED"
STATUS_EXITING = "EXITING"
STATUS_PAID = "PAID"
STATUS_EXITED = "EXITED"

_PLATE_CLEAN = re.compile(r"[^京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼A-Z0-9]")


def normalize_plate(raw: str) -> str:
    plate = _PLATE_CLEAN.sub("", (raw or "").upper().replace(" ", ""))
    if len(plate) < 6:
        raise ConflictError(f"车牌号格式不正确: {raw}")
    return plate


def serialize_session(session: ParkingSession) -> dict:
    return {
        "id": session.id,
        "plate_no": session.plate_no,
        "plate_color": session.plate_color,
        "spot_no": session.spot_no,
        "entry_time": session.entry_time.isoformat(timespec="seconds"),
        "entry_snapshot": session.entry_snapshot,
        "entry_confidence": session.entry_confidence,
        "entry_source": session.entry_source,
        "exit_time": session.exit_time.isoformat(timespec="seconds") if session.exit_time else None,
        "exit_snapshot": session.exit_snapshot,
        "exit_confidence": session.exit_confidence,
        "status": session.status,
        "billed_minutes": session.billed_minutes,
        "duration_text": billing.format_duration(
            int(((session.exit_time or now()) - session.entry_time).total_seconds() // 60)
        ),
        "amount_cents": session.amount_cents,
        "paid_amount_cents": session.paid_amount_cents,
        "paid_at": session.paid_at.isoformat(timespec="seconds") if session.paid_at else None,
        "order_no": session.order_no,
        "created_at": session.created_at.isoformat(timespec="seconds"),
    }


def active_session(db: Session, plate_no: str) -> Optional[ParkingSession]:
    plate = normalize_plate(plate_no)
    return db.scalar(
        select(ParkingSession)
        .where(ParkingSession.plate_no == plate, ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID]))
        .order_by(ParkingSession.entry_time.desc())
        .limit(1)
    )


def _allocate_spot(db: Session) -> str:
    used = {
        row[0]
        for row in db.execute(
            select(ParkingSession.spot_no).where(
                ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID]),
                ParkingSession.spot_no.is_not(None),
            )
        ).all()
    }
    index = 1
    while f"P{index:03d}" in used:
        index += 1
    return f"P{index:03d}"


def _upsert_vehicle(db: Session, plate_no: str, plate_color: str) -> None:
    vehicle = db.scalar(select(Vehicle).where(Vehicle.plate_no == plate_no))
    if vehicle:
        vehicle.visit_count += 1
        vehicle.last_seen_at = now()
    else:
        db.add(Vehicle(plate_no=plate_no, plate_color=plate_color, visit_count=1))


def _archive_exited(db: Session, session: ParkingSession, reason: str = "AUTO") -> None:
    session.status = STATUS_EXITED
    if not session.exit_time:
        session.exit_time = now()
    if not session.paid_at and session.amount_cents == 0:
        session.paid_at = now()
    events.emit(
        db,
        type="EXIT",
        title="车辆离场（自动归档）",
        message=f"{session.plate_no} {reason}，车位 {session.spot_no} 释放",
        level="WARN" if reason == "FORCE_FREE" else "INFO",
        payload={"session_id": session.id, "plate_no": session.plate_no, "spot_no": session.spot_no, "reason": reason},
    )


def entry(
    db: Session,
    *,
    plate_no: str,
    plate_color: str = "BLUE",
    snapshot: Optional[str] = None,
    confidence: Optional[float] = None,
    source: str = "CAMERA",
    entry_time: Optional[datetime] = None,
) -> dict:
    plate = normalize_plate(plate_no)
    existing = active_session(db, plate)
    if existing:
        if existing.status == STATUS_PARKED:
            raise ConflictError(
                f"车辆 {plate} 已在场，入场时间 {existing.entry_time:%Y-%m-%d %H:%M}",
                details={"session": serialize_session(existing)},
            )
        _archive_exited(db, existing, reason=f"ENTRY_OVERWRITE_{existing.status}")
        db.flush()

    occupied = db.scalar(
        select(func.count(ParkingSession.id)).where(
            ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID])
        )
    ) or 0
    if occupied >= settings.parking_capacity:
        raise ConflictError("车位已满，禁止入场", code="PARKING_FULL")

    session = ParkingSession(
        plate_no=plate,
        plate_color=plate_color,
        spot_no=_allocate_spot(db),
        entry_time=entry_time or now(),
        entry_snapshot=snapshot,
        entry_confidence=confidence,
        entry_source=source,
        status=STATUS_PARKED,
    )
    db.add(session)
    _upsert_vehicle(db, plate, plate_color)
    db.flush()

    events.emit(
        db,
        type="ENTRY",
        title="车辆入场",
        message=f"{plate} 已入场，分配车位 {session.spot_no}",
        payload={"session_id": session.id, "plate_no": plate, "spot_no": session.spot_no},
    )
    gate_service.request_open(
        db, "GATE-IN", trigger="ENTRY_APPROVED", detail=f"{plate} 入场放行", operator="AUTOMATION"
    )
    return {"session": serialize_session(session), "spot_no": session.spot_no}


def quote_exit(db: Session, *, plate_no: str, snapshot: Optional[str] = None, confidence: Optional[float] = None) -> dict:
    plate = normalize_plate(plate_no)
    session = db.scalar(
        select(ParkingSession)
        .where(ParkingSession.plate_no == plate, ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID]))
        .order_by(ParkingSession.entry_time.desc())
        .limit(1)
    )
    if not session:
        raise NotFoundError("未找到在场记录，请确认车牌或先办理入场")

    if session.status == STATUS_PAID:
        _archive_exited(db, session, reason="QUOTE_OVERWRITE_PAID")
        db.flush()
        raise ConflictError("该车辆已完成缴费，可直接离场", details={"session": serialize_session(session)})

    fee: FeeQuote = billing.quote(session.entry_time, now())
    session.status = STATUS_EXITING
    session.exit_snapshot = snapshot or session.exit_snapshot
    session.exit_confidence = confidence if confidence is not None else session.exit_confidence
    session.amount_cents = fee.amount_cents
    session.billed_minutes = fee.duration_minutes
    db.flush()

    if fee.amount_cents == 0:
        _release(db, session, paid_cents=0, order_no=None, trigger="FREE_PARKING")

    return {
        "session": serialize_session(session),
        "fee": fee.to_dict(),
        "payable": fee.amount_cents > 0,
        "gate": gate_service.serialize_gate(gate_service.get_gate(db, "GATE-OUT")),
    }


def _release(db: Session, session: ParkingSession, *, paid_cents: int, order_no: Optional[str], trigger: str) -> None:
    session.paid_at = now()
    session.paid_amount_cents = paid_cents
    session.order_no = order_no or session.order_no
    session.status = STATUS_PAID
    session.exit_time = now()
    gate_service.request_open(
        db,
        "GATE-OUT",
        trigger=trigger,
        detail=f"{session.plate_no} 费用已结清，出口抬杆",
        operator="AUTOMATION",
    )


def mark_paid(db: Session, session: ParkingSession, order: PaymentOrder) -> None:
    _release(db, session, paid_cents=order.amount_cents, order_no=order.order_no, trigger="PAYMENT_SUCCESS")
    events.emit(
        db,
        type="PAYMENT",
        title="缴费成功",
        message=f"{session.plate_no} 支付 {order.amount_cents / 100:.2f} 元（{order.channel}），出口抬杆放行",
        payload={
            "session_id": session.id,
            "order_no": order.order_no,
            "amount_cents": order.amount_cents,
            "channel": order.channel,
        },
    )
    db.flush()


def mark_exited(db: Session, plate_no: Optional[str] = None) -> list[ParkingSession]:
    """车辆通过出口地感后归档：PAID → EXITED。

    指定车牌时只归档该车；未指定时按「最近一笔已缴费」归档，避免一次通过
    把多笔待离场记录一并作废。
    """
    stmt = select(ParkingSession).where(ParkingSession.status == STATUS_PAID)
    if plate_no:
        stmt = stmt.where(ParkingSession.plate_no == normalize_plate(plate_no))
        sessions = list(db.scalars(stmt).all())
    else:
        latest = db.scalar(stmt.order_by(ParkingSession.paid_at.desc()).limit(1))
        sessions = [latest] if latest else []
    for session in sessions:
        session.status = STATUS_EXITED
        events.emit(
            db,
            type="EXIT",
            title="车辆离场",
            message=f"{session.plate_no} 已驶离，车位 {session.spot_no} 释放",
            payload={"session_id": session.id, "plate_no": session.plate_no, "spot_no": session.spot_no},
        )
    db.flush()
    return sessions


def overview(db: Session) -> dict:
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    occupied = db.scalar(
        select(func.count(ParkingSession.id)).where(
            ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID])
        )
    ) or 0
    revenue_today = db.scalar(
        select(func.coalesce(func.sum(PaymentOrder.amount_cents), 0)).where(
            PaymentOrder.status == "PAID", PaymentOrder.paid_at >= today
        )
    ) or 0
    orders_today = db.scalar(
        select(func.count(PaymentOrder.id)).where(PaymentOrder.status == "PAID", PaymentOrder.paid_at >= today)
    ) or 0
    entries_today = db.scalar(
        select(func.count(ParkingSession.id)).where(ParkingSession.entry_time >= today)
    ) or 0
    avg_minutes = db.scalar(
        select(func.avg(ParkingSession.billed_minutes)).where(
            ParkingSession.paid_at >= today, ParkingSession.billed_minutes > 0
        )
    ) or 0
    return {
        "capacity": settings.parking_capacity,
        "occupied": occupied,
        "available": max(0, settings.parking_capacity - occupied),
        "occupancy_rate": round(occupied / settings.parking_capacity * 100, 1) if settings.parking_capacity else 0,
        "revenue_today_cents": int(revenue_today),
        "revenue_today_yuan": round(int(revenue_today) / 100, 2),
        "orders_today": int(orders_today),
        "entries_today": int(entries_today),
        "avg_duration_minutes": round(float(avg_minutes), 1),
        "rate_text": f"{settings.hourly_rate_cents / 100:.2f} 元 / 小时",
        "gates": [gate_service.serialize_gate(g) for g in gate_service.list_gates(db)],
        "server_time": now().isoformat(timespec="seconds"),
    }


def gate_snapshot(db: Session) -> list[dict]:
    return [gate_service.serialize_gate(g) for g in gate_service.list_gates(db)]


def gate_by_code(db: Session, code: str) -> Gate:
    return gate_service.get_gate(db, code)