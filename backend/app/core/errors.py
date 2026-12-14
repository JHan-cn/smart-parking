"""类型化错误体系：业务错误携带稳定的 code 与 HTTP 状态，客户端只看到规范化结构。"""
from __future__ import annotations

from typing import Any, Dict, Optional


class AppError(Exception):
    status_code: int = 400
    code: str = "BAD_REQUEST"
    message: str = "请求无法处理"

    def __init__(
        self,
        message: Optional[str] = None,
        *,
        code: Optional[str] = None,
        status_code: Optional[int] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.message = message or self.message
        self.code = code or self.code
        self.status_code = status_code or self.status_code
        self.details = details or {}
        super().__init__(self.message)

    def to_payload(self, request_id: str) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "error": {
                "code": self.code,
                "message": self.message,
                "request_id": request_id,
            }
        }
        if self.details:
            payload["error"]["details"] = self.details
        return payload


class ValidationError(AppError):
    status_code = 422
    code = "VALIDATION_ERROR"
    message = "参数校验失败"


class AuthError(AppError):
    status_code = 401
    code = "UNAUTHORIZED"
    message = "未认证或登录已过期"


class PermissionError_(AppError):
    status_code = 403
    code = "FORBIDDEN"
    message = "无权访问"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"
    message = "资源不存在"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"
    message = "状态冲突"


class RecognitionError(AppError):
    status_code = 422
    code = "PLATE_NOT_RECOGNIZED"
    message = "未能识别车牌，请调整拍摄角度或手动录入"


class PaymentError(AppError):
    status_code = 402
    code = "PAYMENT_ERROR"
    message = "支付失败"


class RateLimitError(AppError):
    status_code = 429
    code = "TOO_MANY_REQUESTS"
    message = "请求过于频繁"
