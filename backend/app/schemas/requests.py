"""请求/响应模型：所有输入在边界处校验。"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ManualPlateRequest(BaseModel):
    plate_no: str = Field(min_length=4, max_length=16)
    plate_color: str = Field(default="BLUE", max_length=16)
    entry_time: Optional[datetime] = None


class CreateOrderRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    channel: str = Field(default="WECHAT", max_length=16)

    @field_validator("channel")
    @classmethod
    def _upper(cls, value: str) -> str:
        return value.upper()


class PayRequest(BaseModel):
    trade_no: Optional[str] = Field(default=None, max_length=64)


class GateActionRequest(BaseModel):
    reason: Optional[str] = Field(default="人工操作", max_length=120)


class SimEntryRequest(BaseModel):
    plate_no: Optional[str] = Field(default=None, max_length=16)
    plate_color: str = Field(default="BLUE", max_length=16)
    park_minutes: Optional[int] = Field(default=None, ge=0, le=60 * 24 * 30)
    seed: Optional[int] = None


class SimExitRequest(BaseModel):
    plate_no: Optional[str] = Field(default=None, max_length=16)
    channel: str = Field(default="WECHAT", max_length=16)
    auto_pay: bool = False


class SimCycleRequest(BaseModel):
    plate_no: Optional[str] = Field(default=None, max_length=16)
    plate_color: str = Field(default="BLUE", max_length=16)
    park_minutes: int = Field(default=125, ge=0, le=60 * 24 * 30)
    channel: str = Field(default="WECHAT", max_length=16)


class PlateCandidateOut(BaseModel):
    plate_no: str
    confidence: float
    bbox: List[int]
    plate_color: str


class VisionResponse(BaseModel):
    plate_no: Optional[str] = None
    confidence: Optional[float] = None
    plate_color: Optional[str] = None
    bbox: Optional[List[int]] = None
    engine: Optional[str] = None
    candidates: List[PlateCandidateOut] = []
    images: dict = {}
    steps: List[dict] = []
