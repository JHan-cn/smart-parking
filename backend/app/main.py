"""应用入口：生命周期（迁移/种子/引擎预热/道闸巡检）、中间件、异常处理、静态资源。"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import api_router
from app.api.routes_ws import router as ws_router
from app.core.config import settings
from app.core.errors import AppError
from app.core.logging import log_event, request_id_ctx, setup_logging
from app.db import migrate, seed
from app.db.session import SessionLocal, engine, unit_of_work
from app.services import events, gate as gate_service, vision

setup_logging(settings.log_level)
logger = logging.getLogger("app")

_ticker_task: asyncio.Task | None = None


def _gate_patrol_once() -> list[dict]:
    with unit_of_work() as db:
        return gate_service.advance(db)


async def _gate_patrol() -> None:
    """道闸巡检：驱动 OPENING→OPEN 与 CLOSING→CLOSED，并处理超时自动回杆。"""
    while True:
        try:
            changed = await asyncio.to_thread(_gate_patrol_once)
            for gate in changed or []:
                events.bus.publish(
                    {
                        "type": "GATE_STATE",
                        "level": "INFO",
                        "title": f"{gate['name']} → {gate['state']}",
                        "message": "道闸状态更新",
                        "payload": gate,
                    }
                )
        except Exception as exc:  # pragma: no cover
            logger.warning("gate patrol error: %s", exc)
        await asyncio.sleep(0.5)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.validate_runtime()
    settings.ensure_dirs()
    applied = migrate.upgrade()
    if applied:
        log_event(logger, "database migrated", versions=applied)
    with unit_of_work() as db:
        seed.seed(db)

    events.bus.bind_loop(asyncio.get_running_loop())
    global _ticker_task
    _ticker_task = asyncio.create_task(_gate_patrol())

    # 视觉引擎首次加载较慢（ONNX 会话初始化），放到线程里预热避免阻塞启动
    await asyncio.to_thread(vision.vision_service.warmup)
    log_event(logger, "startup complete", vision=vision.vision_service.engine_name, env=settings.app_env)
    try:
        yield
    finally:
        if _ticker_task:
            _ticker_task.cancel()
            try:
                await _ticker_task
            except asyncio.CancelledError:
                pass
        engine.dispose()
        log_event(logger, "shutdown complete")


app = FastAPI(
    title="智慧停车无人值守收费系统",
    version="1.0.0",
    description="车牌识别 · 自动计费 · 微信/支付宝模拟支付 · 道闸联动",
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Signature", "X-Requested-With"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    request.state.request_id = request_id
    token = request_id_ctx.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except AppError:
        raise
    finally:
        request_id_ctx.reset(token)
    elapsed = (time.perf_counter() - started) * 1000
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith(("/media", "/assets")):
        log_event(
            logger,
            "http request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            ms=round(elapsed, 1),
        )
    return response


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    request_id = request_id_ctx.get()
    if exc.status_code >= 500:
        logger.error("app error: %s", exc.message, exc_info=False)
    else:
        log_event(logger, "business error", code=exc.code, message=exc.message, path=request.url.path)
    return JSONResponse(status_code=exc.status_code, content=exc.to_payload(request_id))


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"field": ".".join(str(p) for p in err.get("loc", [])[1:]), "message": err.get("msg", "")}
        for err in exc.errors()
    ]
    payload = AppError(
        "参数校验失败", code="VALIDATION_ERROR", details={"fields": errors}
    ).to_payload(getattr(request.state, "request_id", request_id_ctx.get()))
    return JSONResponse(status_code=422, content=payload)


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error on %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "服务器内部错误，请联系管理员并提供请求ID",
                "request_id": getattr(request.state, "request_id", request_id_ctx.get()),
            }
        },
    )


app.include_router(api_router, prefix="/api")
app.include_router(ws_router)


@app.get("/api/health", tags=["system"])
def health() -> dict:
    """GET /api/health —— 存活探针（liveness）。

    只要进程能响应就返回 200，不检查任何外部依赖，
    用于容器/负载均衡判断「是否需要重启」。
    返回 status、当前环境标识与服务器时间。
    """
    return {"status": "ok", "env": settings.app_env, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}


@app.get("/api/ready", tags=["system"])
def ready() -> JSONResponse:
    """GET /api/ready —— 就绪探针（readiness）。

    与 health 的区别：这里会实际执行 SELECT 1 验证数据库可用。
    数据库正常返回 200 + {"ready": true}；异常返回 503 +
    {"ready": false, "checks": {"database": false, "database_error": ...}}，
    让编排系统在依赖未就绪时暂不把流量打进来。
    """
    checks = {"database": False}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = True
    except Exception as exc:  # pragma: no cover
        checks["database_error"] = str(exc)
    ok = checks["database"]
    return JSONResponse(status_code=200 if ok else 503, content={"ready": ok, "checks": checks})


settings.ensure_dirs()
app.mount("/media", StaticFiles(directory=str(settings.media_root)), name="media")

class SPAStaticFiles(StaticFiles):
    """前端单页应用托管：未命中的路径回落到 index.html，保证 /exit 等深链刷新可用。"""

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404:
                return await super().get_response("index.html", scope)
            raise


# 生产单端口部署：若前端已构建则直接托管（开发环境走 Vite）
_frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _frontend_dist.exists():
    app.mount("/", SPAStaticFiles(directory=str(_frontend_dist), html=True), name="frontend")