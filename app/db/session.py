"""数据库连接：启动时自动建库，提供会话工厂与事务上下文。"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import BASE_DIR, settings

logger = logging.getLogger(__name__)


def _probe_mysql(url_text: str) -> bool:
    """用短超时探活 MySQL，避免没装数据库的机器卡在启动阶段。"""
    url = make_url(url_text)
    server_url = url._replace(database=None) if url.database else url
    try:
        probe = create_engine(
            server_url,
            pool_pre_ping=True,
            connect_args={"connect_timeout": settings.mysql_probe_timeout},
        )
        with probe.connect() as conn:
            conn.execute(text("SELECT 1"))
        probe.dispose()
        return True
    except Exception as exc:  # 驱动缺失、连接拒绝、认证失败都走降级
        logger.warning("MySQL 探活失败：%s", exc)
        return False


def _resolve_database_url() -> str:
    """DATABASE_URL 留空或 auto 时自动选库：MySQL 可用就用 MySQL，否则用 SQLite。

    这样别人拿到项目不必先装 MySQL 也能跑起来，本机有 MySQL 时行为不变。
    """
    raw = (settings.database_url or "").strip()
    if raw and raw.lower() != "auto":
        return raw

    if _probe_mysql(settings.mysql_probe_url):
        return settings.mysql_probe_url

    db_path = (BASE_DIR / "storage" / "smart_parking.db").resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{db_path.as_posix()}"
    logger.warning("未检测到可用 MySQL，已自动切换 SQLite：%s", db_path)
    print(f"[数据库] 未检测到可用 MySQL，自动使用 SQLite：{db_path}", flush=True)
    return url


settings.database_url = _resolve_database_url()
if settings.is_sqlite:
    logger.info("database backend = sqlite")
else:
    make_url(settings.database_url)  # 尽早暴露 URL 语法错误
    print(f"[数据库] 使用 MySQL：{make_url(settings.database_url).render_as_string(hide_password=True)}", flush=True)


def _ensure_database() -> None:
    """MySQL 场景下若目标库不存在则自动创建（仅 CREATE DATABASE，不改结构）。"""
    url = make_url(settings.database_url)
    if not url.drivername.startswith("mysql") or not url.database:
        return
    # URL.set(database=None) 在 SQLAlchemy 2.0 中是「保持不变」，必须用 _replace
    server_url = url._replace(database=None)
    server_engine = create_engine(server_url, pool_pre_ping=True)
    try:
        with server_engine.connect() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{url.database}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
            conn.commit()
    finally:
        server_engine.dispose()


def _build_engine() -> Engine:
    kwargs: dict = {"pool_pre_ping": True, "future": True}
    if settings.is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs.update(pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow, pool_recycle=1800)
    return create_engine(settings.database_url, **kwargs)


_ensure_database()
engine: Engine = _build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def unit_of_work() -> Iterator[Session]:
    """多步写入统一走事务，异常自动回滚。"""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
