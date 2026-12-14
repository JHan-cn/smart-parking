"""道闸控制接口：抬杆、回杆、车辆通过（地感）、状态查询。"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_operator
from app.db.models import Operator
from app.db.session import get_db
from app.schemas.requests import GateActionRequest
from app.services import events, gate as gate_service, parking

router = APIRouter(prefix="/gates", tags=["gates"])
logger = logging.getLogger(__name__)


@router.get("")
def list_gates(db: Session = Depends(get_db), operator: Operator = Depends(get_current_operator)) -> dict:
    return {"gates": parking.gate_snapshot(db)}


@router.post("/{code}/open")
def open_gate(
    code: str,
    payload: GateActionRequest | None = None,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    detail = payload.reason if payload else "人工抬杆"
    gate = gate_service.request_open(
        db, code, trigger="MANUAL", detail=detail or "人工抬杆", operator=operator.username
    )
    db.commit()
    return {"gate": gate_service.serialize_gate(gate)}


@router.post("/{code}/close")
def close_gate(
    code: str,
    payload: GateActionRequest | None = None,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    detail = payload.reason if payload else "人工回杆"
    gate = gate_service.request_close(
        db, code, trigger="MANUAL", detail=detail or "人工回杆", operator=operator.username
    )
    db.commit()
    return {"gate": gate_service.serialize_gate(gate)}


@router.post("/{code}/vehicle-passed")
def vehicle_passed(
    code: str,
    plate_no: str | None = None,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """地感/雷达信号：车辆完全通过后回杆；出口处同时把 PAID 会话归档为离场。"""
    gate = gate_service.vehicle_passed(db, code)
    exited = []
    if code.upper().endswith("OUT"):
        exited = [parking.serialize_session(s) for s in parking.mark_exited(db, plate_no)]
    db.commit()
    return {"gate": gate_service.serialize_gate(gate), "exited": exited}


@router.get("/events")
def gate_events(limit: int = 30, db: Session = Depends(get_db), operator: Operator = Depends(get_current_operator)) -> dict:
    from sqlalchemy import select

    from app.db.models import GateEvent

    rows = db.scalars(select(GateEvent).order_by(GateEvent.created_at.desc()).limit(min(limit, 200))).all()
    return {
        "events": [
            {
                "id": row.id,
                "gate_code": row.gate_code,
                "action": row.action,
                "trigger": row.trigger,
                "detail": row.detail,
                "operator": row.operator,
                "created_at": row.created_at.isoformat(timespec="seconds"),
            }
            for row in rows
        ]
    }
