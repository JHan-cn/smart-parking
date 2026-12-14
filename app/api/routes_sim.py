"""模拟终端：合成抓拍 → 走完整识别链路，便于无硬件环境下演示与联调。"""
from __future__ import annotations

import logging
import random
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_operator
from app.core.config import settings
from app.core.errors import NotFoundError, RecognitionError
from app.db.models import Operator, ParkingSession, now
from app.db.session import get_db
from app.schemas.requests import SimCycleRequest, SimEntryRequest, SimExitRequest
from app.services import camera, gate as gate_service, parking, payment, vision

router = APIRouter(prefix="/sim", tags=["simulator"])
logger = logging.getLogger(__name__)

DEMO_PLATES = ["粤B12345", "京A88888", "沪C66T88", "川A5F2K9", "浙B9Q7L2", "苏E32K88"]
_PLATE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ0123456789"


def _random_plate() -> str:
    return "粤B" + "".join(random.choice(_PLATE_CHARS) for _ in range(5))


def _capture(plate_no: str, plate_color: str, angle: str = "rear", seed: Optional[int] = None) -> dict:
    frame = camera.render(plate_no, plate_color=plate_color, angle=angle, seed=seed)
    try:
        result = vision.analyze(frame)
    except ValueError as exc:
        raise RecognitionError(f"模拟抓拍识别失败：{exc}") from exc
    images = vision.save_snapshot(frame, result.annotated)
    return {
        "frame": frame,
        "images": images,
        "recognition": {
            "plate_no": result.plate_no,
            "confidence": result.confidence,
            "plate_color": result.plate_color,
            "bbox": list(result.bbox),
            "engine": result.engine,
        },
    }


@router.get("/plates")
def demo_plates(operator: Operator = Depends(get_current_operator)) -> dict:
    return {"plates": DEMO_PLATES}


@router.post("/capture")
def capture(payload: SimEntryRequest, operator: Operator = Depends(get_current_operator)) -> dict:
    plate = parking.normalize_plate(payload.plate_no) if payload.plate_no else _random_plate()
    shot = _capture(plate, payload.plate_color, angle="rear", seed=payload.seed)
    return {
        "plate_no": plate,
        "recognition": shot["recognition"],
        "images": shot["images"],
        "match": shot["recognition"]["plate_no"] == plate,
    }


@router.post("/entry")
def sim_entry(
    payload: SimEntryRequest,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    plate = parking.normalize_plate(payload.plate_no) if payload.plate_no else _random_plate()
    shot = _capture(plate, payload.plate_color, angle="rear", seed=payload.seed)
    entry_time = now() - timedelta(minutes=payload.park_minutes) if payload.park_minutes else now()
    data = parking.entry(
        db,
        plate_no=shot["recognition"]["plate_no"],
        plate_color=shot["recognition"]["plate_color"],
        snapshot=shot["images"].get("annotated"),
        confidence=shot["recognition"]["confidence"],
        source="SIMULATOR",
        entry_time=entry_time,
    )
    db.commit()
    return {
        "recognition": shot["recognition"],
        "images": shot["images"],
        **data,
        "gate": gate_service.serialize_gate(gate_service.get_gate(db, "GATE-IN")),
    }


@router.post("/exit")
def sim_exit(
    payload: SimExitRequest,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    session = parking.active_session(db, payload.plate_no) if payload.plate_no else None
    if not session:
        parked = (
            db.query(ParkingSession)
            .filter(ParkingSession.status.in_([parking.STATUS_PARKED, parking.STATUS_EXITING]))
            .order_by(ParkingSession.entry_time.desc())
            .first()
        )
        session = parked
    if not session:
        raise NotFoundError("当前没有在场车辆，无法模拟出场")

    shot = _capture(session.plate_no, session.plate_color, angle="rear")
    quote = parking.quote_exit(
        db, plate_no=session.plate_no, snapshot=shot["images"].get("annotated"), confidence=shot["recognition"]["confidence"]
    )
    order = None
    gate = None
    if quote["payable"]:
        order = payment.create_order(db, session_id=quote["session"]["id"], channel=payload.channel)["order"]
        if payload.auto_pay:
            paid = payment.mark_paid(db, order["order_no"], source="SIMULATOR")
            order = paid["order"]
            gate = gate_service.serialize_gate(gate_service.get_gate(db, "GATE-OUT"))
    else:
        gate = gate_service.serialize_gate(gate_service.get_gate(db, "GATE-OUT"))
    db.commit()
    return {"recognition": shot["recognition"], "images": shot["images"], **quote, "order": order, "gate": gate}


@router.post("/cycle")
def sim_cycle(
    payload: SimCycleRequest,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """一键全流程：入场 → 识别 → 计费 → 支付 → 抬杆。回杆由前端「车辆驶离」或超时兜底触发。"""
    plate = payload.plate_no or _random_plate()
    steps: list[dict] = []

    entry_shot = _capture(plate, payload.plate_color, angle="rear")
    entry_time = now() - timedelta(minutes=payload.park_minutes)
    entry_data = parking.entry(
        db,
        plate_no=entry_shot["recognition"]["plate_no"],
        plate_color=entry_shot["recognition"]["plate_color"],
        snapshot=entry_shot["images"].get("annotated"),
        confidence=entry_shot["recognition"]["confidence"],
        source="SIMULATOR",
        entry_time=entry_time,
    )
    steps.append(
        {
            "key": "ENTRY",
            "title": "车辆入场",
            "detail": f"识别车牌 {entry_shot['recognition']['plate_no']}（置信度 {entry_shot['recognition']['confidence'] * 100:.1f}%），入场时间 {entry_time:%H:%M}",
        }
    )
    db.commit()

    exit_shot = _capture(entry_shot["recognition"]["plate_no"], payload.plate_color, angle="rear")
    quote = parking.quote_exit(
        db,
        plate_no=entry_shot["recognition"]["plate_no"],
        snapshot=exit_shot["images"].get("annotated"),
        confidence=exit_shot["recognition"]["confidence"],
    )
    steps.append(
        {
            "key": "EXIT_RECOGNIZE",
            "title": "出口识别",
            "detail": f"再次识别到 {exit_shot['recognition']['plate_no']}，停车 {quote['fee']['duration_text']}",
        }
    )
    steps.append(
        {
            "key": "BILLING",
            "title": "计费出单",
            "detail": f"按 {settings.hourly_rate_cents / 100:.2f} 元/{settings.billing_unit_minutes} 分钟计 {quote['fee']['billed_units']} 个单位，应收 {quote['fee']['amount_yuan']} 元",
        }
    )

    order = None
    if quote["payable"]:
        order = payment.create_order(db, session_id=quote["session"]["id"], channel=payload.channel)["order"]
        steps.append(
            {
                "key": "PAYMENT_ORDER",
                "title": "生成支付订单",
                "detail": f"{payment.CHANNELS[payload.channel.upper()]['label']} 订单 {order['order_no']}，金额 {order['amount_yuan']} 元",
            }
        )
        paid = payment.mark_paid(db, order["order_no"], source="SIMULATOR")
        order = paid["order"]
        steps.append(
            {
                "key": "PAYMENT_SUCCESS",
                "title": "支付成功",
                "detail": f"交易号 {order['trade_no']}，已入账 {order['amount_yuan']} 元",
            }
        )
    db.commit()

    return {
        "plate_no": entry_shot["recognition"]["plate_no"],
        "steps": steps,
        "entry_images": entry_shot["images"],
        "exit_images": exit_shot["images"],
        "session": quote["session"],
        "fee": quote["fee"],
        "order": order,
        "gate": gate_service.serialize_gate(gate_service.get_gate(db, "GATE-OUT")),
    }
