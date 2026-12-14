"""支付网关（模拟）：微信 / 支付宝统一收单、二维码内容生成、回调验签与幂等入账。

真实接入时只需替换 _gateway_payload 与 notify 的来源校验，业务时序保持不变：
下单 → 二维码展示 → 第三方回调 → 订单置 PAID → 出口抬杆。
"""
from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError, PaymentError
from app.core.security import verify_notify_signature
from app.db.models import PaymentOrder, ParkingSession, now
from app.services import events, parking

logger = logging.getLogger(__name__)

CHANNELS = {
    "WECHAT": {"label": "微信支付", "color": "#07C160", "brand": "WeChat Pay"},
    "ALIPAY": {"label": "支付宝", "color": "#1677FF", "brand": "Alipay"},
}


def serialize_order(order: PaymentOrder) -> dict:
    channel = CHANNELS.get(order.channel, CHANNELS["WECHAT"])
    return {
        "order_no": order.order_no,
        "session_id": order.session_id,
        "plate_no": order.plate_no,
        "channel": order.channel,
        "channel_label": channel["label"],
        "amount_cents": order.amount_cents,
        "amount_yuan": round(order.amount_cents / 100, 2),
        "status": order.status,
        "qr_content": order.qr_content,
        "pay_url": order.pay_url,
        "trade_no": order.trade_no,
        "billed_minutes": order.billed_minutes,
        "expires_at": order.expires_at.isoformat(timespec="seconds"),
        "paid_at": order.paid_at.isoformat(timespec="seconds") if order.paid_at else None,
        "created_at": order.created_at.isoformat(timespec="seconds"),
    }


def _new_order_no() -> str:
    return f"SP{now():%Y%m%d%H%M%S}{secrets.randbelow(9000) + 1000}"


def _gateway_payload(channel: str, order_no: str, amount_cents: int) -> tuple[str, str, str]:
    """返回 (qr_content, pay_url, trade_no)，内容形态对齐真实网关的扫码串。"""
    token = secrets.token_urlsafe(12)
    if channel == "ALIPAY":
        qr = f"https://qr.alipay.com/mock?biz_no={order_no}&amount={amount_cents}&token={token}"
        pay_url = f"{settings.public_base_url}/pay/{order_no}?channel=ALIPAY"
    else:
        qr = f"weixin://wxpay/bizpayurl?pr={token}&order={order_no}&fee={amount_cents}"
        pay_url = f"{settings.public_base_url}/pay/{order_no}?channel=WECHAT"
    return qr, pay_url, f"MOCK{secrets.randbelow(10**12):012d}"


def _cancel_stale_orders(db: Session, session: ParkingSession, amount_cents: int) -> None:
    pending = db.scalars(
        select(PaymentOrder).where(
            PaymentOrder.session_id == session.id,
            PaymentOrder.status == "PENDING",
            PaymentOrder.amount_cents != amount_cents,
        )
    ).all()
    for order in pending:
        order.status = "CANCELLED"
        events.emit(
            db,
            type="PAYMENT",
            title="订单金额变更",
            message=f"{order.order_no} 因计费更新自动关闭",
            level="WARN",
            payload={"order_no": order.order_no},
        )


def create_order(db: Session, *, session_id: str, channel: str) -> dict:
    channel = (channel or "WECHAT").upper()
    if channel not in CHANNELS:
        raise ConflictError(f"不支持的支付渠道: {channel}")

    session = db.get(ParkingSession, session_id)
    if not session:
        raise NotFoundError("停车记录不存在")
    if session.status == parking.STATUS_PAID:
        raise ConflictError("该笔停车费已结清")
    if session.status == parking.STATUS_EXITED:
        raise ConflictError("车辆已离场")
    if session.amount_cents <= 0:
        raise ConflictError("当前无待缴费用")

    # 复用同金额、同渠道、未过期的待支付订单，避免用户重复点击产生多笔订单
    existing = db.scalar(
        select(PaymentOrder)
        .where(
            PaymentOrder.session_id == session.id,
            PaymentOrder.status == "PENDING",
            PaymentOrder.channel == channel,
            PaymentOrder.amount_cents == session.amount_cents,
            PaymentOrder.expires_at > now(),
        )
        .order_by(PaymentOrder.created_at.desc())
        .limit(1)
    )
    if existing:
        return {"order": serialize_order(existing), "reused": True}

    _cancel_stale_orders(db, session, session.amount_cents)

    order_no = _new_order_no()
    qr_content, pay_url, trade_no = _gateway_payload(channel, order_no, session.amount_cents)
    order = PaymentOrder(
        order_no=order_no,
        session_id=session.id,
        plate_no=session.plate_no,
        channel=channel,
        amount_cents=session.amount_cents,
        billed_minutes=session.billed_minutes,
        status="PENDING",
        qr_content=qr_content,
        pay_url=pay_url,
        trade_no=trade_no,
        expires_at=now() + timedelta(seconds=settings.payment_expire_seconds),
    )
    db.add(order)
    db.flush()
    events.emit(
        db,
        type="PAYMENT",
        title="待支付订单",
        message=f"{session.plate_no} 待缴 {order.amount_cents / 100:.2f} 元（{CHANNELS[channel]['label']}）",
        payload={"order_no": order_no, "session_id": session.id, "channel": channel},
    )
    return {"order": serialize_order(order), "reused": False}


def get_order(db: Session, order_no: str) -> PaymentOrder:
    order = db.scalar(select(PaymentOrder).where(PaymentOrder.order_no == order_no))
    if not order:
        raise NotFoundError("订单不存在")
    return order


def _expire_if_needed(db: Session, order: PaymentOrder) -> None:
    if order.status == "PENDING" and order.expires_at <= now():
        order.status = "EXPIRED"
        events.emit(
            db,
            type="PAYMENT",
            title="订单超时关闭",
            message=f"{order.order_no} 超时未支付，已关闭",
            level="WARN",
            payload={"order_no": order.order_no},
        )


def mark_paid(db: Session, order_no: str, *, trade_no: Optional[str] = None, source: str = "MOCK") -> dict:
    order = get_order(db, order_no)
    if order.status == "PAID":
        # 幂等：重复回调直接返回既有结果
        session = db.get(ParkingSession, order.session_id)
        return {"order": serialize_order(order), "session": parking.serialize_session(session) if session else None, "idempotent": True}
    _expire_if_needed(db, order)
    if order.status != "PENDING":
        raise PaymentError(f"订单状态为 {order.status}，无法支付")

    order.status = "PAID"
    order.paid_at = now()
    order.trade_no = trade_no or order.trade_no

    session = db.get(ParkingSession, order.session_id)
    if not session:
        raise NotFoundError("停车记录不存在")
    parking.mark_paid(db, session, order)
    db.flush()
    logger.info("order paid", extra={"extra_fields": {"order_no": order_no, "source": source}})
    return {"order": serialize_order(order), "session": parking.serialize_session(session), "idempotent": False}


def handle_notify(db: Session, body: str, signature: str) -> dict:
    """第三方异步回调入口：验签 → 幂等入账。"""
    if not verify_notify_signature(body, signature):
        raise PaymentError("回调签名校验失败", code="INVALID_SIGNATURE", status_code=401)
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise PaymentError("回调报文格式错误") from exc
    order_no = payload.get("order_no")
    if not order_no:
        raise PaymentError("回调缺少 order_no")
    return mark_paid(db, order_no, trade_no=payload.get("trade_no"), source="NOTIFY")


def cancel_order(db: Session, order_no: str) -> dict:
    order = get_order(db, order_no)
    if order.status == "PAID":
        raise ConflictError("已支付订单不可取消")
    if order.status == "PENDING":
        order.status = "CANCELLED"
        db.flush()
    return {"order": serialize_order(order)}
