"""Настройки приложения: только то, что действительно меняется в окружении."""

from __future__ import annotations

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Конфигурация из переменных окружения (или `.env`)."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    database_url: SecretStr = Field(
        default=SecretStr("postgresql+asyncpg://keys:keys@localhost/keys"),
        description="DSN PostgreSQL для asyncpg; в тестах подменяется на SQLite",
    )
    pool_size: int = Field(default=5, ge=1, le=50)
    echo_sql: bool = False
    # Сколько дней по умолчанию добавляет продление.
    default_renew_days: int = Field(default=30, ge=1, le=365)
