"""Запросы по подпискам.

Репозиторий возвращает модели, но не коммитит: транзакцией управляет
вызывающий сервис. Так одна бизнес-операция может затронуть несколько
репозиториев и остаться атомарной.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Subscription, SubscriptionStatus


def now() -> datetime:
    """Время с таймзоной: наивные datetime — источник ошибок при сравнении."""
    return datetime.now(UTC)


async def get(session: AsyncSession, subscription_id: uuid.UUID) -> Subscription | None:
    return await session.get(Subscription, subscription_id)


async def get_active_by_user(
    session: AsyncSession, user_ref: str
) -> Subscription | None:
    """Активная подписка пользователя. Их не может быть больше одной."""
    stmt = select(Subscription).where(
        Subscription.user_ref == user_ref,
        Subscription.status == SubscriptionStatus.ACTIVE,
    )
    return await session.scalar(stmt)


async def list_expiring(
    session: AsyncSession, before: datetime, limit: int = 100
) -> list[Subscription]:
    """Активные подписки, истекающие раньше `before` — для напоминаний."""
    stmt = (
        select(Subscription)
        .where(
            Subscription.status == SubscriptionStatus.ACTIVE,
            Subscription.expires_at <= before,
        )
        .order_by(Subscription.expires_at)
        .limit(limit)
    )
    return list(await session.scalars(stmt))


async def count_by_status(session: AsyncSession) -> dict[str, int]:
    """Сводка для отчёта: сколько подписок в каждом состоянии."""
    stmt = select(Subscription.status, func.count()).group_by(Subscription.status)
    rows = await session.execute(stmt)
    return {status: count for status, count in rows}
