"""初始化数据：管理员账号、出入口道闸。可重复执行。

「可重复执行」是硬要求：lifespan 每次启动都会调用，
所以所有写入都是「存在则跳过」的幂等语义，不会重复建账号或重复建闸机。
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password
from app.db.models import Gate, Operator

logger = logging.getLogger(__name__)


def seed(db: Session) -> None:
    """写入最小可运行数据集（幂等）。

    参数 db：调用方传入的会话，函数内部自己 commit。

    做两件事：
    1) 管理员账号：不存在才创建，密码取自配置并经 hash_password 散列；
       因此改 .env 里的 admin_password 后，已有库不会自动改密，需清库或走改密流程；
    2) 出入口道闸：GATE-IN / GATE-OUT 各一行，初始 CLOSED + AUTO 模式。
       业务代码按 code 查找闸机，这两个编码是约定，不可随意修改。

    设计取舍：这里不创建演示车辆与停车会话——演示数据由仿真接口按需生成，
    避免每次启动都往库里塞一批假记录、干扰真实的在场统计与营收数据。
    """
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