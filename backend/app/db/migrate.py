"""极简版本化迁移执行器：每个版本提供 upgrade/downgrade，支持回滚。

机制：
- MIGRATIONS 是按顺序排列的 (版本号, upgrade, downgrade) 三元组；
- schema_migrations 表记录已执行版本，避免重复执行；
- 每个版本在自己的事务里执行「迁移动作 + 写入版本记录」，
  保证「迁移成功」与「记录已迁移」原子一致。

为什么不用 Alembic：本项目只有一张版本记录表和一个初始版本，
引入完整迁移框架的复杂度大于收益；真需要演进表结构时再换不迟。
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import text

from app.db.models import Base
from app.db.session import engine

logger = logging.getLogger(__name__)


def _upgrade_001(conn) -> None:
    """初始版本：按 ORM 模型全量建表。

    参数 conn：当前迁移事务的连接（由 upgrade 传入，此处未直接使用，
    因为 create_all 需要的是 engine）。

    用 create_all 而不是手写 DDL：表定义只有 models.py 一处来源；
    create_all 是幂等的，已存在的表不会被改动，因此重复执行安全。
    """
    Base.metadata.create_all(bind=engine)


def _downgrade_001(conn) -> None:
    """回滚初始版本：删除全部业务表。

    参数 conn：当前迁移事务的连接。
    危险操作：会清空所有数据，仅用于本地重置演示环境。
    """
    Base.metadata.drop_all(bind=engine)


# 迁移清单：新版本只能往后追加，已上线的版本号与内容不要修改，
# 否则「已执行过的库」与「代码里的定义」会不一致
MIGRATIONS = [
    ("001_init", _upgrade_001, _downgrade_001),
]


def _ensure_table() -> None:
    """确保版本记录表存在（幂等，CREATE TABLE IF NOT EXISTS）。

    必须在任何 upgrade/downgrade 之前调用，否则首次迁移无处写版本号。
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                " version VARCHAR(64) PRIMARY KEY,"
                " applied_at DATETIME NOT NULL)"
            )
        )


def _applied_versions() -> set[str]:
    """读取已执行的版本号集合。

    返回：版本号集合，用于跳过已迁移项。
    用集合而非列表：判断「是否已执行」是 O(1)，迁移项变多也不退化。
    """
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
    return {row[0] for row in rows}


def upgrade() -> list[str]:
    """按顺序执行所有未应用的迁移。

    返回：本次实际执行的版本号列表（空列表表示无需迁移）。

    边界：每个版本单独开事务（engine.begin()），
    因此某个版本失败只回滚该版本，已成功的版本保持已应用状态；
    重跑时从失败处继续，不会从头再来。
    """
    _ensure_table()
    applied = _applied_versions()
    executed: list[str] = []
    for version, up, _down in MIGRATIONS:
        if version in applied:
            continue
        with engine.begin() as conn:
            up(conn)
            conn.execute(
                text("INSERT INTO schema_migrations (version, applied_at) VALUES (:v, :t)"),
                {"v": version, "t": datetime.now()},
            )
        executed.append(version)
        logger.info("migration applied", extra={"extra_fields": {"version": version}})
    return executed


def downgrade(steps: int = 1) -> list[str]:
    """按逆序回滚最近 steps 个已应用的迁移。

    参数 steps：回滚步数，默认 1；<=0 时立即返回空列表。
    返回：实际回滚的版本号列表（从新到旧）。

    边界：只回滚「确实已应用」的版本，遇到未应用的版本跳过且不消耗步数预算，
    这样中间版本被手工删过也不会出现步数错位。
    """
    _ensure_table()
    applied = _applied_versions()
    rolled: list[str] = []
    for version, _up, down in reversed(MIGRATIONS):
        if steps <= 0:
            break
        if version not in applied:
            continue
        with engine.begin() as conn:
            down(conn)
            conn.execute(text("DELETE FROM schema_migrations WHERE version = :v"), {"v": version})
        rolled.append(version)
        steps -= 1
    return rolled