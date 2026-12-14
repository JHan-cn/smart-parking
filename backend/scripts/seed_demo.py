"""可选的演示数据脚本：生成近 7 天的历史停车与支付记录，让总览图表有内容。

用法： backend/.venv/Scripts/python.exe scripts/seed_demo.py
幂等：若已存在历史会话则跳过，不会重复灌数据。
"""
from __future__ import annotations

import random
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.db.models import ParkingSession, PaymentOrder, Vehicle, now  # noqa: E402
from app.db.session import unit_of_work  # noqa: E402
from app.db.migrate import upgrade  # noqa: E402
from app.services.billing import quote  # noqa: E402

PLATES = [
    "粤B12345", "粤B9Q7L2", "京A88888", "京N5T21", "沪C66T88", "浙B3K8M1",
    "苏E32K88", "川A5F2K9", "鲁A77777", "湘A2H6P3", "闽D8L4T6", "鄂A6C9V2",
]
CHANNELS = ["WECHAT", "WECHAT", "ALIPAY"]


def main() -> None:
    upgrade()
    with unit_of_work() as db:
        existing = db.scalar(
            select(func.count(ParkingSession.id)).where(ParkingSession.status == "EXITED")
        )
        if existing and existing > 3:
            print(f"已存在 {existing} 条历史记录，跳过演示数据生成")
            return

        rng = random.Random(20261119)
        current = now()
        created = 0
        for day_offset in range(6, -1, -1):
            base_day = current - timedelta(days=day_offset)
            count = rng.randint(4, 7) if day_offset else rng.randint(3, 5)
            for _ in range(count):
                plate = rng.choice(PLATES)
                entry_time = base_day.replace(
                    hour=rng.randint(8, 20), minute=rng.randint(0, 59), second=0
                )
                minutes = rng.choice([25, 48, 70, 95, 130, 185, 240, 310, 420])
                exit_time = entry_time + timedelta(minutes=minutes)
                if exit_time > current:
                    exit_time = current - timedelta(minutes=5)
                    if exit_time <= entry_time:
                        continue

                fee = quote(entry_time, exit_time)
                session = ParkingSession(
                    plate_no=plate,
                    plate_color="BLUE",
                    spot_no=f"P{rng.randint(1, 60):03d}",
                    entry_time=entry_time,
                    exit_time=exit_time,
                    status="EXITED",
                    billed_minutes=fee.duration_minutes,
                    amount_cents=fee.amount_cents,
                    paid_amount_cents=fee.amount_cents,
                    paid_at=exit_time,
                    entry_source="CAMERA",
                    entry_confidence=round(rng.uniform(0.93, 0.99), 4),
                )
                db.add(session)
                db.flush()

                channel = rng.choice(CHANNELS)
                order_no = f"SP{exit_time:%Y%m%d%H%M%S}{rng.randint(1000, 9999)}"
                db.add(
                    PaymentOrder(
                        order_no=order_no,
                        session_id=session.id,
                        plate_no=plate,
                        channel=channel,
                        amount_cents=fee.amount_cents,
                        billed_minutes=fee.duration_minutes,
                        status="PAID",
                        trade_no=f"MOCK{rng.randint(10**11, 10**12 - 1)}",
                        paid_at=exit_time,
                        created_at=exit_time - timedelta(minutes=2),
                        expires_at=exit_time + timedelta(minutes=3),
                        qr_content=f"weixin://wxpay/bizpayurl?pr=seed{order_no}",
                    )
                )
                session.order_no = order_no

                vehicle = db.scalar(select(Vehicle).where(Vehicle.plate_no == plate))
                if vehicle:
                    vehicle.visit_count += 1
                    vehicle.last_seen_at = exit_time
                else:
                    db.add(Vehicle(plate_no=plate, visit_count=1, first_seen_at=entry_time, last_seen_at=exit_time))
                created += 1

        # 再补「此刻仍在场」的车辆：让总览的在場数、车位占用、出口待缴费都不是 0
        parked_plates = ["粤B12345", "浙B3K8M1", "川A5F2K9"]
        for idx, plate in enumerate(parked_plates):
            entry_time = current - timedelta(minutes=25 + idx * 40)
            spot = f"P{idx + 11:03d}"
            parked = ParkingSession(
                plate_no=plate,
                plate_color="BLUE",
                spot_no=spot,
                entry_time=entry_time,
                status="PARKED",
                billed_minutes=0,
                amount_cents=0,
                paid_amount_cents=0,
                entry_source="CAMERA",
                entry_confidence=round(rng.uniform(0.93, 0.99), 4),
            )
            db.add(parked)

        # 一辆已识别出场、还没付款的车：让出口终端与收费流水里能看到「待支付」
        exiting = ParkingSession(
            plate_no="沪C66T88",
            plate_color="BLUE",
            spot_no="P021",
            entry_time=current - timedelta(minutes=150),
            exit_time=current - timedelta(minutes=3),
            status="EXITING",
            billed_minutes=0,
            amount_cents=0,
            paid_amount_cents=0,
            entry_source="CAMERA",
            exit_confidence=0.9612,
        )
        db.add(exiting)
        db.flush()

        fee = quote(exiting.entry_time, exiting.exit_time)
        pending_no = f"SP{current:%Y%m%d%H%M%S}0001"
        db.add(
            PaymentOrder(
                order_no=pending_no,
                session_id=exiting.id,
                plate_no=exiting.plate_no,
                channel="WECHAT",
                amount_cents=fee.amount_cents,
                billed_minutes=fee.duration_minutes,
                status="PENDING",
                created_at=current - timedelta(minutes=3),
                expires_at=current + timedelta(minutes=2),
                qr_content=f"weixin://wxpay/bizpayurl?pr=seed{pending_no}",
            )
        )
        exiting.order_no = pending_no
        exiting.billed_minutes = fee.duration_minutes
        exiting.amount_cents = fee.amount_cents

        print(
            f"已生成 {created} 条历史停车/支付记录"
            f"，另含 {len(parked_plates)} 辆在场车与 1 笔待支付订单"
        )


if __name__ == "__main__":
    main()
