"""ORM 模型：运营账号、车辆、停车会话、支付订单、道闸、事件流水。"""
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
    """
    return datetime.now().replace(microsecond=0)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class Operator(Base):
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
    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    operator_id: Mapped[str] = mapped_column(String(32), ForeignKey("operators.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Vehicle(Base):
    __tablename__ = "vehicles"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    plate_no: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    plate_color: Mapped[str] = mapped_column(String(16), default="BLUE")
    visit_count: Mapped[int] = mapped_column(Integer, default=0)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ParkingSession(Base):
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
    __tablename__ = "gate_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    gate_code: Mapped[str] = mapped_column(String(16), index=True)
    action: Mapped[str] = mapped_column(String(16))
    trigger: Mapped[str] = mapped_column(String(32))
    detail: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    operator: Mapped[str] = mapped_column(String(64), default="SYSTEM")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class SystemEvent(Base):
    __tablename__ = "system_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    type: Mapped[str] = mapped_column(String(32), index=True)
    level: Mapped[str] = mapped_column(String(8), default="INFO")
    title: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(255))
    payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
