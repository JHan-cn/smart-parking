"""路由聚合。

把所有子路由挂到一个 api_router 上，由 main.py 统一加 /api 前缀。
这样「前缀」只有一处定义，子路由模块内部只关心自己的相对路径
（如 entry 模块写 /recognize，最终暴露为 /api/entry/recognize）。

挂载顺序按业务流程排列：认证 → 入场 → 出场 → 支付 → 道闸 → 视觉 → 仿真 → 查询。
顺序本身不影响路由匹配（路径各不相同），但保持业务顺序便于对照阅读。
"""
from fastapi import APIRouter

from app.api import (
    routes_auth,
    routes_entry,
    routes_exit,
    routes_gates,
    routes_payments,
    routes_sessions,
    routes_sim,
    routes_vision,
)

# 业务接口统一前缀 /api，WS 路由（routes_ws）由 main.py 单独挂载，
# 因为它需要的是裸路径 /ws，不加 API 前缀
api_router = APIRouter()
api_router.include_router(routes_auth.router)
api_router.include_router(routes_entry.router)
api_router.include_router(routes_exit.router)
api_router.include_router(routes_payments.router)
api_router.include_router(routes_gates.router)
api_router.include_router(routes_vision.router)
api_router.include_router(routes_sim.router)
api_router.include_router(routes_sessions.router)