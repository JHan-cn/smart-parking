"""模拟终端：合成抓拍 → 走完整识别链路，便于无硬件环境下演示与联调。

路由总览（前缀 /api/sim，均需运营人员登录态）：
- GET  /plates   返回演示用预设车牌列表
- POST /capture  合成一张抓拍图并识别，返回识别结果与原图/标注图，不落库
- POST /entry    模拟车辆入场：合成抓拍 → 识别 → 建档，可指定已停车时长
- POST /exit     模拟车辆出场：识别 → 计费 → 出单，可选自动支付并抬杆
- POST /cycle    一键全流程：入场 → 出口识别 → 计费 → 支付 → 出口抬杆

与真实终端接口（/entry、/exit）的差别在于「图片从哪来」：
这里由 camera.render 按车牌号程序化合成，无需相机与真实车牌图片。
"""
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
    """随机生成一个「粤B」开头的演示车牌（后 5 位从排除易混字符的字符集取）。"""
    return "粤B" + "".join(random.choice(_PLATE_CHARS) for _ in range(5))


def _capture(plate_no: str, plate_color: str, angle: str = "rear", seed: Optional[int] = None) -> dict:
    """合成抓拍图 → 跑真实识别 → 落盘快照，返回 {frame, images, recognition}。

    参数：
    - plate_no：要画在车牌上的号码；plate_color：车牌底色（BLUE/GREEN/YELLOW 等）；
    - angle：视角（rear 为出口后拍），seed 固定后可复现同一张图，便于调试。

    返回的 recognition 与真实相机链路的识别结果同构，
    因此后续 parking.entry / quote_exit 可以直接复用，无需区分来源。
    异常：RecognitionError（合成图仍识别失败，通常说明画牌参数异常）。
    """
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
    """GET /api/sim/plates —— 返回演示预设车牌（需登录）。

    前端在仿真面板里把这些车牌做成快捷选择按钮，点击即可带入抓拍参数。
    """
    return {"plates": DEMO_PLATES}


@router.post("/capture")
def capture(payload: SimEntryRequest, operator: Operator = Depends(get_current_operator)) -> dict:
    """POST /api/sim/capture —— 合成抓拍 + 识别（需登录，不写数据库）。

    入参：plate_no 为空则随机生成；plate_color 车牌底色；seed 可复现同一张图。
    流程：标准化车牌（normalize_plate 统一中文格式）→ 合成图 → 识别 → 返回结果。
    返回 plate_no（期望号码）、recognition（实际识别结果）、images（图片地址）、
    match（识别是否与期望一致，用于评估识别准确率）。
    """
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
    """POST /api/sim/entry —— 模拟车辆入场（需登录，写数据库）。

    入参：plate_no 可为空（随机生成）、plate_color、park_minutes（
    表示「已停车多少分钟」，用于伪造入场时间以便后续计费演示）、seed。

    流程：合成抓拍 → 识别 → 以识别结果为准调用 parking.entry 建档
    （source=SIMULATOR，入场时间 = 当前时间 - park_minutes）→ 提交事务。
    返回：recognition、images、会话/车辆信息、GATE-IN 闸机状态。
    """
    plate = parking.normalize_plate(payload.plate_no) if payload.plate_no else _random_plate()
    shot = _capture(plate, payload.plate_color, angle="rear", seed=payload.seed)
    # 用 park_minutes 回拨入场时间，使出场时能算出可观的停车费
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
    """POST /api/sim/exit —— 模拟车辆出场（需登录，写数据库）。

    入参：plate_no 指定车牌；channel 支付渠道（默认 WECHAT）；auto_pay 是否自动支付。

    选车逻辑：指定车牌时取该车在场会话；否则回退到「最近一辆 PARKED/EXITING」的会话，
    这样演示时无需记忆车牌。
    流程：合成出口抓拍 → 识别 → quote_exit 计费（会推进状态到 EXITING）
    → 可支付时创建订单；auto_pay=True 时立刻 mark_paid 并返回已抬杆的 GATE-OUT。
    返回：recognition、images、会话与费用、order（可能为 None）、gate。
    异常：NotFoundError（没有在场车辆）。
    """
    session = parking.active_session(db, payload.plate_no) if payload.plate_no else None
    if not session:
        # 未指定车牌（或该车不在场）时，退化为「取最近入场的一辆在场车」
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
    """POST /api/sim/cycle —— 一键全流程演示（需登录，写数据库）。

    一键全流程：入场 → 识别 → 计费 → 支付 → 抬杆。回杆由前端「车辆驶离」或超时兜底触发。

    入参：plate_no 为空则随机、plate_color、park_minutes（默认 125 分钟，
    保证能产生费用）、channel 支付渠道。
    流程分四段并逐段写入 steps（ENTRY / EXIT_RECOGNIZE / BILLING /
    PAYMENT_ORDER / PAYMENT_SUCCESS），每段带中文说明，供前端做时间轴动画。
    返回：plate_no、steps、入场/出场图片、会话、费用、order、GATE-OUT 闸机状态。
    """
    plate = payload.plate_no or _random_plate()
    steps: list[dict] = []

    entry_shot = _capture(plate, payload.plate_color, angle="rear")
    # 用 park_minutes 回拨入场时间，保证计费金额非零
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