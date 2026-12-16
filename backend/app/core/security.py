"""口令散列、JWT 签发与刷新令牌辅助函数。

三块能力：
1) 口令散列：PBKDF2-HMAC-SHA256 + 随机盐，只用标准库，不引入 bcrypt/passlib 依赖；
2) JWT：access token 自包含 sub/role/type/iat/exp；refresh token 不进 JWT，
   而是随机串 + 库里只存 SHA-256 摘要，便于服务端吊销；
3) 支付回调签名：HMAC-SHA256，供模拟网关验签。

设计取舍：
- 所有校验一律用 hmac.compare_digest 做常量时间比较，防时序侧信道攻击；
- refresh token 只存摘要不存明文，即使数据库泄露也无法直接冒用；
- 签名与验签共用 sign_notify_payload，保证算法参数只有一处定义。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import jwt

from app.core.config import settings

# PBKDF2 迭代次数：21 万是 OWASP 对 PBKDF2-SHA256 的建议量级。
# 调高更安全但登录更慢；由于迭代数已写入散列字符串，改这个值不会让旧哈希失效
_PBKDF2_ITERATIONS = 210_000


# ---------------- 口令散列（标准库实现，避免额外依赖） ----------------
def hash_password(password: str) -> str:
    """把明文口令散列成可入库的字符串。

    参数 password：明文口令。
    返回：pbkdf2_sha256$迭代数$盐(base64)$摘要(base64)。

    设计：盐每次随机生成并随结果一起存储，因此同一口令两次散列结果不同，
    无法通过比对哈希值判断两个账号是否同密码；
    格式里带上算法名与迭代数，是为了将来升级参数时能平滑兼容旧数据。
    """
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(
        _PBKDF2_ITERATIONS,
        base64.b64encode(salt).decode(),
        base64.b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    """校验明文口令是否匹配已存储的散列。

    参数：
    - password：用户本次输入的明文；
    - stored：hash_password 产出的字符串。
    返回：匹配 True，否则 False。

    边界处理：任何异常（格式不符、base64 损坏、算法名不认识）都返回 False
    而不是抛出——登录路径上「验证失败」与「数据脏了」对调用方是同一结果，
    不该让一条脏数据把登录接口打成 500。
    比较用 hmac.compare_digest，避免按字节提前返回造成时序差异。
    """
    try:
        algo, iterations, salt_b64, digest_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), base64.b64decode(salt_b64), int(iterations)
        )
        return hmac.compare_digest(digest, base64.b64decode(digest_b64))
    except Exception:
        return False


# ---------------- JWT ----------------
def create_access_token(subject: str, role: str, extra: Optional[Dict[str, Any]] = None) -> str:
    """签发 access token。

    参数：
    - subject：令牌主体，这里放运营账号 ID；
    - role：角色，鉴权时据此判断权限；
    - extra：额外声明，合并进 payload（如 display_name，省一次查库）。
    返回：JWT 字符串。

    type 固定为 "access"，decode_token 会据此拒绝把 refresh 当 access 使用；
    exp 由 access_token_ttl_seconds 决定（默认 15 分钟），
    短期令牌配合 refresh 续期，是泄露后影响面最小的折中。
    """
    now = datetime.now(timezone.utc)
    payload: Dict[str, Any] = {
        "sub": subject,
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=settings.access_token_ttl_seconds)).timestamp()),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str, expected_type: str = "access") -> Dict[str, Any]:
    """校验并解析 JWT。

    参数：
    - token：待解析的 JWT 字符串；
    - expected_type：期望的令牌类型，默认 access。
    返回：payload 字典。

    异常：jwt.InvalidTokenError 系列（过期、签名错误、类型不匹配），
    由调用方（鉴权依赖）统一转成 AuthError 401。
    显式校验 type，是为了防止有人拿有效期更长的 refresh token 冒充 access。
    """
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    if payload.get("type") != expected_type:
        raise jwt.InvalidTokenError("token 类型不匹配")
    return payload


# ---------------- 刷新令牌 ----------------
def new_refresh_token() -> str:
    """生成一个新的 refresh token 明文。

    返回：48 字节熵的 URL 安全随机串。
    用 secrets 而非 random：后者是可预测的伪随机，不能用于凭据。
    明文只返回给客户端一次，库里存的是 hash_refresh_token 的结果。
    """
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    """计算 refresh token 的入库摘要。

    参数 token：明文 refresh token。
    返回：SHA-256 十六进制摘要。

    这里用普通 SHA-256 而非 PBKDF2：令牌本身就是高熵随机串，
    不存在字典攻击风险，用慢哈希只会拖慢每次刷新鉴权。
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def sign_notify_payload(body: str) -> str:
    """模拟第三方支付回调签名（HMAC-SHA256），回调必须验签。

    参数 body：回调请求的原始报文——必须用原文而非反序列化后重新序列化，
    否则键顺序/空格差异会导致签名不一致。
    返回：十六进制签名串。

    密钥取自 settings.payment_notify_secret，
    生产环境应替换为真实网关下发的密钥。
    """
    return hmac.new(settings.payment_notify_secret.encode(), body.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_notify_signature(body: str, signature: str) -> bool:
    """校验回调签名是否匹配。

    参数：
    - body：原始报文；
    - signature：回调头里带的签名。
    返回：匹配 True，否则 False。

    用 hmac.compare_digest 做常量时间比较，
    防止攻击者通过响应时间逐位试探出正确签名。
    """
    return hmac.compare_digest(sign_notify_payload(body), signature)