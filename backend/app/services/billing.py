"""计费引擎：1 元/小时，按计费单位向上取整，支持免费时长与日封顶。

规则全部来自配置（HOURLY_RATE_CENTS / BILLING_UNIT_MINUTES / FREE_MINUTES / DAILY_CAP_CENTS），
便于不同车场按公示价格调整，无需改代码。

计费公式（金额一律用「分」为单位做整数运算，避免浮点误差）：
1) 停车时长 = ceil((出场时间 - 入场时间) / 60秒)，且至少 1 分钟；
2) 计费时长 = max(0, 停车时长 - 免费时长)；
3) 计费单位数 = ceil(计费时长 / 计费单位分钟)，计费时长为 0 则单位数为 0；
4) 应收金额 = 单位数 × 单价；
5) 日封顶：金额超过「跨天数 × 单日封顶」时按封顶值收取。

本模块纯函数化、不依赖数据库与 Session，便于单元测试与在任意上下文复用。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

from app.core.config import settings


def format_duration(minutes: int) -> str:
    """把分钟数格式化成中文可读时长，如 1450 → "1天0小时10分"。

    - 负数按 0 处理，避免异常输入产生 "-3分" 这类文案；
    - 天/小时为 0 时自动省略该段，但「分」始终保留，
      保证结果永不为空字符串（前端可直接展示）。
    """
    minutes = max(0, int(minutes))
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    parts = []
    if days:
        parts.append(f"{days}天")
    if hours:
        parts.append(f"{hours}小时")
    parts.append(f"{mins}分")
    return "".join(parts)


@dataclass
class FeeQuote:
    """一次计费试算的完整结果（值对象，不落库）。

    字段含义：
    - entry_time / exit_time：本次计费的起止时间；
    - duration_minutes：实际停车分钟数（已做至少 1 分钟的下限处理）；
    - billable_minutes：扣除免费时长后的计费分钟数；
    - billed_units / unit_minutes / unit_price_cents：计费单位数、单位时长、单价；
    - amount_cents：应收金额（分）；
    - free_minutes：生效的免费时长；
    - cap_applied：是否触发了日封顶；
    - breakdown：中文计费明细行，供前端/小票逐条展示。
    """
    entry_time: datetime
    exit_time: datetime
    duration_minutes: int
    billable_minutes: int
    billed_units: int
    unit_minutes: int
    unit_price_cents: int
    amount_cents: int
    free_minutes: int
    cap_applied: bool = False
    breakdown: List[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        """转成可直接 JSON 序列化的字典（时间转 ISO 字符串、金额附元单位）。

        在 amount_cents 之外额外给出 amount_yuan（保留两位小数），
        让前端无需自己处理「分→元」换算；duration_text 同理给出中文时长。
        """
        return {
            "entry_time": self.entry_time.isoformat(timespec="seconds"),
            "exit_time": self.exit_time.isoformat(timespec="seconds"),
            "duration_minutes": self.duration_minutes,
            "duration_text": format_duration(self.duration_minutes),
            "billable_minutes": self.billable_minutes,
            "billed_units": self.billed_units,
            "unit_minutes": self.unit_minutes,
            "unit_price_cents": self.unit_price_cents,
            "amount_cents": self.amount_cents,
            "amount_yuan": round(self.amount_cents / 100, 2),
            "free_minutes": self.free_minutes,
            "cap_applied": self.cap_applied,
            "breakdown": self.breakdown,
        }


def quote(entry_time: datetime, exit_time: Optional[datetime] = None) -> FeeQuote:
    """按配置费率试算一次停车费用，返回 FeeQuote。

    参数：
    - entry_time：入场时间（必填）；
    - exit_time：出场时间，缺省取当前时间；早于入场时间时钳制为入场时间
      （防止时钟漂移/补录错误导致负时长）。

    流程：算时长 → 扣免费时长 → 向上取整单位数 → 乘以单价 → 应用日封顶
    → 组装中文明细 breakdown。

    边界：停车时长为 0（进出同一秒）仍按 1 分钟计算，对应「不足一个计费单位按一个单位计」；
    免费时长覆盖全部停车时间时单位数为 0、金额为 0。
    """
    exit_time = exit_time or datetime.now()
    if exit_time < entry_time:
        exit_time = entry_time
    seconds = max(0.0, (exit_time - entry_time).total_seconds())
    # 只要发生过停放行为就至少计 1 分钟，对应「不足一个计费单位按一个单位计」
    duration_minutes = max(1, math.ceil(seconds / 60))

    billable = max(0, duration_minutes - settings.free_minutes)
    units = math.ceil(billable / settings.billing_unit_minutes) if billable > 0 else 0
    amount = units * settings.hourly_rate_cents

    cap_applied = False
    if settings.daily_cap_cents > 0 and amount > 0:
        days = max(1, math.ceil(duration_minutes / 1440))
        cap = days * settings.daily_cap_cents
        if amount > cap:
            amount = cap
            cap_applied = True

    breakdown: List[dict] = [
        {"label": "停车时长", "value": format_duration(duration_minutes)},
        {
            "label": "计费规则",
            "value": f"{settings.hourly_rate_cents / 100:.2f} 元 / {settings.billing_unit_minutes} 分钟（不足一个单位按一个单位计）",
        },
    ]
    if settings.free_minutes:
        breakdown.append({"label": "免费时长", "value": f"{settings.free_minutes} 分钟"})
    breakdown.append({"label": "计费时长", "value": format_duration(billable)})
    breakdown.append({"label": "计费单位数", "value": f"{units} 个"})
    if cap_applied:
        breakdown.append({"label": "日封顶", "value": f"已按 {settings.daily_cap_cents / 100:.2f} 元/天封顶"})

    return FeeQuote(
        entry_time=entry_time,
        exit_time=exit_time,
        duration_minutes=duration_minutes,
        billable_minutes=billable,
        billed_units=units,
        unit_minutes=settings.billing_unit_minutes,
        unit_price_cents=settings.hourly_rate_cents,
        amount_cents=amount,
        free_minutes=settings.free_minutes,
        cap_applied=cap_applied,
        breakdown=breakdown,
    )