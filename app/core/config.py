"""集中配置：全部来自环境变量，启动时一次性校验，校验失败直接快速失败。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # 应用
    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"

    # 数据库：留空或写 auto 表示自动探测（先试 MySQL，连不上自动退到 SQLite）
    database_url: str = ""
    db_pool_size: int = 10
    db_max_overflow: int = 20
    # 自动探测时尝试的 MySQL 地址
    mysql_probe_url: str = "mysql+pymysql://root:123456@127.0.0.1:3306/smart_parking?charset=utf8mb4"
    mysql_probe_timeout: int = Field(default=2, ge=1, le=30)

    # 认证
    auth_enabled: bool = True
    admin_username: str = "admin"
    admin_password: str = "Admin@12345"
    jwt_secret: str = "dev-only-secret-change-me-please-32"
    jwt_algorithm: str = "HS256"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 604800

    # 计费
    hourly_rate_cents: int = Field(default=100, ge=1)
    billing_unit_minutes: int = Field(default=60, ge=1, le=1440)
    free_minutes: int = Field(default=0, ge=0)
    daily_cap_cents: int = Field(default=0, ge=0)

    # 道闸与支付
    gate_open_seconds: int = Field(default=8, ge=2, le=120)
    payment_expire_seconds: int = Field(default=300, ge=30)
    payment_notify_secret: str = "dev-notify-secret"
    parking_capacity: int = Field(default=120, ge=1)
    # 手机扫码支付页地址前缀（生成二维码内容用）
    public_base_url: str = "http://localhost:8000"

    # 路径
    media_root: Path = Path("./storage")
    model_root: Path = Path("./models")

    # CORS（逗号分隔字符串，避免 pydantic-settings 对复杂类型做 JSON 解析）
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def allowed_origins(self) -> List[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @field_validator("database_url")
    @classmethod
    def _check_db(cls, value: str) -> str:
        value = (value or "").strip()
        if value.lower() in ("", "auto"):
            return value
        if not value.startswith(("mysql", "sqlite")):
            raise ValueError("DATABASE_URL 仅支持 mysql+pymysql:// 、sqlite://，或留空 auto 自动探测")
        return value

    def validate_runtime(self) -> None:
        """启动期二次校验：生产环境禁止弱密钥。"""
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
        return self.media_root / "snapshots"

    @property
    def snapshot_url_prefix(self) -> str:
        return "/media/snapshots"

    def ensure_dirs(self) -> None:
        self.media_root.mkdir(parents=True, exist_ok=True)
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    # 相对路径统一按 backend/ 目录解析，避免工作目录差异
    if not settings.media_root.is_absolute():
        settings.media_root = (BASE_DIR / settings.media_root).resolve()
    if not settings.model_root.is_absolute():
        settings.model_root = (BASE_DIR / settings.model_root).resolve()
    return settings


settings = get_settings()
