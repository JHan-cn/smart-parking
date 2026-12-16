"""数据库连接：启动时自动建库，提供会话工厂与事务上下文。

模块导入即完成三件事（顺序不可颠倒）：
1) 解析 DATABASE_URL（留空或 auto 时探活 MySQL，连不上降级 SQLite）；
2) MySQL 场景下若目标库不存在则自动 CREATE DATABASE；
3) 构建引擎与 SessionLocal 工厂。

这样其他模块 `from app.db.session import SessionLocal` 时，
拿到的已经是可用连接，不需要额外的初始化调用。
"""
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
    """用短超时探活 MySQL，避免没装数据库的机器卡在启动阶段。

    参数 url_text：候选 MySQL 连接串。
    返回：能连通并执行 SELECT 1 则 True，否则 False。

    实现细节：连接时把 database 摘掉（_replace(database=None)），
    因为目标库可能还不存在，带着库名连会直接失败；
    失败一律吞掉异常只记 warning——探活的目的就是「失败也要继续启动」。
    """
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

    返回：最终使用的连接串。
    边界：显式配置了 DATABASE_URL 时直接返回，不做任何探活——
    尊重使用者的显式意图，连不上就让它在启动时报错，而不是悄悄换成 SQLite。
    SQLite 文件固定落在 storage/smart_parking.db，并自动创建父目录。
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


# 导入期即完成选库：后续所有模块拿到的 settings.database_url 都是最终结果
settings.database_url = _resolve_database_url()
if settings.is_sqlite:
    logger.info("database backend = sqlite")
else:
    make_url(settings.database_url)  # 尽早暴露 URL 语法错误
    print(f"[数据库] 使用 MySQL：{make_url(settings.database_url).render_as_string(hide_password=True)}", flush=True)


def _ensure_database() -> None:
    """MySQL 场景下若目标库不存在则自动创建（仅 CREATE DATABASE，不改结构）。

    只做建库，表结构交给 migrate.py 的版本化迁移——职责分离，
    避免「连接层偷偷改表」这种难以追踪的行为。
    SQLite 场景直接返回（文件库无需建库）。
    """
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
    """按数据库类型构建引擎，两种后端的参数差异都在这里收敛。

    SQLite：必须 check_same_thread=False，因为 FastAPI 的同步依赖
    与后台巡检线程会跨线程共用同一个连接池。
    MySQL：显式配置池大小/溢出数，并设 pool_recycle=1800 主动回收，
    规避 MySQL 默认 8 小时 wait_timeout 断连导致的「连接已失效」报错。

    pool_pre_ping=True 对两者都开：取连接前先探活，坏连接自动重建。
    """
    kwargs: dict = {"pool_pre_ping": True, "future": True}
    if settings.is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs.update(pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow, pool_recycle=1800)
    return create_engine(settings.database_url, **kwargs)


_ensure_database()
engine: Engine = _build_engine()
# autoflush=False：避免查询时隐式 flush 造成意外写入；
# expire_on_commit=False：commit 后对象仍可读，路由返回时无需重新查库
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：每个请求一个会话，请求结束必定关闭。

    返回：生成器，yield 出 Session 后由框架注入路由函数。

    注意这里既不 commit 也不 rollback：只负责释放连接。
    事务提交由路由层显式 db.commit() 控制；异常路径下未提交的改动随之丢弃。
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def unit_of_work() -> Iterator[Session]:
    """多步写入统一走事务，异常自动回滚。

    用法：with unit_of_work() as db: ... —— 正常退出自动 commit，
    任意异常自动 rollback 并重新抛出。

    适用场景：后台任务（道闸巡检、种子数据）这类没有 HTTP 请求上下文、
    又需要明确事务边界的地方；HTTP 路由里用 get_db 依赖 + 显式 commit。
    """
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()