"""认证接口：登录、刷新、登出、当前用户。访问令牌短时效 + 刷新令牌服务端存储并轮换。"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Dict, Tuple

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import ACCESS_COOKIE, REFRESH_COOKIE, get_current_operator
from app.core.config import settings
from app.core.errors import AuthError, RateLimitError
from app.core.security import (
    create_access_token,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)
from app.db.models import Operator, RefreshToken, now
from app.db.session import get_db
from app.schemas.requests import LoginRequest

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)

# 简单的登录失败限流：同一账号 5 分钟内最多 5 次失败
_FAIL_WINDOW = 300
_MAX_FAILS = 5
_failures: Dict[str, Tuple[int, float]] = {}


def _check_bruteforce(key: str) -> None:
    count, first_at = _failures.get(key, (0, 0.0))
    if count >= _MAX_FAILS and time.time() - first_at < _FAIL_WINDOW:
        raise RateLimitError("登录失败次数过多，请 5 分钟后再试")
    if time.time() - first_at >= _FAIL_WINDOW:
        _failures.pop(key, None)


def _note_failure(key: str) -> None:
    count, first_at = _failures.get(key, (0, 0.0))
    if time.time() - first_at >= _FAIL_WINDOW:
        count, first_at = 0, time.time()
    _failures[key] = (count + 1, first_at)


def _set_cookies(response: Response, access: str, refresh: str) -> None:
    secure = settings.app_env == "production"
    response.set_cookie(
        ACCESS_COOKIE,
        access,
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=settings.access_token_ttl_seconds,
        path="/",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh,
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=settings.refresh_token_ttl_seconds,
        path="/api/auth",
    )


def _issue(db: Session, operator: Operator, response: Response) -> dict:
    access = create_access_token(operator.id, operator.role, {"name": operator.display_name})
    refresh_token = new_refresh_token()
    db.add(
        RefreshToken(
            operator_id=operator.id,
            token_hash=hash_refresh_token(refresh_token),
            expires_at=now() + timedelta(seconds=settings.refresh_token_ttl_seconds),
        )
    )
    db.commit()
    _set_cookies(response, access, refresh_token)
    return {
        "user": {
            "id": operator.id,
            "username": operator.username,
            "display_name": operator.display_name,
            "role": operator.role,
        },
        "access_token": access,
        "expires_in": settings.access_token_ttl_seconds,
    }


@router.post("/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> dict:
    key = payload.username.lower()
    _check_bruteforce(key)
    operator = db.scalar(select(Operator).where(Operator.username == payload.username))
    if not operator or not verify_password(payload.password, operator.password_hash):
        _note_failure(key)
        raise AuthError("用户名或密码错误", code="INVALID_CREDENTIALS")
    if not operator.is_active:
        raise AuthError("账号已停用")
    _failures.pop(key, None)
    operator.last_login_at = datetime.now()
    return _issue(db, operator, response)


@router.post("/refresh")
def refresh(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise AuthError("缺少刷新令牌")
    record = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(token)))
    if not record or record.revoked_at or record.expires_at <= now():
        raise AuthError("刷新令牌已失效，请重新登录")
    operator = db.get(Operator, record.operator_id)
    if not operator or not operator.is_active:
        raise AuthError("账号不存在或已停用")
    # 轮换：旧刷新令牌立即失效，降低重放风险
    record.revoked_at = now()
    return _issue(db, operator, response)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        record = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(token)))
        if record and not record.revoked_at:
            record.revoked_at = now()
            db.commit()
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/api/auth")
    return {"ok": True}


@router.get("/me")
def me(operator: Operator = Depends(get_current_operator)) -> dict:
    return {
        "id": operator.id,
        "username": operator.username,
        "display_name": operator.display_name,
        "role": operator.role,
        "auth_enabled": settings.auth_enabled,
    }
