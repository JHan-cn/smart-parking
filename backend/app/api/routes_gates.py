"""道闸控制接口：抬杆、回杆、车辆通过（地感）、状态查询。

路由总览（前缀 /api/gates，全部需要运营人员登录态）：
- GET  ""                          查询所有闸机当前状态快照
- POST /{code}/open                人工抬杆（trigger=MANUAL，记录操作人与原因）
- POST /{code}/close               人工回杆
- POST /{code}/vehicle-passed      地感/雷达信号：车辆通过后回杆；出口闸机额外归档离场
- GET  /events                     查询闸机动作事件流水（按时间倒序）

code 约定：GATE-IN 为入口闸机、GATE-OUT 为出口闸机，具体由 seed 初始化。
"""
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
    """GET /api/gates —— 查询全部闸机状态（需登录）。

    返回 {gates: [...]}，每项含闸机编码、名称、方向、开关状态、
    当前动作触发来源（自动/人工）、开闸剩余秒数等，
    前端据此渲染道闸面板并驱动动画。
    """
    return {"gates": parking.gate_snapshot(db)}


@router.post("/{code}/open")
def open_gate(
    code: str,
    payload: GateActionRequest | None = None,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """POST /api/gates/{code}/open —— 人工抬杆（需登录）。

    路径参数 code 为闸机编码；可选 body 传 reason 作为操作原因。
    服务层 request_open 会写入 GateEvent(trigger=MANUAL, operator=用户名)，
    并记录抬杆时间，供后续「超时自动回杆」与审计使用。
    返回 {"gate": 闸机最新状态}。
    异常：NotFoundError（闸机编码不存在）。
    """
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
    """POST /api/gates/{code}/close —— 人工回杆（需登录）。

    与抬杆对称：可选 body 传 reason，写 GateEvent(trigger=MANUAL) 并置为关闭态。
    通常用于异常场景手动收杆，正常情况下闸机由车辆通过信号或超时自动回杆。
    返回 {"gate": 闸机最新状态}。
    """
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
    """POST /api/gates/{code}/vehicle-passed —— 车辆通过回调（需登录）。

    地感/雷达信号：车辆完全通过后回杆；出口处同时把 PAID 会话归档为离场。

    路径参数 code 为闸机编码；可选 query 参数 plate_no 指定车牌（缺省时
    服务层按「已支付且待离场」的会话自动匹配）。
    当 code 以 OUT 结尾时，额外调用 parking.mark_exited 把已支付会话置为
    EXITED 并返回 exited 列表，使车辆真正从在场列表消失。
    返回 {gate, exited}。
    """
    gate = gate_service.vehicle_passed(db, code)
    exited = []
    if code.upper().endswith("OUT"):
        exited = [parking.serialize_session(s) for s in parking.mark_exited(db, plate_no)]
    db.commit()
    return {"gate": gate_service.serialize_gate(gate), "exited": exited}


@router.get("/events")
def gate_events(limit: int = 30, db: Session = Depends(get_db), operator: Operator = Depends(get_current_operator)) -> dict:
    """GET /api/gates/events —— 查询闸机动作流水（需登录）。

    query 参数 limit 默认 30，内部硬上限 200，防止一次拉取过多数据。
    返回按 created_at 倒序的事件列表，每项含闸机编码、动作(open/close)、
    触发来源(MANUAL/AUTO/PAYMENT/...)、详情、操作人、时间。
    """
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