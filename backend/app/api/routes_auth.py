"""认证接口：登录、刷新、登出、当前用户。访问令牌短时效 + 刷新令牌服务端存储并轮换。

路由总览（前缀 /api/auth）：
- POST /login   账号密码登录，签发访问令牌 + 刷新令牌，并以 HttpOnly Cookie 下发
- POST /refresh 用刷新令牌换新令牌对，旧刷新令牌立即吊销（轮换，防重放）
- POST /logout  吊销刷新令牌并清除浏览器 Cookie
- GET  /me      返回当前登录运营人员信息，前端用于判断登录态

令牌模型：
- 访问令牌：无状态 JWT，有效期短，放 Cookie(ACCESS_COOKIE)，业务接口靠它鉴权；
- 刷新令牌：随机串，只把哈希入库(refresh_tokens 表)，可服务端吊销，有效期长。
"""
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
    """登录前置限流：同一账号在 5 分钟窗口内失败满 5 次则直接拒绝。

    key 统一使用小写用户名，避免用大小写变体绕过计数；
    窗口过期后清空该账号的失败记录，让用户可以重新尝试。
    """
    count, first_at = _failures.get(key, (0, 0.0))
    if count >= _MAX_FAILS and time.time() - first_at < _FAIL_WINDOW:
        raise RateLimitError("登录失败次数过多，请 5 分钟后再试")
    if time.time() - first_at >= _FAIL_WINDOW:
        _failures.pop(key, None)


def _note_failure(key: str) -> None:
    """累计一次登录失败。

    first_at 只在窗口过期时重置，窗口期内保持不变，
    保证连续失败能稳定累加到阈值，而不会被每次都刷新起点。
    """
    count, first_at = _failures.get(key, (0, 0.0))
    if time.time() - first_at >= _FAIL_WINDOW:
        count, first_at = 0, time.time()
    _failures[key] = (count + 1, first_at)


def _set_cookies(response: Response, access: str, refresh: str) -> None:
    """把访问令牌与刷新令牌写入 HttpOnly Cookie。

    安全考量：
    - httponly=True：前端 JS 读不到令牌，降低 XSS 窃取风险；
    - samesite="lax"：跨站请求默认不携带，缓解 CSRF；
    - secure 仅在 production 打开：本地 http 调试仍能写入 Cookie。

    path 刻意区分：访问令牌全站可用（path="/"），
    刷新令牌只在 /api/auth 下发送，减少它出现在业务请求里的机会。
    """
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
    """签发一对新令牌并落库。

    返回体：{user, access_token, expires_in}。
    访问令牌额外回传明文，方便脚本/移动端等非浏览器客户端走 Authorization 头；
    刷新令牌只存哈希入库，库被读走也拿不到可用原文。
    """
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
    """POST /api/auth/login —— 账号密码登录（无需登录态）。

    入参：username、password（由 LoginRequest 在边界处校验长度）。
    流程：限流检查 → 查账号 → 校验密码哈希 → 校验启用状态 → 记录登录时间 → 签发令牌。
    返回：user 基本信息 + access_token + expires_in（秒），令牌同时写入 Cookie。

    异常：
    - RateLimitError(429)：同账号 5 分钟内失败 ≥5 次；
    - AuthError(INVALID_CREDENTIALS)：账号不存在或密码错误（刻意不区分，避免账号枚举）；
    - AuthError：账号已停用。
    """
    # 先做失败次数限流，避免暴力破解继续消耗密码哈希计算资源
    key = payload.username.lower()
    _check_bruteforce(key)
    operator = db.scalar(select(Operator).where(Operator.username == payload.username))
    # 账号不存在与密码错误返回同一错误码，防止攻击者据此枚举有效用户名
    if not operator or not verify_password(payload.password, operator.password_hash):
        _note_failure(key)
        raise AuthError("用户名或密码错误", code="INVALID_CREDENTIALS")
    if not operator.is_active:
        raise AuthError("账号已停用")
    # 登录成功清空失败计数，并刷新最后登录时间
    _failures.pop(key, None)
    operator.last_login_at = datetime.now()
    return _issue(db, operator, response)


@router.post("/refresh")
def refresh(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    """POST /api/auth/refresh —— 用刷新令牌换取新令牌对（刷新令牌从 Cookie 读取）。

    校验链：令牌存在 → 哈希能在库中查到 → 未被吊销 → 未过期 → 账号仍启用。
    通过后先标记旧记录 revoked_at，再签发新令牌，实现「一次性使用 + 轮换」：
    旧令牌即便被窃取，重放时也因已吊销而失败。

    异常：AuthError（缺少令牌 / 令牌失效 / 账号不存在或停用）。
    """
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
    """POST /api/auth/logout —— 登出：服务端吊销刷新令牌 + 客户端清除两个 Cookie。

    访问令牌是无状态 JWT，服务端无法主动失效，只能等它自身短有效期自然过期；
    因此这里的关键是让刷新令牌立刻作废，使整个会话无法再续期。
    返回 {"ok": True}，重复调用同样安全（幂等）。
    """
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
    """GET /api/auth/me —— 当前登录用户信息（需有效访问令牌）。

    前端页面加载时调用它判断登录态；auth_enabled 让前端知道当前是否
    处于「未开启鉴权的演示模式」，从而决定是否显示登录框。
    """
    return {
        "id": operator.id,
        "username": operator.username,
        "display_name": operator.display_name,
        "role": operator.role,
        "auth_enabled": settings.auth_enabled,
    }