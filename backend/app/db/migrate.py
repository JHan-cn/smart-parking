"""极简版本化迁移执行器：每个版本提供 upgrade/downgrade，支持回滚。"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import text

from app.db.models import Base
from app.db.session import engine

logger = logging.getLogger(__name__)


def _upgrade_001(conn) -> None:
    Base.metadata.create_all(bind=engine)


def _downgrade_001(conn) -> None:
    Base.metadata.drop_all(bind=engine)


MIGRATIONS = [
    ("001_init", _upgrade_001, _downgrade_001),
]


def _ensure_table() -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                " version VARCHAR(64) PRIMARY KEY,"
                " applied_at DATETIME NOT NULL)"
            )
        )


def _applied_versions() -> set[str]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
    return {row[0] for row in rows}


def upgrade() -> list[str]:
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
