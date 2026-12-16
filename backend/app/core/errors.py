"""类型化错误体系：业务错误携带稳定的 code 与 HTTP 状态，客户端只看到规范化结构。

为什么需要这一层：
- 业务代码只需 raise ConflictError("车位已满", code="PARKING_FULL")，
  不必关心 HTTP 状态码、JSON 结构、日志级别怎么处理；
- 统一的 to_payload 保证所有错误响应都是
  {"error": {code, message, request_id, details?}}，前端只解析一种结构；
- code 是机器可读标识（PARKING_FULL / PLATE_NOT_RECOGNIZED ...），
  message 是给人看的中文，二者分离，避免前端靠中文字符串匹配做分支。

子类关系：全部继承 AppError，仅覆盖 status_code / code / message 三个类属性，
实例化时还能再临时覆盖（如给 ConflictError 指定更细的 code）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional


class AppError(Exception):
    """所有业务异常的基类：类属性给默认值，实例化时可逐个覆盖。

    类属性（均可被实例覆盖）：
    - status_code：HTTP 状态码，默认 400；
    - code：机器可读错误标识，默认 BAD_REQUEST；
    - message：中文默认提示，默认「请求无法处理」。

    details 专门用于携带结构化上下文（如冲突时的原会话信息、
    校验失败时的字段列表），不进 message，避免文案拼接。
    """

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
        """构造异常实例。

        参数：
        - message：覆盖类默认提示，为空则沿用子类的 message；
        - code：覆盖错误标识，用于同一异常类型下的细分场景
          （如 ConflictError 传 PARKING_FULL 让前端弹专用提示）；
        - status_code：覆盖 HTTP 状态码，一般不需要传；
        - details：结构化附加信息，仅在需要时出现在响应体里。

        三个可选参数都在 * 之后，强制关键字传递，避免位置参数顺序错乱；
        最后把 message 交给 Exception，让 traceback 里也能看到可读文案。
        """
        self.message = message or self.message
        self.code = code or self.code
        self.status_code = status_code or self.status_code
        self.details = details or {}
        super().__init__(self.message)

    def to_payload(self, request_id: str) -> Dict[str, Any]:
        """把异常转成统一响应体 {"error": {code, message, request_id[, details]}}。

        参数 request_id：当前请求的追踪 ID，由中间件写入 contextvar 后
        由异常处理器传入——不在本方法里现生成，
        保证日志和响应里是同一个 ID，便于按 ID 检索。

        返回：可直接 JSON 序列化的字典。
        边界：details 为空时不输出该键，保持简单场景的响应体最小。
        """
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
    """422：请求体/参数不符合 schema（与 FastAPI 的 RequestValidationError 语义对齐）。"""

    status_code = 422
    code = "VALIDATION_ERROR"
    message = "参数校验失败"


class AuthError(AppError):
    """401：未带令牌、令牌过期或签名无效，前端据此触发重新登录。"""

    status_code = 401
    code = "UNAUTHORIZED"
    message = "未认证或登录已过期"


class PermissionError_(AppError):
    """403：身份已确认但权限不足（名字带下划线以避开内置 PermissionError）。"""

    status_code = 403
    code = "FORBIDDEN"
    message = "无权访问"


class NotFoundError(AppError):
    """404：按 ID/编码查不到资源（会话、订单、闸机等）。"""

    status_code = 404
    code = "NOT_FOUND"
    message = "资源不存在"


class ConflictError(AppError):
    """409：当前资源状态不允许该操作（已在场、车位满、闸机故障等）。

    默认 code 是 CONFLICT，具体场景应传更细的 code（如 PARKING_FULL），
    让前端能做精确分支而不是匹配中文文案。
    """

    status_code = 409
    code = "CONFLICT"
    message = "状态冲突"


class RecognitionError(AppError):
    """422：图片无法解码或未识别到车牌，提示重拍或改走人工录入。"""

    status_code = 422
    code = "PLATE_NOT_RECOGNIZED"
    message = "未能识别车牌，请调整拍摄角度或手动录入"


class PaymentError(AppError):
    """402：支付相关失败（金额不符、订单已关闭、验签不通过等）。

    用 402 Payment Required 而非 400，是为了让前端与网关日志能一眼区分
    「参数错」和「钱的事」。
    """

    status_code = 402
    code = "PAYMENT_ERROR"
    message = "支付失败"


class RateLimitError(AppError):
    """429：请求过于频繁，预留给后续限流中间件使用。"""

    status_code = 429
    code = "TOO_MANY_REQUESTS"
    message = "请求过于频繁"