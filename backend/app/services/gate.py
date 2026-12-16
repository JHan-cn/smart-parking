"""道闸状态机：CLOSED → OPENING → OPEN → CLOSING → CLOSED。

- 抬杆：识别放行或支付成功后进入 OPENING，0.8s 后到达 OPEN，并写入兜底自动回杆时间；
- 回杆：地感检测车辆通过（vehicle-passed）立即进入 CLOSING，或到达兜底时间自动回杆；
- 所有状态迁移都写 gate_events 审计表并向 WebSocket 广播。

设计要点：
1) 抬杆/回杆不是「瞬间完成」，中间态（OPENING/CLOSING）由后台 ticker 调用 advance()
   推进，这样前端能看到栏杆动画的中间状态，而不是从 CLOSED 直接跳到 OPEN；
2) FAULT 是终态保护：故障闸机拒绝抬杆请求，需人工检修后改库恢复；
3) 自动回杆（auto_close_at）是安全兜底：即使车辆没压地感（如摩托车、行人通过），
   开闸保持时间一到也会自动关闭，避免长时间敞口。

注意：本模块只改内存中的 ORM 对象并 flush 由上层提交，函数内不 commit。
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
    """按闸机编码查询道闸实体（如 GATE-IN / GATE-OUT）。

    不存在时抛 NotFoundError（会被全局异常处理器转成 404），
    避免各处重复写「先查再判空」的样板代码。
    """
    gate = db.scalar(select(Gate).where(Gate.code == code))
    if not gate:
        raise NotFoundError(f"道闸不存在: {code}")
    return gate


def list_gates(db: Session) -> list[Gate]:
    """列出全部道闸，按编码升序（GATE-IN 在 GATE-OUT 之前，便于前端稳定排序）。"""
    return list(db.scalars(select(Gate).order_by(Gate.code)).all())


def serialize_gate(gate: Gate) -> dict:
    """把道闸实体转成前端/WebSocket 使用的扁平字典。

    时间字段统一转 ISO 字符串（无值时为 None），
    auto_close_at 用于前端倒计时展示「还有几秒自动回杆」。
    """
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
    """写一条闸机操作审计记录（gate_events 表）。

    参数：
    - action：RAISE（抬杆）/ LOWER（回杆）；
    - trigger：触发来源，如 ENTRY_APPROVED / PAYMENT_SUCCESS / LOOP_DETECTOR / AUTO_TIMEOUT；
    - detail：人类可读描述（含车牌等上下文）；
    - operator：操作者，AUTOMATION/SYSTEM/SENSOR 或后台账号用户名。

    审计表与业务表分离，便于事后追溯「某次抬杆是谁、因何触发」。
    只 add 不 flush，由调用方统一提交。
    """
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
    """请求抬杆：CLOSED → OPENING，并登记兜底自动回杆时间。

    参数：
    - code：闸机编码；
    - trigger：触发来源（入场放行 / 支付成功 / 人工远程开闸等），会写入审计；
    - operator：操作者标识，默认 SYSTEM；
    - detail：审计与事件描述，缺省按触发来源自动生成；
    - hold_seconds：本次开闸保持秒数，缺省取配置 gate_open_seconds。

    三种分支：
    1) 故障（FAULT）：直接抛 ConflictError，故障闸机不允许放行；
    2) 已抬杆（OPEN/OPENING）：幂等处理，只刷新 auto_close_at，不重复记审计、不重复广播，
       避免用户连点或重复识别导致事件风暴；
    3) 正常（CLOSED/CLOSING）：置 OPENING、清空旧的兜底时间、写审计 + 发 GATE 事件。

    注意此处不把状态直接设为 OPEN —— 由 advance() 在 0.8s 后推进，
    保证「正在抬杆」这一中间态可见。
    """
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
    """请求回杆：OPEN/OPENING → CLOSING，并清空兜底自动回杆时间。

    参数：
    - trigger：LOOP_DETECTOR（地感检测到车通过）/ AUTO_TIMEOUT（超时兜底）/ 人工关闸；
    - operator：SENSOR / SYSTEM / 后台账号；
    - detail：审计描述，缺省为「回杆」。

    幂等：已是 CLOSED 或 CLOSING 时直接返回，不重复写审计、不重复广播，
    这样地感连续触发多次也只会产生一条回杆记录。
    """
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
    """地感/雷达检测到车辆通过 → 立即回杆。

    这是「一车一杆」的收尾动作：抬杆放行后，车辆压过地感线圈即触发回杆，
    而不是干等 auto_close_at 超时，从而提高车流吞吐。
    plate_no 仅用于审计文案，不参与任何业务判断（车牌识别失败也应能正常回杆）。
    """
    gate = get_gate(db, code)
    detail = f"车辆通过，地感触发回杆{'（' + plate_no + '）' if plate_no else ''}"
    return request_close(db, code, trigger="LOOP_DETECTOR", operator="SENSOR", detail=detail)


def advance(db: Session) -> list[dict]:
    """状态推进：由后台 ticker 每 0.5s 调用，返回本次发生变化的道闸快照。

    推进规则（三选一，互斥）：
    1) OPENING 且距上次动作 ≥ 0.8s → OPEN，并从此刻起算兜底回杆时间；
    2) CLOSING 且距上次动作 ≥ 0.8s → CLOSED，清空兜底时间；
    3) OPEN 且已到 auto_close_at → CLOSING，写 AUTO_TIMEOUT 审计并发 WARN 事件
       （WARN 是因为「车没通过就自动关」通常意味着异常通行或设备误触发，值得关注）。

    返回值只包含状态发生变化的闸机，调用方据此做增量广播，
    避免每 0.5s 把所有闸机状态无脑重推一遍。
    """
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