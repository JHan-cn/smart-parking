"""初始化数据：管理员账号、出入口道闸。可重复执行。"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password
from app.db.models import Gate, Operator

logger = logging.getLogger(__name__)


def seed(db: Session) -> None:
    if not db.scalar(select(Operator).where(Operator.username == settings.admin_username)):
        db.add(
            Operator(
                username=settings.admin_username,
                password_hash=hash_password(settings.admin_password),
                display_name="系统管理员",
                role="ADMIN",
            )
        )
        logger.info("seeded admin operator")

    gates = [
        ("GATE-IN", "入口道闸", "IN"),
        ("GATE-OUT", "出口道闸", "OUT"),
    ]
    for code, name, direction in gates:
        if not db.scalar(select(Gate).where(Gate.code == code)):
            db.add(Gate(code=code, name=name, direction=direction, state="CLOSED", mode="AUTO"))
            logger.info("seeded gate %s", code)
    db.commit()
