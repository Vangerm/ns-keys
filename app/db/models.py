"""Модели данных: подписки, ключи доступа, площадки и аудит.

Схема намеренно узкая: только жизненный цикл доступа. Деньги и чеки живут
в платёжном сервисе (`ns-payments`), а не здесь, — иначе слой данных
превращается в «таблицу всего».
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.db.base import Base

# JSONB есть только в PostgreSQL; в тестах на SQLite сериализуем в текст.
JsonType = JSONB().with_variant(JSON(), "sqlite")


class SubscriptionStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class KeyStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class TimestampMixin:
    """Даты создания и обновления ставит БД, а не приложение.

    Так время не зависит от часов процесса, который сделал запись.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=lambda: datetime.now(UTC),
    )


class Subscription(TimestampMixin, Base):
    """Подписка пользователя на доступ.

    Один пользователь может иметь несколько подписок (история, разные тарифы),
    поэтому уникальность — не по `user_ref`, а по активному состоянию.
    """

    __tablename__ = "subscriptions"
    __table_args__ = (
        # Одна активная подписка на пользователя: повторная оплата не должна
        # создавать вторую параллельную подписку — только продлевать текущую.
        Index(
            "uq_subscriptions_active_user",
            "user_ref",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
        Index("ix_subscriptions_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    plan: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SubscriptionStatus.ACTIVE, index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    auto_renew: Mapped[bool] = mapped_column(nullable=False, default=True)

    keys: Mapped[list[AccessKey]] = relationship(
        back_populates="subscription",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class Endpoint(TimestampMixin, Base):
    """Площадка, на которой выдаётся доступ.

    `capacity` — сколько ключей площадка держит по договору/лимиту. Проверка
    лимита живёт в сервисном слое: модель не знает, что такое «переполнение».
    """

    __tablename__ = "endpoints"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    api_url: Mapped[str] = mapped_column(String(255), nullable=False)
    region: Mapped[str] = mapped_column(String(16), nullable=False, default="ru")
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=1000)
    is_active: Mapped[bool] = mapped_column(nullable=False, default=True)


class AccessKey(TimestampMixin, Base):
    """Ключ доступа: то, что реально выдаётся пользователю.

    Ключ никогда не удаляется физически: отзыв — это `status=revoked` и дата,
    иначе нельзя ответить на вопрос «почему у клиента перестало работать».
    """

    __tablename__ = "access_keys"
    __table_args__ = (
        # Активный ключ на пару (подписка, площадка) только один. Частичный
        # индекс, а не проверка в коде: гонку двух параллельных выдач ловит БД.
        Index(
            "uq_access_keys_active",
            "subscription_id",
            "endpoint_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
        Index("ix_access_keys_endpoint_status", "endpoint_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False
    )
    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("endpoints.id", ondelete="RESTRICT"), nullable=False
    )
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=KeyStatus.ACTIVE
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    subscription: Mapped[Subscription] = relationship(back_populates="keys")
    endpoint: Mapped[Endpoint] = relationship(lazy="joined")


class AuditEvent(Base):
    """Журнал изменений доступа: кто, что и когда.

    Пишется в той же транзакции, что и само изменение, — иначе в журнале
    останутся события о том, чего не произошло.
    """

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_entities", "entity", "entity_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JsonType, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
