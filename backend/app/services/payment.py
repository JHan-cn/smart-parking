"""支付网关（模拟）：微信 / 支付宝统一收单、二维码内容生成、回调验签与幂等入账。

真实接入时只需替换 _gateway_payload 与 notify 的来源校验，业务时序保持不变：
下单 → 二维码展示 → 第三方回调 → 订单置 PAID → 出口抬杆。

订单状态机：PENDING → PAID（正常）/ EXPIRED（超时）/ CANCELLED（用户或金额变更取消）。
- PAID 与 CANCELLED/EXPIRED 都是终态，重复操作会被拒绝或按幂等返回；
- 金额变更（如停车时间变长）会主动取消旧的 PENDING 订单，避免用户按旧价支付。

安全要点：
- 回调必须验签（verify_notify_signature），验签失败返回 401 且不入账；
- 入账前先判幂等，重复回调只返回既有结果，绝不重复抬杆/重复记账。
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
    """把支付订单转成前端字典，并补上渠道的展示信息。

    渠道展示字段（label 中文名、color 品牌色）来自 CHANNELS 常量表，
    未知渠道按微信兜底，保证前端渲染不会因为脏数据报错。
    qr_content 是扫码串（weixin:// 或 https://qr.alipay.com），前端据此生成二维码；
    pay_url 是本系统的收银台跳转地址，用于 PC 端「打开支付页」。
    """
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
    """生成商户订单号：SP + 秒级时间戳 + 4 位随机数。

    形如 SP202501011200001234，自带时间信息便于人工排查；
    末尾随机数降低同一秒并发下单的碰撞概率。
    注：这是 demo 级方案，真实环境应使用全局唯一 ID（雪花/数据库序列）并加唯一索引约束。
    """
    return f"SP{now():%Y%m%d%H%M%S}{secrets.randbelow(9000) + 1000}"


def _gateway_payload(channel: str, order_no: str, amount_cents: int) -> tuple[str, str, str]:
    """返回 (qr_content, pay_url, trade_no)，内容形态对齐真实网关的扫码串。

    - 支付宝：https 二维码 + 收银台跳转链接；
    - 微信：weixin://wxpay/bizpayurl 原生扫码串（真实客户端可直接识别）；
    - trade_no：模拟第三方交易号（MOCK + 12 位随机），回调时回写订单用于对账。

    真实接入时只需把这里替换成调用微信/支付宝 SDK 的统一下单接口，
    函数签名与返回值结构可保持不变，上层业务无需改动。
    """
    token = secrets.token_urlsafe(12)
    if channel == "ALIPAY":
        qr = f"https://qr.alipay.com/mock?biz_no={order_no}&amount={amount_cents}&token={token}"
        pay_url = f"{settings.public_base_url}/pay/{order_no}?channel=ALIPAY"
    else:
        qr = f"weixin://wxpay/bizpayurl?pr={token}&order={order_no}&fee={amount_cents}"
        pay_url = f"{settings.public_base_url}/pay/{order_no}?channel=WECHAT"
    return qr, pay_url, f"MOCK{secrets.randbelow(10**12):012d}"


def _cancel_stale_orders(db: Session, session: ParkingSession, amount_cents: int) -> None:
    """取消该会话下「金额已过期」的 PENDING 订单。

    场景：用户先看到 3 元报价生成订单但没付，停车时间变长后重新下单（金额变 5 元），
    此时旧的 3 元订单若仍可支付，会导致少收费。

    做法：把金额与新金额不一致的 PENDING 订单批量置为 CANCELLED，
    并为每笔取消写一条 WARN 级 PAYMENT 事件，保证资金相关变更全程留痕。
    """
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
    """为指定停车会话创建（或复用）支付订单。

    参数：
    - session_id：停车会话 ID（来自出场报价接口）；
    - channel：WECHAT / ALIPAY，大小写不敏感，非法值抛 ConflictError。

    返回 {"order": 订单字典, "reused": 是否复用了已有待支付订单}。

    校验顺序（先业务状态、再金额，报错信息更贴近用户处境）：
    1) 会话不存在 → NotFoundError；
    2) 已结清（PAID）→ ConflictError「已结清」；
    3) 已离场（EXITED）→ ConflictError「已离场」；
    4) 金额 ≤ 0 → ConflictError「无待缴费用」。

    复用策略：同会话 + 同渠道 + 同金额 + 未过期的 PENDING 订单直接返回（reused=True），
    避免用户重复点击产生多笔订单造成重复支付；金额变化时则先取消旧单再新建。
    有效期取配置 payment_expire_seconds，到期后由 _expire_if_needed 置为 EXPIRED。
    """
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
    """按商户订单号取订单实体，不存在抛 NotFoundError。

    注意：这里不做过期判定 —— 是否过期由 _expire_if_needed 在真正要变更状态时判断，
    这样「查询订单」接口能如实返回 PENDING（前端可自行展示倒计时），
    而不会因为查询这个读操作产生写副作用。
    """
    order = db.scalar(select(PaymentOrder).where(PaymentOrder.order_no == order_no))
    if not order:
        raise NotFoundError("订单不存在")
    return order


def _expire_if_needed(db: Session, order: PaymentOrder) -> None:
    """惰性过期：仅当订单仍是 PENDING 且已超过 expires_at 时置为 EXPIRED。

    采用「用到时才判」而非定时任务扫描，好处是无需后台调度器、
    也不会因为进程重启漏扫；代价是过期状态只有在后续操作触碰该订单时才落库。
    置为 EXPIRED 会写一条 WARN 级事件，便于运营观察用户放弃支付的情况。
    """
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
    """把订单置为已支付并驱动出场放行，是整个支付链路的核心落账点。

    参数：
    - order_no：商户订单号；
    - trade_no：第三方交易号（回调时传入并回写，用于对账）；
    - source：来源标记（MOCK 模拟支付 / NOTIFY 真实回调），只进日志不进库。

    返回 {"order", "session", "idempotent"}：idempotent=True 表示这是一次重复入账请求。

    处理顺序：
    1) 已是 PAID → 直接返回既有结果（幂等，不重复抬杆、不重复记账）；
    2) 惰性过期判定后仍非 PENDING（EXPIRED/CANCELLED）→ PaymentError「无法支付」；
    3) 置 PAID + 记录 paid_at/trade_no → 取会话 → parking.mark_paid（抬出口闸 + 写事件）。

    并发取舍：本实现依赖「先查状态再改」的乐观判断，未加数据库行锁；
    demo 单机串行场景足够，真实高并发下应给订单号加唯一约束并用条件更新（UPDATE ... WHERE status='PENDING'）。
    """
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
    """第三方异步回调入口：验签 → 幂等入账。

    参数：
    - body：回调原始报文字符串（必须用原文参与验签，不能用反序列化后的对象）；
    - signature：第三方签名头。

    步骤：
    1) 验签失败 → PaymentError(code="INVALID_SIGNATURE", status_code=401)，直接拒绝，绝不入账；
    2) 报文非合法 JSON → PaymentError「报文格式错误」；
    3) 缺少 order_no → PaymentError「缺少 order_no」；
    4) 交给 mark_paid 完成幂等入账。

    设计说明：先验签再解析，保证恶意报文连解析都不会被信任；
    返回结构与 mark_paid 一致，便于回调方与模拟支付共用同一套处理结果。
    """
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
    """用户主动取消订单。

    规则：
    - 已支付（PAID）→ ConflictError，资金已入账不可取消；
    - PENDING → 置 CANCELLED 并 flush；
    - EXPIRED/CANCELLED → 幂等返回当前状态，不报错（用户重复点取消是常见操作）。

    返回 {"order": 订单字典}，调用方据 status 决定提示文案。
    """
    order = get_order(db, order_no)
    if order.status == "PAID":
        raise ConflictError("已支付订单不可取消")
    if order.status == "PENDING":
        order.status = "CANCELLED"
        db.flush()
    return {"order": serialize_order(order)}