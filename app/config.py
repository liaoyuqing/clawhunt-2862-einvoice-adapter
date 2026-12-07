"""环境变量驱动的配置。

密钥、服务商地址、数据库连接串都只来自环境变量；代码与仓库内不保存任何默认凭据。
缺少必需变量时直接报错，不做静默兜底。
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass


class ConfigError(RuntimeError):
    """缺少必需环境变量或取值非法。"""


def _optional(env: Mapping[str, str], name: str, default: str = "") -> str:
    raw = env.get(name)
    if raw is None:
        return default
    return raw.strip()


def _required(env: Mapping[str, str], name: str) -> str:
    value = _optional(env, name)
    if not value:
        raise ConfigError(f"缺少环境变量 {name}：请按 README「环境变量」一节配置后再启动")
    return value


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = _optional(env, name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"环境变量 {name} 必须是整数，实际为 {raw!r}") from exc


def _float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _optional(env, name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"环境变量 {name} 必须是数字，实际为 {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    """运行期配置快照。"""

    app_key: str
    app_secret: str
    provider_base_url: str
    database_url: str
    internal_service_token: str | None
    callback_skew_seconds: int
    log_retention_days: int
    http_timeout_seconds: float
    nonce_ttl_seconds: int

    @property
    def requires_service_token(self) -> bool:
        return bool(self.internal_service_token)


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    source = os.environ if env is None else env
    token = _optional(source, "INVOICE_INTERNAL_SERVICE_TOKEN")
    return Settings(
        app_key=_required(source, "INVOICE_APP_KEY"),
        app_secret=_required(source, "INVOICE_APP_SECRET"),
        provider_base_url=_required(source, "INVOICE_PROVIDER_BASE_URL").rstrip("/"),
        database_url=_required(source, "INVOICE_DATABASE_URL"),
        internal_service_token=token or None,
        callback_skew_seconds=_int(source, "INVOICE_CALLBACK_SKEW_SECONDS", 300),
        log_retention_days=_int(source, "INVOICE_LOG_RETENTION_DAYS", 180),
        http_timeout_seconds=_float(source, "INVOICE_HTTP_TIMEOUT_SECONDS", 10.0),
        nonce_ttl_seconds=_int(source, "INVOICE_NONCE_TTL_SECONDS", 600),
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    """进程级配置缓存（FastAPI 依赖入口）。"""
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reset_settings_cache() -> None:
    global _settings
    _settings = None
