"""结构化 JSON 日志：每条日志携带 request_id，敏感字段统一脱敏。

为什么用 JSON 行格式：
- 一条日志一行，便于 grep / jq / 日志采集系统按字段检索，不必写正则；
- request_id 通过 contextvar 透传，异步与线程场景下都能取到同一次请求的标识，
  把「HTTP 请求日志」「业务错误日志」「道闸巡检日志」串成一条链路。

脱敏策略：_SENSITIVE_KEYS 里的键（密码、令牌、签名等）输出时统一替换成 ***，
防止运维排查问题时把凭据抄进日志文件。
"""
from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

# 请求级上下文变量：中间件在入口 set，异常处理器与任意深度的业务日志 get。
# 用 contextvar 而非全局变量，因为每个请求的协程/线程各自持有独立副本，
# 并发请求之间不会串号
request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

# 需要脱敏的字段名（小写比较）；新增敏感字段时在这里补充即可全局生效
_SENSITIVE_KEYS = {"password", "token", "access_token", "refresh_token", "authorization", "secret", "signature", "card_no"}


class JsonFormatter(logging.Formatter):
    """把 LogRecord 渲染成单行 JSON。

    固定字段：ts（UTC 毫秒级 ISO 时间）、level、logger、msg、request_id。
    可选字段：
    - extra_fields：调用方通过 log_event(**fields) 塞进来的结构化数据，
      其中的敏感键会被替换成 ***；
    - exc：存在异常栈时追加格式化后的 traceback。

    时间统一用 UTC 输出，避免多机部署时日志时间错乱，展示层再按本地时区换算。
    """

    def format(self, record: logging.LogRecord) -> str:
        """把一条日志记录转成 JSON 字符串（logging.Formatter 的标准钩子）。

        参数 record：logging 传入的日志记录对象。
        返回：单行 JSON 字符串，ensure_ascii=False 保证中文可读。

        边界：extra_fields 不是 dict 时直接忽略，
        防止第三方库往 LogRecord 上乱塞属性导致格式化崩溃。
        """
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_ctx.get(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update({k: ("***" if k.lower() in _SENSITIVE_KEYS else v) for k, v in extra.items()})
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    """初始化根日志器：输出到 stdout、使用 JSON 格式、按配置设定级别。

    参数 level：日志级别字符串（大小写不敏感），非法值回退到 INFO。

    设计取舍：
    1) 直接替换 root.handlers 而非追加，避免 uvicorn 自带 handler 造成重复输出；
    2) 输出到 stdout 而非文件：容器化部署由平台收集 stdout，
       本地开发也能直接在终端看到；
    3) 主动压低 uvicorn.access / watchfiles / multipart 的级别——
       这些库日志噪音大，且请求日志已由本项目的中间件统一记录。
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    # 降低三方库噪音
    for noisy in ("uvicorn.access", "watchfiles", "multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def log_event(logger: logging.Logger, msg: str, **fields: Any) -> None:
    """带结构化字段记一条 INFO 日志。

    参数：
    - logger：目标日志器；
    - msg：人类可读的消息；
    - **fields：任意键值，会作为 extra_fields 进入 JSON 顶层字段，
      敏感键自动脱敏。

    用法示例：log_event(logger, "business error", code=..., path=...)
    ——比在 msg 里拼字符串更适合后续按字段检索。
    边界：只记 INFO 级别；需要 WARNING/ERROR 时用 logger 的原生方法。
    """
    logger.info(msg, extra={"extra_fields": fields})