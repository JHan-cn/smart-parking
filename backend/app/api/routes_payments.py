"""支付接口：收单、查单、模拟扫码支付、第三方回调、取消。

路由总览（前缀 /api/payments）：
- GET  /channels                      列出支持的支付渠道元数据（无需登录）
- POST /orders                        为指定停车会话创建支付订单（需登录）
- GET  /orders/{order_no}             查询订单详情，供手机扫码页使用（无需登录）
- POST /orders/{order_no}/pay         模拟网关支付成功回调，触发入账与出口抬杆（无需登录）
- POST /orders/{order_no}/cancel      取消待支付订单（需登录）
- POST /notify                        第三方网关异步通知入口，验签 + 幂等入账（无需登录）

鉴权取舍说明：扫码支付页与第三方回调发生在「无运营人员登录态」的上下文，
因此查单/支付/回调三个接口不挂 get_current_operator，改为依靠
订单号不可猜测 + 签名校验（notify 的 X-Signature）来保证安全。
"""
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
    """GET /api/payments/channels —— 返回支持的支付渠道列表（无需登录）。

    数据来自 payment.CHANNELS，每项为 {code, label, ...}，
    前端据此渲染渠道选择按钮（微信/支付宝等）。
    """
    return {"channels": [{"code": code, **meta} for code, meta in payment.CHANNELS.items()]}


@router.post("/orders")
def create_order(
    payload: CreateOrderRequest,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """POST /api/payments/orders —— 为停车会话创建（或复用）支付订单（需登录）。

    入参（JSON）：session_id 必填，channel 默认 WECHAT（服务层会统一转大写）。

    服务层行为：
    - 校验会话存在、未结清、未离场、金额大于 0；
    - 若已有「同会话 + 同渠道 + 同金额 + 未过期」的 PENDING 订单则直接复用，
      返回 reused=True，避免用户连点产生多笔订单；
    - 金额变化时自动把旧的 PENDING 订单标记 CANCELLED。

    返回：{order, reused}，order 内含订单号、二维码内容、支付链接、有效期等。
    异常：NotFoundError（会话不存在）、ConflictError（已支付/已离场/无待缴费用/渠道不支持）。
    """
    result = payment.create_order(db, session_id=payload.session_id, channel=payload.channel)
    db.commit()
    return result


@router.get("/orders/{order_no}")
def get_order(order_no: str, db: Session = Depends(get_db)) -> dict:
    """GET /api/payments/orders/{order_no} —— 查询订单（无需登录）。

    手机扫码支付页使用，无需登录，仅返回脱敏后的账单信息。
    路径参数 order_no 即订单号；返回 {order: {...}}，字段经 serialize_order 脱敏，
    不含会话 ID 等内部标识，只保留支付页需要的金额、状态、车牌、过期时间。
    异常：NotFoundError（订单号不存在）。
    """
    order = payment.get_order(db, order_no)
    return {"order": payment.serialize_order(order)}


@router.post("/orders/{order_no}/pay")
def pay(order_no: str, payload: PayRequest | None = None, db: Session = Depends(get_db)) -> dict:
    """POST /api/payments/orders/{order_no}/pay —— 模拟支付成功（无需登录）。

    模拟第三方网关的支付成功回调（真实环境由微信/支付宝服务器异步推送）。

    入参：路径 order_no；可选 JSON body 中的 trade_no（不传则由服务层生成模拟交易号）。
    流程：mark_paid 幂等入账（重复调用不会重复记账）→ 读取出口闸机 → 提交事务。
    返回：mark_paid 的结果（订单 + 会话）+ gate（出口闸机当前状态，通常已抬杆）。

    异常：PaymentError（订单不存在、已关闭、已过期、金额与会话不符等）。
    """
    result = payment.mark_paid(db, order_no, trade_no=payload.trade_no if payload else None, source="MOCK_PAY")
    gate = gate_service.get_gate(db, "GATE-OUT")
    db.commit()
    return {**result, "gate": gate_service.serialize_gate(gate)}


@router.post("/orders/{order_no}/cancel")
def cancel(order_no: str, db: Session = Depends(get_db), operator: Operator = Depends(get_current_operator)) -> dict:
    """POST /api/payments/orders/{order_no}/cancel —— 取消待支付订单（需登录）。

    仅允许取消 PENDING 状态的订单；已支付订单会返回冲突错误，避免误退款。
    取消后会话回到可重新出单的状态，用户可以再次发起支付。
    返回：cancel_order 的结果（订单最新快照）。
    """
    result = payment.cancel_order(db, order_no)
    db.commit()
    return result


@router.post("/notify")
async def notify(request: Request, x_signature: str = Header(default="")) -> dict:
    """POST /api/payments/notify —— 第三方网关异步通知入口（无需登录）。

    异步通知入口：验签 + 幂等入账。
    读取原始请求体（不解析 JSON，因为签名针对原始字符串计算），
    要求请求头带 X-Signature，缺失直接 401；随后交给
    payment.handle_notify 做签名校验与幂等记账。

    这里单独开 unit_of_work 事务：回调不是 FastAPI 依赖注入的请求级会话，
    需要在验签失败时整体回滚，且不污染其他请求。

    返回 {code: "SUCCESS", order_no} 作为对网关的应答；
    异常：PaymentError（缺少签名 / 验签失败 / 订单异常）。
    """
    body = (await request.body()).decode("utf-8")
    if not x_signature:
        raise PaymentError("缺少签名头 X-Signature", code="MISSING_SIGNATURE", status_code=401)
    from app.db.session import unit_of_work

    with unit_of_work() as db:
        result = payment.handle_notify(db, body, x_signature)
    return {"code": "SUCCESS", "order_no": result["order"]["order_no"]}