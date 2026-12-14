"""道闸状态机：CLOSED → OPENING → OPEN → CLOSING → CLOSED。

- 抬杆：识别放行或支付成功后进入 OPENING，0.8s 后到达 OPEN，并写入兜底自动回杆时间；
- 回杆：地感检测车辆通过（vehicle-passed）立即进入 CLOSING，或到达兜底时间自动回杆；
- 所有状态迁移都写 gate_events 审计表并向 WebSocket 广播。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError
from app.db.models import Gate, GateEvent, now
from app.services import events

logger = logging.getLogger(__name__)

STATE_CLOSED = "CLOSED"
STATE_OPENING = "OPENING"
STATE_OPEN = "OPEN"
STATE_CLOSING = "CLOSING"
STATE_FAULT = "FAULT"

_TRANSITION_SECONDS = 0.8


def get_gate(db: Session, code: str) -> Gate:
    gate = db.scalar(select(Gate).where(Gate.code == code))
    if not gate:
        raise NotFoundError(f"道闸不存在: {code}")
    return gate


def list_gates(db: Session) -> list[Gate]:
    return list(db.scalars(select(Gate).order_by(Gate.code)).all())


def serialize_gate(gate: Gate) -> dict:
    return {
        "code": gate.code,
        "name": gate.name,
        "direction": gate.direction,
        "state": gate.state,
        "mode": gate.mode,
        "last_action_at": gate.last_action_at.isoformat(timespec="seconds") if gate.last_action_at else None,
        "auto_close_at": gate.auto_close_at.isoformat(timespec="seconds") if gate.auto_close_at else None,
    }


def _record(db: Session, gate: Gate, action: str, trigger: str, detail: str, operator: str) -> None:
    db.add(
        GateEvent(gate_code=gate.code, action=action, trigger=trigger, detail=detail, operator=operator)
    )


def request_open(
    db: Session,
    code: str,
    *,
    trigger: str,
    operator: str = "SYSTEM",
    detail: str = "",
    hold_seconds: Optional[int] = None,
) -> Gate:
    gate = get_gate(db, code)
    if gate.state == STATE_FAULT:
        raise ConflictError("道闸故障，无法抬杆")
    if gate.state in (STATE_OPEN, STATE_OPENING):
        # 已抬杆：仅刷新兜底回杆时间，避免重复动作
        gate.state = STATE_OPEN
        gate.auto_close_at = now() + timedelta(seconds=hold_seconds or settings.gate_open_seconds)
        gate.last_action_at = now()
        return gate

    gate.state = STATE_OPENING
    gate.last_action_at = now()
    gate.auto_close_at = None
    _record(db, gate, "RAISE", trigger, detail or "识别放行", operator)
    events.emit(
        db,
        type="GATE",
        title=f"{gate.name}抬杆",
        message=detail or f"触发来源：{trigger}",
        payload={"gate": gate.code, "state": gate.state, "trigger": trigger},
    )
    return gate


def request_close(db: Session, code: str, *, trigger: str, operator: str = "SYSTEM", detail: str = "") -> Gate:
    gate = get_gate(db, code)
    if gate.state in (STATE_CLOSED, STATE_CLOSING):
        return gate
    gate.state = STATE_CLOSING
    gate.last_action_at = now()
    gate.auto_close_at = None
    _record(db, gate, "LOWER", trigger, detail or "回杆", operator)
    events.emit(
        db,
        type="GATE",
        title=f"{gate.name}回杆",
        message=detail or f"触发来源：{trigger}",
        payload={"gate": gate.code, "state": gate.state, "trigger": trigger},
    )
    return gate


def vehicle_passed(db: Session, code: str, *, plate_no: Optional[str] = None) -> Gate:
    """地感/雷达检测到车辆通过 → 立即回杆。"""
    gate = get_gate(db, code)
    detail = f"车辆通过，地感触发回杆{'（' + plate_no + '）' if plate_no else ''}"
    return request_close(db, code, trigger="LOOP_DETECTOR", operator="SENSOR", detail=detail)


def advance(db: Session) -> list[dict]:
    """状态推进：由后台 ticker 每 0.5s 调用，返回本次发生变化的道闸快照。"""
    changed: list[dict] = []
    current = now()
    for gate in db.scalars(select(Gate)).all():
        if gate.state == STATE_OPENING and gate.last_action_at:
            if (current - gate.last_action_at).total_seconds() >= _TRANSITION_SECONDS:
                gate.state = STATE_OPEN
                gate.last_action_at = current
                gate.auto_close_at = current + timedelta(seconds=settings.gate_open_seconds)
                changed.append(serialize_gate(gate))
        elif gate.state == STATE_CLOSING and gate.last_action_at:
            if (current - gate.last_action_at).total_seconds() >= _TRANSITION_SECONDS:
                gate.state = STATE_CLOSED
                gate.last_action_at = current
                gate.auto_close_at = None
                changed.append(serialize_gate(gate))
        elif gate.state == STATE_OPEN and gate.auto_close_at and current >= gate.auto_close_at:
            gate.state = STATE_CLOSING
            gate.last_action_at = current
            gate.auto_close_at = None
            _record(db, gate, "LOWER", "AUTO_TIMEOUT", "车辆未通过，超时自动回杆", "SYSTEM")
            events.emit(
                db,
                type="GATE",
                title=f"{gate.name}超时回杆",
                message="开闸保持时间结束，自动回杆",
                level="WARN",
                payload={"gate": gate.code, "state": gate.state},
            )
            changed.append(serialize_gate(gate))
    return changed
