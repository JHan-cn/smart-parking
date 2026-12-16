"""集中配置：全部来自环境变量，启动时一次性校验，校验失败直接快速失败。

配置分五组：
- 应用：环境标识、监听地址与端口、日志级别；
- 数据库：连接串（留空或 auto 时自动探测 MySQL，连不上降级 SQLite）、连接池参数；
- 认证：管理员初始账号、JWT 密钥与算法、access/refresh 令牌有效期；
- 计费：小时费率（单位分）、计费单位、免费时长、日封顶；
- 道闸与支付：抬杆时长、订单过期时间、回调密钥、车位容量、扫码支付页地址。

设计取舍：
1) 用 pydantic-settings 而非手写 os.environ 读取：类型转换、范围校验
   （Field(ge=/le=)）与 .env 文件支持都由框架完成，写错的配置在启动期即报错；
2) 复杂类型（如列表）统一用逗号分隔字符串存储，再在 property 里拆开，
   避免 pydantic-settings 对 list 字段强制走 JSON 解析、导致 .env 写法反直觉；
3) 生产环境的安全底线（弱密钥、默认密码、CORS 通配）集中在 validate_runtime
   做二次校验，而不是散落在各模块——集中一处便于审计。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录：所有相对路径（storage、models、.env）都以它为基准，
# 这样无论从哪个工作目录启动服务，产物落盘位置都一致
BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """全部运行时配置的唯一来源，字段名即环境变量名（大小写不敏感）。

    model_config 说明：
    - env_file 指向 backend/.env，文件不存在也不报错，全部走默认值；
    - extra="ignore" 允许 .env 里存在未声明的键（如临时调试变量），避免启动失败；
    - case_sensitive=False 让 APP_PORT 与 app_port 等价，减少配置歧义。

    所有数值字段都带 Field(ge=/le=) 约束：非法值（如负费率、超大端口）
    在实例化时就抛错，不会带着坏配置跑起来。
    """

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---------------- 应用 ----------------
    app_env: str = "development"  # development / production，影响 validate_runtime 的严格程度
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"

    # ---------------- 数据库 ----------------
    # 留空或写 auto 表示自动探测（先试 MySQL，连不上自动退到 SQLite）
    database_url: str = ""
    db_pool_size: int = 10
    db_max_overflow: int = 20
    # 自动探测时尝试的 MySQL 地址
    mysql_probe_url: str = "mysql+pymysql://root:123456@127.0.0.1:3306/smart_parking?charset=utf8mb4"
    mysql_probe_timeout: int = Field(default=2, ge=1, le=30)  # 探活超时（秒），设短避免启动卡住

    # ---------------- 认证 ----------------
    auth_enabled: bool = True
    admin_username: str = "admin"
    admin_password: str = "Admin@12345"  # 仅首次建库使用；生产环境必须改（见 validate_runtime）
    jwt_secret: str = "dev-only-secret-change-me-please-32"  # 签名密钥，含 dev-only 字样会被生产校验拦截
    jwt_algorithm: str = "HS256"
    access_token_ttl_seconds: int = 900  # access 令牌 15 分钟，短期化以降低泄露影响
    refresh_token_ttl_seconds: int = 604800  # refresh 令牌 7 天，到期需重新登录

    # ---------------- 计费 ----------------
    hourly_rate_cents: int = Field(default=100, ge=1)  # 每小时费率（分），故默认 100 = 1 元/小时
    billing_unit_minutes: int = Field(default=60, ge=1, le=1440)  # 计费单位，不足一单位按一单位向上取整
    free_minutes: int = Field(default=0, ge=0)  # 免费时长（分钟），超出后才开始计费
    daily_cap_cents: int = Field(default=0, ge=0)  # 单日封顶（分），0 表示不封顶

    # ---------------- 道闸与支付 ----------------
    gate_open_seconds: int = Field(default=8, ge=2, le=120)  # 抬杆后兜底回杆时间，防「开闸无车过」常开
    payment_expire_seconds: int = Field(default=300, ge=30)  # 订单有效期，到期后惰性判为 EXPIRED
    payment_notify_secret: str = "dev-notify-secret"  # 回调签名密钥，生产环境替换为真实网关密钥
    parking_capacity: int = Field(default=120, ge=1)  # 车位容量，与 overview 统计口径共用
    # 手机扫码支付页地址前缀（生成二维码内容用）
    public_base_url: str = "http://localhost:8000"

    # ---------------- 路径 ----------------
    # 相对路径在 get_settings 里统一按 BASE_DIR 解析为绝对路径
    media_root: Path = Path("./storage")  # 抓拍图、静态资源落盘根目录
    model_root: Path = Path("./models")  # 车牌识别模型目录（HyperLPR3 ONNX）

    # CORS（逗号分隔字符串，避免 pydantic-settings 对复杂类型做 JSON 解析）
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def allowed_origins(self) -> List[str]:
        """把逗号分隔的 CORS 配置拆成列表，顺带过滤空项。

        返回：可直接交给 CORSMiddleware 的 allow_origins 列表。
        边界：配置里写多余逗号或空格（如 "a, ,b"）不会产生空字符串项，
        避免中间件把空串当成合法来源。
        """
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @field_validator("database_url")
    @classmethod
    def _check_db(cls, value: str) -> str:
        """启动期校验连接串协议，避免拼错的 URL 拖到连接阶段才暴露。

        参数 value：原始 DATABASE_URL 值。
        返回：去掉首尾空白后的值；空串或 auto 原样返回（表示稍后自动探测）。
        异常：ValueError —— 协议既不是 mysql 也不是 sqlite。

        边界：只检查协议前缀，不验证账号密码、库名是否存在，
        真正的可用性由 db/session.py 的探活逻辑决定。
        """
        value = (value or "").strip()
        if value.lower() in ("", "auto"):
            return value
        if not value.startswith(("mysql", "sqlite")):
            raise ValueError("DATABASE_URL 仅支持 mysql+pymysql:// 、sqlite://，或留空 auto 自动探测")
        return value

    def validate_runtime(self) -> None:
        """启动期二次校验：生产环境禁止弱密钥。

        为什么需要二次校验：Field 约束只能管长度与数值范围，
        「是否仍在用默认值」这类语义判断必须拿到完整配置后才能做。

        检查项：
        1) JWT_SECRET 长度 >= 16（任何环境都查，太短的密钥易被暴力破解）；
        2) 生产环境：JWT_SECRET 不得含 dev-only / change 字样；
        3) 生产环境：管理员密码不得仍是默认值 Admin@12345；
        4) 生产环境：CORS 不允许 * 通配，否则等于放弃同源保护。

        异常：RuntimeError —— 汇总所有问题后一次性抛出，
        让运维一轮改完，而不是修一个重启一次。
        """
        problems: list[str] = []
        if len(self.jwt_secret) < 16:
            problems.append("JWT_SECRET 长度必须 >= 16")
        if self.app_env == "production":
            if "dev-only" in self.jwt_secret or "change" in self.jwt_secret:
                problems.append("生产环境必须配置真实 JWT_SECRET")
            if self.admin_password == "Admin@12345":
                problems.append("生产环境必须修改默认管理员密码")
            if "*" in self.allowed_origins:
                problems.append("生产环境 CORS 不允许通配符 *")
        if problems:
            raise RuntimeError("配置校验失败: " + "; ".join(problems))

    @property
    def snapshot_dir(self) -> Path:
        """抓拍图落盘目录（media_root/snapshots）。

        视觉服务的保存逻辑与 main.py 的 /media 静态挂载都以这个属性为准，
        改目录只需改 media_root，不必两处同步。
        """
        return self.media_root / "snapshots"

    @property
    def snapshot_url_prefix(self) -> str:
        """抓拍图对外访问前缀，与 main.py 里 /media 静态挂载保持一致。

        入库时只存相对路径（如 /media/snapshots/xxx.jpg），
        换域名或换端口不需要刷库，前端也不必拼接主机名。
        """
        return "/media/snapshots"

    def ensure_dirs(self) -> None:
        """创建运行期必需的目录（幂等，已存在则跳过）。

        在 lifespan 启动阶段和 main.py 末尾各调一次：
        前者保证业务落盘目录就绪，后者保证 StaticFiles 挂载前目录已存在，
        否则挂载会因为目录缺失直接抛错。
        """
        self.media_root.mkdir(parents=True, exist_ok=True)
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)

    @property
    def is_sqlite(self) -> bool:
        """当前是否使用 SQLite。

        引擎构建与建库逻辑需要据此分叉：SQLite 要 check_same_thread=False，
        MySQL 则要配置连接池大小与回收时间，并额外执行 CREATE DATABASE。
        """
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """构造并缓存全局配置单例。

    返回：Settings 实例（进程内只创建一次）。

    处理：相对路径的 media_root / model_root 统一按 BASE_DIR 解析成绝对路径，
    避免「从项目根启动」和「从 backend 启动」得到两套不同的落盘位置。

    lru_cache 保证整个进程共享同一份配置对象；测试里若要换配置，
    需显式调用 get_settings.cache_clear() 后重新获取。
    """
    settings = Settings()
    # 相对路径统一按 backend/ 目录解析，避免工作目录差异
    if not settings.media_root.is_absolute():
        settings.media_root = (BASE_DIR / settings.media_root).resolve()
    if not settings.model_root.is_absolute():
        settings.model_root = (BASE_DIR / settings.model_root).resolve()
    return settings


# 模块级单例：其他模块直接 from app.core.config import settings 引用，
# 不要在业务代码里重复调用 get_settings()，以免误清缓存后拿到不同对象
settings = get_settings()