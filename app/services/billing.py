"""计费引擎：1 元/小时，按计费单位向上取整，支持免费时长与日封顶。

规则全部来自配置（HOURLY_RATE_CENTS / BILLING_UNIT_MINUTES / FREE_MINUTES / DAILY_CAP_CENTS），
便于不同车场按公示价格调整，无需改代码。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

from app.core.config import settings


def format_duration(minutes: int) -> str:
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
