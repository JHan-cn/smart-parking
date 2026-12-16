"""停车业务编排：入场建档、出场报价、支付成功放行、车辆离场归档。

事务边界：所有写操作在同一 Session 内完成，路由层统一提交；
跨表写入（会话 + 车辆 + 事件 + 道闸）依靠 unit_of_work 保证原子性。

会话状态机（ParkingSession.status）：
    PARKED（在场）→ EXITING（已报价待缴）→ PAID（已缴费可离场）→ EXITED（已离场归档）
- 免费停车时报价会直接跳过 EXITING/PAID 落到「已结清并抬杆」的等价状态；
- 重复入场、报价覆盖等情况会把旧会话强制归档，保证同一车牌至多一条活跃会话。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError
from app.db.models import Gate, ParkingSession, PaymentOrder, Vehicle, now
from app.services import billing, events, gate as gate_service
from app.services.billing import FeeQuote

logger = logging.getLogger(__name__)

STATUS_PARKED = "PARKED"
STATUS_EXITING = "EXITING"
STATUS_PAID = "PAID"
STATUS_EXITED = "EXITED"

_PLATE_CLEAN = re.compile(r"[^京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼A-Z0-9]")


def normalize_plate(raw: str) -> str:
    """车牌归一化：去空格、转大写、剔除所有非车牌字符。

    保留的字符集合为「省份简称 + 字母 + 数字」，
    这样识别结果里夹带的「·」「-」「京A·」等分隔符都会被清掉。
    长度 < 6 视为非法（最短的新能源/普通车牌也至少 6 位），抛 ConflictError（HTTP 409）。
    """
    plate = _PLATE_CLEAN.sub("", (raw or "").upper().replace(" ", ""))
    if len(plate) < 6:
        raise ConflictError(f"车牌号格式不正确: {raw}")
    return plate


def serialize_session(session: ParkingSession) -> dict:
    """把停车会话转成前端展示用的扁平字典。

    关键派生字段：
    - duration_text：以「当前时间或出场时间」为终点动态计算，未离场时是实时停车时长；
    - amount_cents / paid_amount_cents：应收与实收分列，便于展示「已付/待付」；
    - order_no：最近一次关联的支付订单号，前端可据此跳转订单详情。
    所有 datetime 统一转 ISO 字符串（精确到秒），None 值保持 None。
    """
    return {
        "id": session.id,
        "plate_no": session.plate_no,
        "plate_color": session.plate_color,
        "spot_no": session.spot_no,
        "entry_time": session.entry_time.isoformat(timespec="seconds"),
        "entry_snapshot": session.entry_snapshot,
        "entry_confidence": session.entry_confidence,
        "entry_source": session.entry_source,
        "exit_time": session.exit_time.isoformat(timespec="seconds") if session.exit_time else None,
        "exit_snapshot": session.exit_snapshot,
        "exit_confidence": session.exit_confidence,
        "status": session.status,
        "billed_minutes": session.billed_minutes,
        "duration_text": billing.format_duration(
            int(((session.exit_time or now()) - session.entry_time).total_seconds() // 60)
        ),
        "amount_cents": session.amount_cents,
        "paid_amount_cents": session.paid_amount_cents,
        "paid_at": session.paid_at.isoformat(timespec="seconds") if session.paid_at else None,
        "order_no": session.order_no,
        "created_at": session.created_at.isoformat(timespec="seconds"),
    }


def active_session(db: Session, plate_no: str) -> Optional[ParkingSession]:
    """查该车牌当前的「活跃会话」（PARKED / EXITING / PAID 三种状态之一）。

    EXITED 是终态、不参与查询；同车牌理论上至多一条活跃记录，
    但为防御脏数据仍按入场时间倒序取最新一条。
    找不到返回 None（不抛异常），由调用方按场景决定是报错还是继续。
    """
    plate = normalize_plate(plate_no)
    return db.scalar(
        select(ParkingSession)
        .where(ParkingSession.plate_no == plate, ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID]))
        .order_by(ParkingSession.entry_time.desc())
        .limit(1)
    )


def _allocate_spot(db: Session) -> str:
    """分配车位号：从 P001 起找第一个未被活跃会话占用的编号。

    实现方式：先一次性查出所有已占用的车位号集合，再在内存里线性递增探测，
    比「逐个车位发 SQL 查」少 N 次往返；车位数（capacity）通常只有几百，
    内存开销可忽略。

    注意：这是「查完再选」的乐观分配，并发入场理论上可能撞号；
    demo 场景下入口只有一个（单闸机串行放行），因此未额外加锁。
    """
    used = {
        row[0]
        for row in db.execute(
            select(ParkingSession.spot_no).where(
                ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID]),
                ParkingSession.spot_no.is_not(None),
            )
        ).all()
    }
    index = 1
    while f"P{index:03d}" in used:
        index += 1
    return f"P{index:03d}"


def _upsert_vehicle(db: Session, plate_no: str, plate_color: str) -> None:
    """维护车辆档案（Vehicle 表）：老车累加到访次数并刷新最近出现时间，新车建档。

    这张表是「车牌 → 常客/黑名单」类运营功能的基础，
    也是判断车辆是否首次到访的依据（visit_count == 1）。
    """
    vehicle = db.scalar(select(Vehicle).where(Vehicle.plate_no == plate_no))
    if vehicle:
        vehicle.visit_count += 1
        vehicle.last_seen_at = now()
    else:
        db.add(Vehicle(plate_no=plate_no, plate_color=plate_color, visit_count=1))


def _archive_exited(db: Session, session: ParkingSession, reason: str = "AUTO") -> None:
    """把一条会话强制归档为 EXITED，并广播离场事件。

    用途：处理「同一车牌再次入场但旧记录还活跃」「已缴费车辆再次报价」等异常路径，
    避免脏数据长期占用车位。

    参数 reason 说明归档原因（会写进事件 payload 供追溯）：
    - ENTRY_OVERWRITE_xxx：重复入场覆盖旧会话；
    - QUOTE_OVERWRITE_PAID：已缴费车辆重复报价；
    - FORCE_FREE：强制免费放行（事件级别提升为 WARN，因为涉及费用减免）。

    副作用：若金额为 0 且未记缴费时间，会补一个 paid_at，使记录在报表里
    仍被视为「已结清」，不会污染欠费统计。
    """
    session.status = STATUS_EXITED
    if not session.exit_time:
        session.exit_time = now()
    if not session.paid_at and session.amount_cents == 0:
        session.paid_at = now()
    events.emit(
        db,
        type="EXIT",
        title="车辆离场（自动归档）",
        message=f"{session.plate_no} {reason}，车位 {session.spot_no} 释放",
        level="WARN" if reason == "FORCE_FREE" else "INFO",
        payload={"session_id": session.id, "plate_no": session.plate_no, "spot_no": session.spot_no, "reason": reason},
    )


def entry(
    db: Session,
    *,
    plate_no: str,
    plate_color: str = "BLUE",
    snapshot: Optional[str] = None,
    confidence: Optional[float] = None,
    source: str = "CAMERA",
    entry_time: Optional[datetime] = None,
) -> dict:
    """车辆入场：校验 → 建档 → 分配车位 → 写事件 → 抬入口闸。

    参数：
    - plate_no：车牌（会先经 normalize_plate 归一化）；
    - plate_color / snapshot / confidence / source：识别元数据，
      snapshot 是抓拍图 URL，confidence 是识别置信度，source 为 CAMERA/MANUAL/SIM；
    - entry_time：入场时间，缺省当前时间；仿真/补录场景可回拨。

    返回 {"session": 会话字典, "spot_no": 分配的车位号}。

    异常与分支：
    1) 该车已有 PARKED 活跃会话 → ConflictError「已在场」（防止重复入场重复计费）；
    2) 已有 EXITING/PAID 会话（说明上次出场未归档）→ 先强制归档旧记录再建新会话；
    3) 在场车辆数达到 capacity → ConflictError(code="PARKING_FULL")，前端据此提示满位。

    副作用：更新 Vehicle 档案、写 ENTRY 事件、触发入口闸抬杆（trigger=ENTRY_APPROVED）。
    本函数只 flush 不 commit，事务由路由层统一提交。
    """
    plate = normalize_plate(plate_no)
    existing = active_session(db, plate)
    if existing:
        if existing.status == STATUS_PARKED:
            raise ConflictError(
                f"车辆 {plate} 已在场，入场时间 {existing.entry_time:%Y-%m-%d %H:%M}",
                details={"session": serialize_session(existing)},
            )
        _archive_exited(db, existing, reason=f"ENTRY_OVERWRITE_{existing.status}")
        db.flush()

    occupied = db.scalar(
        select(func.count(ParkingSession.id)).where(
            ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID])
        )
    ) or 0
    if occupied >= settings.parking_capacity:
        raise ConflictError("车位已满，禁止入场", code="PARKING_FULL")

    session = ParkingSession(
        plate_no=plate,
        plate_color=plate_color,
        spot_no=_allocate_spot(db),
        entry_time=entry_time or now(),
        entry_snapshot=snapshot,
        entry_confidence=confidence,
        entry_source=source,
        status=STATUS_PARKED,
    )
    db.add(session)
    _upsert_vehicle(db, plate, plate_color)
    db.flush()

    events.emit(
        db,
        type="ENTRY",
        title="车辆入场",
        message=f"{plate} 已入场，分配车位 {session.spot_no}",
        payload={"session_id": session.id, "plate_no": plate, "spot_no": session.spot_no},
    )
    gate_service.request_open(
        db, "GATE-IN", trigger="ENTRY_APPROVED", detail=f"{plate} 入场放行", operator="AUTOMATION"
    )
    return {"session": serialize_session(session), "spot_no": session.spot_no}


def quote_exit(db: Session, *, plate_no: str, snapshot: Optional[str] = None, confidence: Optional[float] = None) -> dict:
    """出场报价：算费并把会话推进到 EXITING（不改收费状态、不抬杆）。

    参数：
    - plate_no：车牌；
    - snapshot / confidence：出口抓拍图与识别置信度，用于留证。

    返回 {"session", "fee", "payable", "gate"}：
    - fee 是 billing.FeeQuote.to_dict() 的完整计费明细；
    - payable 表示是否还需缴费（金额为 0 时 false，此时已自动免费放行）；
    - gate 是出口闸当前状态，供前端提前渲染。

    分支：
    1) 无活跃会话 → NotFoundError（提示先入场）；
    2) 已是 PAID → 归档该会话并抛 ConflictError「已缴费可直接离场」
       （正常流程中离场归档由闸机地感回调完成，这里只处理异常重试）；
    3) 免费停车（金额为 0）→ 直接调用 _release 结清并抬杆，用户无需扫码。

    重要设计：报价本身不改变「已缴费」状态，重复报价会重新按当前时间算费
    （停车时间越长金额越高），因此每次报价都会覆盖 amount_cents。
    """
    plate = normalize_plate(plate_no)
    session = db.scalar(
        select(ParkingSession)
        .where(ParkingSession.plate_no == plate, ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID]))
        .order_by(ParkingSession.entry_time.desc())
        .limit(1)
    )
    if not session:
        raise NotFoundError("未找到在场记录，请确认车牌或先办理入场")

    if session.status == STATUS_PAID:
        _archive_exited(db, session, reason="QUOTE_OVERWRITE_PAID")
        db.flush()
        raise ConflictError("该车辆已完成缴费，可直接离场", details={"session": serialize_session(session)})

    fee: FeeQuote = billing.quote(session.entry_time, now())
    session.status = STATUS_EXITING
    session.exit_snapshot = snapshot or session.exit_snapshot
    session.exit_confidence = confidence if confidence is not None else session.exit_confidence
    session.amount_cents = fee.amount_cents
    session.billed_minutes = fee.duration_minutes
    db.flush()

    if fee.amount_cents == 0:
        _release(db, session, paid_cents=0, order_no=None, trigger="FREE_PARKING")

    return {
        "session": serialize_session(session),
        "fee": fee.to_dict(),
        "payable": fee.amount_cents > 0,
        "gate": gate_service.serialize_gate(gate_service.get_gate(db, "GATE-OUT")),
    }


def _release(db: Session, session: ParkingSession, *, paid_cents: int, order_no: Optional[str], trigger: str) -> None:
    """结清费用并放行：会话置 PAID、记录实收与订单号、抬出口闸。

    参数：
    - paid_cents：实收金额（分），免费放行时为 0；
    - order_no：关联的支付订单号，免费/人工放行时为 None；
    - trigger：抬杆触发来源（PAYMENT_SUCCESS / FREE_PARKING / MANUAL_RELEASE），写入审计。

    注意此处置 status=PAID 而非 EXITED：车辆此刻还没真正驶出，
    要等出口地感触发 mark_exited 才归档，这样「已缴费但未离场」的中间态可见。
    """
    session.paid_at = now()
    session.paid_amount_cents = paid_cents
    session.order_no = order_no or session.order_no
    session.status = STATUS_PAID
    session.exit_time = now()
    gate_service.request_open(
        db,
        "GATE-OUT",
        trigger=trigger,
        detail=f"{session.plate_no} 费用已结清，出口抬杆",
        operator="AUTOMATION",
    )


def mark_paid(db: Session, session: ParkingSession, order: PaymentOrder) -> None:
    """支付成功回调：把订单金额写入会话并放行，同时广播 PAYMENT 事件。

    参数：
    - session：待结清的停车会话；
    - order：已置为 PAID 的支付订单（金额、渠道、订单号由此取）。

    流程：_release（置 PAID + 抬出口闸）→ 写 PAYMENT 事件 → flush。
    幂等性由调用方（payment.mark_paid）保证：只有从 PENDING 迁移到 PAID 时才会走到这里，
    因此重复回调不会重复抬杆或重复记账。
    """
    _release(db, session, paid_cents=order.amount_cents, order_no=order.order_no, trigger="PAYMENT_SUCCESS")
    events.emit(
        db,
        type="PAYMENT",
        title="缴费成功",
        message=f"{session.plate_no} 支付 {order.amount_cents / 100:.2f} 元（{order.channel}），出口抬杆放行",
        payload={
            "session_id": session.id,
            "order_no": order.order_no,
            "amount_cents": order.amount_cents,
            "channel": order.channel,
        },
    )
    db.flush()


def mark_exited(db: Session, plate_no: Optional[str] = None) -> list[ParkingSession]:
    """车辆通过出口地感后归档：PAID → EXITED。

    指定车牌时只归档该车；未指定时按「最近一笔已缴费」归档，避免一次通过
    把多笔待离场记录一并作废。

    参数 plate_no：出口识别到的车牌，可缺省（识别失败时按时间兜底）。

    返回：本次被归档的会话列表（通常 0 或 1 条），调用方据此判断是否需要额外提示。

    说明：这是「PAID → EXITED」的唯一正常入口，由闸机地感回调（vehicle-passed）触发，
    因此出口抬杆后车必须真正压过地感，记录才会归档 —— 防止「缴费未出场」被误判为已离场。
    """
    stmt = select(ParkingSession).where(ParkingSession.status == STATUS_PAID)
    if plate_no:
        stmt = stmt.where(ParkingSession.plate_no == normalize_plate(plate_no))
        sessions = list(db.scalars(stmt).all())
    else:
        latest = db.scalar(stmt.order_by(ParkingSession.paid_at.desc()).limit(1))
        sessions = [latest] if latest else []
    for session in sessions:
        session.status = STATUS_EXITED
        events.emit(
            db,
            type="EXIT",
            title="车辆离场",
            message=f"{session.plate_no} 已驶离，车位 {session.spot_no} 释放",
            payload={"session_id": session.id, "plate_no": session.plate_no, "spot_no": session.spot_no},
        )
    db.flush()
    return sessions


def overview(db: Session) -> dict:
    """运营总览：一次聚合出首页大屏需要的所有指标。

    统计口径（「今日」均指服务器本地时间当天 00:00 起）：
    - occupied：当前在场车辆数（PARKED/EXITING/PAID 三种活跃状态之和）；
    - revenue_today_cents / orders_today：今日已支付订单的金额与笔数
      （以 PaymentOrder 为准，而非会话金额，避免未支付会话虚增营收）；
    - entries_today：今日入场车次；
    - avg_duration_minutes：今日已支付会话的平均计费时长（只算 billed_minutes>0 的记录）。

    返回还包含 capacity/available/occupancy_rate（上座率）、费率文案、
    全部闸机快照与服务端时间（前端据此校正本地时钟偏差）。

    说明：全部为只读查询，无 flush/commit；多次 count/sum 各发一条 SQL，
    在 demo 规模（百级数据）下完全可接受，不做额外缓存。
    """
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    occupied = db.scalar(
        select(func.count(ParkingSession.id)).where(
            ParkingSession.status.in_([STATUS_PARKED, STATUS_EXITING, STATUS_PAID])
        )
    ) or 0
    revenue_today = db.scalar(
        select(func.coalesce(func.sum(PaymentOrder.amount_cents), 0)).where(
            PaymentOrder.status == "PAID", PaymentOrder.paid_at >= today
        )
    ) or 0
    orders_today = db.scalar(
        select(func.count(PaymentOrder.id)).where(PaymentOrder.status == "PAID", PaymentOrder.paid_at >= today)
    ) or 0
    entries_today = db.scalar(
        select(func.count(ParkingSession.id)).where(ParkingSession.entry_time >= today)
    ) or 0
    avg_minutes = db.scalar(
        select(func.avg(ParkingSession.billed_minutes)).where(
            ParkingSession.paid_at >= today, ParkingSession.billed_minutes > 0
        )
    ) or 0
    return {
        "capacity": settings.parking_capacity,
        "occupied": occupied,
        "available": max(0, settings.parking_capacity - occupied),
        "occupancy_rate": round(occupied / settings.parking_capacity * 100, 1) if settings.parking_capacity else 0,
        "revenue_today_cents": int(revenue_today),
        "revenue_today_yuan": round(int(revenue_today) / 100, 2),
        "orders_today": int(orders_today),
        "entries_today": int(entries_today),
        "avg_duration_minutes": round(float(avg_minutes), 1),
        "rate_text": f"{settings.hourly_rate_cents / 100:.2f} 元 / 小时",
        "gates": [gate_service.serialize_gate(g) for g in gate_service.list_gates(db)],
        "server_time": now().isoformat(timespec="seconds"),
    }


def gate_snapshot(db: Session) -> list[dict]:
    """全部闸机的状态快照，供 WebSocket 建连首帧与轮询接口使用。"""
    return [gate_service.serialize_gate(g) for g in gate_service.list_gates(db)]


def gate_by_code(db: Session, code: str) -> Gate:
    """按编码取闸机实体（对 gate_service.get_gate 的转发，保持调用方只依赖本模块）。

    找不到时由底层抛 NotFoundError；保留这层薄封装是为了让路由层
    统一从 parking 服务取业务对象，减少跨模块 import 的耦合。
    """
    return gate_service.get_gate(db, code)