"""ORM 模型：运营账号、车辆、停车会话、支付订单、道闸、事件流水。

表关系概览：
- operators 1—N refresh_tokens：登录会话，可在服务端吊销；
- vehicles：车牌维度的长期画像，跨多次停车复用；
- parking_sessions：一次停车一行，状态机 PARKED→EXITING→PAID→EXITED；
- payment_orders N—1 parking_sessions：一次停车可多次下单，旧单会被作废；
- gates / gate_events：道闸当前状态 + 每次动作的审计流水；
- system_events：业务事件流水，同时是 WebSocket 断线补发的数据来源。

设计取舍：
- 主键统一用 uuid4().hex 字符串，避免自增 ID 暴露业务量，也便于将来分库；
- 金额一律用「分」存整数（*_cents），不存浮点，杜绝精度误差；
- 状态用字符串常量而非数据库枚举，读库排查直观，代价是缺编译期约束；
- 时间字段统一走 now()，保证全库精度一致（见 now 的说明）。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now() -> datetime:
    """系统使用本地时间（Asia/Shanghai）存储，展示层统一格式化。

    统一截断到秒：MySQL DATETIME 无小数位且会四舍五入，若不截断会出现
    “入场时间比出场时间晚 1 秒”的精度错位。

    返回：去掉微秒的当前本地时间。
    边界：整个项目只用这一个时间源（模型默认值与业务层 now() 都走它），
    将来测试里替换时钟只需改这一处。
    """
    return datetime.now().replace(microsecond=0)


def new_id() -> str:
    """生成 32 位十六进制主键（uuid4 去掉连字符）。

    返回：无连字符的 uuid4 字符串，长度 32，正好匹配各表 String(32) 列宽。
    用随机 UUID 而非自增：不泄露业务量，且业务层可以先构造对象再入库。
    """
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    """SQLAlchemy 2.0 声明式基类，所有 ORM 模型都继承它。

    migrate.py 的初始迁移直接调用 Base.metadata.create_all，
    因此新增表只需在这里定义模型，无需手写建表 SQL。
    """

    pass


class Operator(Base):
    """运营账号（后台登录用户）。

    password_hash 存的是 pbkdf2 散列（见 core/security），绝不存明文；
    is_active 是软禁用开关，停用后仍保留与历史审计的关联；
    last_login_at 由登录接口更新，用于判断账号是否闲置。
    """

    __tablename__ = "operators"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), default="管理员")
    role: Mapped[str] = mapped_column(String(16), default="ADMIN")
    is_active: Mapped[bool] = mapped_column(default=True)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class RefreshToken(Base):
    """刷新令牌记录，用于 access token 到期后换取新令牌。

    token_hash 存 SHA-256 摘要而非明文，库泄露也无法直接冒用；
    revoked_at 非空表示已吊销（登出或风控），保留行而不是删除以便追溯；
    expires_at 到期后同样视为无效，由鉴权逻辑判断。
    """

    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    operator_id: Mapped[str] = mapped_column(String(32), ForeignKey("operators.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Vehicle(Base):
    """车辆档案（车牌维度的长期画像，与单次停车解耦）。

    plate_no 唯一：同一车牌只一行，靠 upsert 维护；
    visit_count 每次入场 +1，可用于识别常客；
    first_seen_at / last_seen_at 记录首末次到访，支撑「新客/常客」判断。
    注意：这里不存停车明细，明细在 parking_sessions。
    """

    __tablename__ = "vehicles"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    plate_no: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    plate_color: Mapped[str] = mapped_column(String(16), default="BLUE")
    visit_count: Mapped[int] = mapped_column(Integer, default=0)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ParkingSession(Base):
    """一次停车会话（入场建行、出场归档），业务状态机的载体。

    状态流转：PARKED → EXITING（出口识别，生成报价）→ PAID（缴费完成）
    → EXITED（车辆真正驶离并归档）。EXITED 是终态。

    关键字段：
    - spot_no：入场时分配的车位号，出场释放；这里只留痕，不做唯一约束；
    - entry_* / exit_*：两侧的抓拍图、置信度、来源，用于事后核对；
    - billed_minutes / amount_cents：出场时的计费快照，
      冻结「当时按什么规则算了多少钱」，日后改费率不影响历史账单；
    - paid_amount_cents / paid_at / order_no：实付信息，
      实付可能小于应收（异常放行）也可能等于应收，故与应收分开存；
    - orders：与 payment_orders 的一对多关系，会话删除时级联清理。

    索引设计：
    - (status, entry_time)：查「当前在场车辆」与按时间排序的列表；
    - (plate_no, status)：按车牌查活跃会话（入场查重、出场定位），最高频路径。
    """

    __tablename__ = "parking_sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    plate_no: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    plate_color: Mapped[str] = mapped_column(String(16), default="BLUE")
    spot_no: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    entry_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=now)
    entry_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    entry_confidence: Mapped[Optional[float]] = mapped_column(nullable=True)
    entry_source: Mapped[str] = mapped_column(String(24), default="CAMERA")

    exit_time: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    exit_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    exit_confidence: Mapped[Optional[float]] = mapped_column(nullable=True)

    status: Mapped[str] = mapped_column(String(16), default="PARKED", index=True)
    billed_minutes: Mapped[int] = mapped_column(Integer, default=0)
    amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    paid_amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    order_no: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    orders: Mapped[list["PaymentOrder"]] = relationship(back_populates="session", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_sessions_status_entry", "status", "entry_time"),
        Index("ix_sessions_plate_status", "plate_no", "status"),
    )


class PaymentOrder(Base):
    """支付订单（一次停车可多次下单，例如停车变长后旧单作废、重新下单）。

    order_no 唯一：对外展示与回调匹配的凭据；
    status：PENDING → PAID / EXPIRED / CANCELLED，只允许单向流转；
    qr_content / pay_url：模拟网关返回的扫码内容与跳转地址；
    trade_no：支付平台侧交易号，回调时回填；
    billed_minutes：下单时冻结的计费分钟数，
      与 amount_cents 一起构成「这一单买的是哪段时间」，避免出场时口径漂移；
    expires_at：惰性过期的判定依据（用到才判，不依赖定时任务）。
    """

    __tablename__ = "payment_orders"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    order_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(String(32), ForeignKey("parking_sessions.id"), index=True)
    plate_no: Mapped[str] = mapped_column(String(16), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), default="WECHAT")
    amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    qr_content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    pay_url: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    trade_no: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    billed_minutes: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    session: Mapped[ParkingSession] = relationship(back_populates="orders")


class Gate(Base):
    """道闸当前状态（每个物理闸机一行）。

    state：CLOSED / OPENING / OPEN / CLOSING / FAULT。
    OPENING、CLOSING 是过渡态，由后台巡检推进到稳态，
    这样前端能看到「正在抬杆」而不是瞬间跳变；
    mode：AUTO 自动 / MANUAL 人工，MANUAL 下自动逻辑不覆盖人工动作；
    auto_close_at：兜底回杆时间，防止「抬杆后无车通过」导致闸机常开。
    这里只存当前快照，历史动作在 gate_events。
    """

    __tablename__ = "gates"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), default="IN")
    state: Mapped[str] = mapped_column(String(16), default="CLOSED")
    mode: Mapped[str] = mapped_column(String(8), default="AUTO")
    last_action_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    auto_close_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class GateEvent(Base):
    """道闸动作审计流水（只追加不修改）。

    action：RAISE / LOWER / PASS 等具体动作；
    trigger：触发来源（ENTRY_APPROVED / EXIT_PAID / MANUAL / TIMEOUT ...），
    用于回答「这次抬杆是谁、因为什么触发的」；
    operator：操作者，自动化动作记 AUTOMATION/SYSTEM，人工动作记账号名。
    """

    __tablename__ = "gate_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    gate_code: Mapped[str] = mapped_column(String(16), index=True)
    action: Mapped[str] = mapped_column(String(16))
    trigger: Mapped[str] = mapped_column(String(32))
    detail: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    operator: Mapped[str] = mapped_column(String(64), default="SYSTEM")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class SystemEvent(Base):
    """业务事件流水：既是大屏历史记录，也是 WebSocket 断线重连后的补发来源。

    type：ENTRY / EXIT / PAYMENT / GATE_STATE 等分类，前端按类型着色；
    level：INFO / WARN / ERROR，异常事件（如开闸无车通过）用 WARN 便于筛选；
    payload：结构化明细（JSON 列），与 WS 推送的 payload 完全一致，
    前端同一套渲染逻辑可同时消费接口数据与推送数据。
    """

    __tablename__ = "system_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    type: Mapped[str] = mapped_column(String(32), index=True)
    level: Mapped[str] = mapped_column(String(8), default="INFO")
    title: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(255))
    payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)