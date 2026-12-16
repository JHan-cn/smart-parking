"""认证依赖：优先读取 httpOnly Cookie，其次 Authorization: Bearer。

对外提供三个依赖函数，被各业务路由以 Depends 方式注入：
- get_current_operator：取当前运营人员，未登录抛 AuthError（401）；
- require_admin：在 get_current_operator 基础上限制 ADMIN 角色（403）；
- get_db（来自 db.session）：为每个请求提供一个 Session，请求结束自动关闭。

令牌来源优先级：Cookie(sp_access) → Authorization 头。
之所以两者都支持，是因为浏览器走 Cookie 更安全（httponly 不可被 JS 读取），
而脚本/移动端更方便用 Bearer 头。
"""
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
    """从请求中提取访问令牌：先 Cookie，后 Authorization: Bearer。

    返回 None 表示未携带令牌（由调用方决定是否视为未登录）。
    注意 Bearer 前缀大小写不敏感，取第 7 位之后并去掉空白。
    """
    token = request.cookies.get(ACCESS_COOKIE)
    if token:
        return token
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


def get_current_operator(request: Request, db: Session = Depends(get_db)) -> Operator:
    """当前登录运营人员（大多数业务接口的鉴权入口）。

    分支逻辑：
    1) settings.auth_enabled=False（演示模式）：不校验令牌，直接取库里第一个
       账号，库为空则返回一个匿名 ADMIN 对象，保证演示不被登录阻断；
    2) 正式模式：取令牌 → 校验签名与过期 → 用 sub 查账号 → 校验启用状态。

    异常：AuthError —— 未携带令牌 / 令牌过期（提示刷新）/ 令牌无效 / 账号停用。
    """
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
    """在登录校验之上再做角色校验，仅 ADMIN 可调用。

    用法：Depends(require_admin) 用于管理类高风险接口（如参数修改、人工开闸）。
    异常：PermissionError_(403) —— 已登录但角色不是 ADMIN。
    """
    if operator.role != "ADMIN":
        raise PermissionError_("需要管理员权限")
    return operator