"""路由聚合。"""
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

api_router = APIRouter()
api_router.include_router(routes_auth.router)
api_router.include_router(routes_entry.router)
api_router.include_router(routes_exit.router)
api_router.include_router(routes_payments.router)
api_router.include_router(routes_gates.router)
api_router.include_router(routes_vision.router)
api_router.include_router(routes_sim.router)
api_router.include_router(routes_sessions.router)
