"""请求/响应模型：所有输入在边界处校验。

这一层只负责「格式校验」，不做业务判断（车牌是否合法、车位是否已满等），
业务规则留在 services 层。这样同一套校验能被多条入口复用，
也不会因为业务规则调整而频繁改动 schema。

字段约束全部用 Field(...) 声明：min_length/max_length 与数据库列宽对齐，
避免「校验通过但入库溢出」的尴尬；带 ge/le 的数值字段把非法输入挡在 422，
而不是等业务代码里再判断。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class LoginRequest(BaseModel):
    """登录入参。

    只做长度约束，不做复杂度校验——口令复杂度属于账号策略，
    放在注册/改密流程里；登录阶段只需能与历史散列匹配即可。
    """

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ManualPlateRequest(BaseModel):
    """人工录入入场的入参。

    plate_no 长度下限 4，覆盖新能源、使馆等短牌场景；上限 16 与
    parking_sessions.plate_no 列宽一致；
    entry_time 可选，用于补录历史入场时间，缺省由服务端取当前时间。
    """

    plate_no: str = Field(min_length=4, max_length=16)
    plate_color: str = Field(default="BLUE", max_length=16)
    entry_time: Optional[datetime] = None


class CreateOrderRequest(BaseModel):
    """创建支付订单的入参。

    session_id 为停车会话主键（uuid hex 长度 32，故下限给 8 留冗余）；
    channel 在校验器里统一转大写，避免前端传小写导致分支漏判。
    """

    session_id: str = Field(min_length=8, max_length=64)
    channel: str = Field(default="WECHAT", max_length=16)

    @field_validator("channel")
    @classmethod
    def _upper(cls, value: str) -> str:
        """把渠道名统一转成大写。

        参数 value：原始渠道字符串（如 wechat / Alipay）。
        返回：大写形式（WECHAT / ALIPAY）。

        在 schema 层归一化后，业务层就不必再写 .upper()，
        也不会因为前端大小写不一致而走进「未知渠道」分支。
        """
        return value.upper()


class PayRequest(BaseModel):
    """模拟支付确认的入参。

    trade_no 可选：真实网关会回传交易号，模拟场景可省略，
    由服务端生成一个假交易号并回填到订单。
    """

    trade_no: Optional[str] = Field(default=None, max_length=64)


class GateActionRequest(BaseModel):
    """人工抬杆/落杆的入参。

    reason 会写入 gate_events.detail 作为审计依据，
    因此默认值给了「人工操作」而不是空字符串。
    """

    reason: Optional[str] = Field(default="人工操作", max_length=120)


class SimEntryRequest(BaseModel):
    """仿真入场的入参（全部字段可选，便于一键演示）。

    plate_no 缺省时由服务端随机生成；
    park_minutes 用于把入场时间往前回拨，模拟「已停车 N 分钟」；
    seed 让随机车牌可复现，便于重复演示同一辆车。
    park_minutes 上限 30 天，避免造出过于离谱的历史数据。
    """

    plate_no: Optional[str] = Field(default=None, max_length=16)
    plate_color: str = Field(default="BLUE", max_length=16)
    park_minutes: Optional[int] = Field(default=None, ge=0, le=60 * 24 * 30)
    seed: Optional[int] = None


class SimExitRequest(BaseModel):
    """仿真出场的入参。

    auto_pay 为 True 时一步完成「出场识别 → 下单 → 支付 → 抬杆」，
    用于演示全自动流程；为 False 则只做出场识别，停在待缴费状态。
    """

    plate_no: Optional[str] = Field(default=None, max_length=16)
    channel: str = Field(default="WECHAT", max_length=16)
    auto_pay: bool = False


class SimCycleRequest(BaseModel):
    """仿真完整流程的入参（入场 → 停车 N 分钟 → 出场 → 支付）。

    park_minutes 默认 125 分钟——刚好跨过 1 小时计费单位，
    让演示默认就能看到非零费用，不必手动调参数。
    """

    plate_no: Optional[str] = Field(default=None, max_length=16)
    plate_color: str = Field(default="BLUE", max_length=16)
    park_minutes: int = Field(default=125, ge=0, le=60 * 24 * 30)
    channel: str = Field(default="WECHAT", max_length=16)


class PlateCandidateOut(BaseModel):
    """单个车牌候选（识别结果的响应模型）。

    bbox 为 [x1, y1, x2, y2] 像素坐标，供前端在原图上画框标注。
    """

    plate_no: str
    confidence: float
    bbox: List[int]
    plate_color: str


class VisionResponse(BaseModel):
    """识别接口的响应模型。

    业务字段全部可空：识别失败时返回 None 而不是报错，
    便于前端直接展示「未识别」状态；
    candidates 承载多候选（多车牌或重识别场景）；
    steps 是调试用的中间步骤描述，仅在调试模式下填充。
    """

    plate_no: Optional[str] = None
    confidence: Optional[float] = None
    plate_color: Optional[str] = None
    bbox: Optional[List[int]] = None
    engine: Optional[str] = None
    candidates: List[PlateCandidateOut] = []
    images: dict = {}
    steps: List[dict] = []