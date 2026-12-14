"""认证依赖：优先读取 httpOnly Cookie，其次 Authorization: Bearer。"""
from __future__ import annotations

import jwt
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AuthError, PermissionError_
from app.core.security import decode_token
from app.db.models import Operator
from app.db.session import get_db

ACCESS_COOKIE = "sp_access"
REFRESH_COOKIE = "sp_refresh"


def _extract_token(request: Request) -> str | None:
    token = request.cookies.get(ACCESS_COOKIE)
    if token:
        return token
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


def get_current_operator(request: Request, db: Session = Depends(get_db)) -> Operator:
    if not settings.auth_enabled:
        operator = db.scalar(select(Operator).limit(1))
        if operator:
            return operator
        return Operator(username="anonymous", display_name="未启用认证", role="ADMIN")

    token = _extract_token(request)
    if not token:
        raise AuthError("请先登录")
    try:
        payload = decode_token(token, "access")
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("登录已过期，请刷新令牌") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("令牌无效") from exc

    operator = db.get(Operator, payload.get("sub"))
    if not operator or not operator.is_active:
        raise AuthError("账号不存在或已停用")
    return operator


def require_admin(operator: Operator = Depends(get_current_operator)) -> Operator:
    if operator.role != "ADMIN":
        raise PermissionError_("需要管理员权限")
    return operator
