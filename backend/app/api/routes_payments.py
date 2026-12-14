"""支付接口：收单、查单、模拟扫码支付、第三方回调、取消。"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_operator
from app.core.errors import PaymentError
from app.db.models import Operator
from app.db.session import get_db
from app.schemas.requests import CreateOrderRequest, PayRequest
from app.services import gate as gate_service
from app.services import payment

router = APIRouter(prefix="/payments", tags=["payments"])
logger = logging.getLogger(__name__)


@router.get("/channels")
def channels() -> dict:
    return {"channels": [{"code": code, **meta} for code, meta in payment.CHANNELS.items()]}


@router.post("/orders")
def create_order(
    payload: CreateOrderRequest,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    result = payment.create_order(db, session_id=payload.session_id, channel=payload.channel)
    db.commit()
    return result


@router.get("/orders/{order_no}")
def get_order(order_no: str, db: Session = Depends(get_db)) -> dict:
    """手机扫码支付页使用，无需登录，仅返回脱敏后的账单信息。"""
    order = payment.get_order(db, order_no)
    return {"order": payment.serialize_order(order)}


@router.post("/orders/{order_no}/pay")
def pay(order_no: str, payload: PayRequest | None = None, db: Session = Depends(get_db)) -> dict:
    """模拟第三方网关的支付成功回调（真实环境由微信/支付宝服务器异步推送）。"""
    result = payment.mark_paid(db, order_no, trade_no=payload.trade_no if payload else None, source="MOCK_PAY")
    gate = gate_service.get_gate(db, "GATE-OUT")
    db.commit()
    return {**result, "gate": gate_service.serialize_gate(gate)}


@router.post("/orders/{order_no}/cancel")
def cancel(order_no: str, db: Session = Depends(get_db), operator: Operator = Depends(get_current_operator)) -> dict:
    result = payment.cancel_order(db, order_no)
    db.commit()
    return result


@router.post("/notify")
async def notify(request: Request, x_signature: str = Header(default="")) -> dict:
    """异步通知入口：验签 + 幂等入账。"""
    body = (await request.body()).decode("utf-8")
    if not x_signature:
        raise PaymentError("缺少签名头 X-Signature", code="MISSING_SIGNATURE", status_code=401)
    from app.db.session import unit_of_work

    with unit_of_work() as db:
        result = payment.handle_notify(db, body, x_signature)
    return {"code": "SUCCESS", "order_no": result["order"]["order_no"]}
