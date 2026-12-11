"""Жизненный цикл подписки и ключей.

Правила, которые здесь зафиксированы:

1. **Продление считается от максимума из «сейчас» и «дата окончания».**
   Иначе продление просроченной подписки «съедает» оплаченные дни.
2. **Время берётся из одного источника** (`now()` в репозиториях), чтобы
   операция была воспроизводима в тестах.
3. **Отзыв не удаляет ключ**, а помечает его: на вопрос «почему перестало
   работать» должен быть ответ.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AccessKey,
    KeyStatus,
    Subscription,
    SubscriptionStatus,
)
from app.errors import SubscriptionAlreadyActive, SubscriptionNotFound
from app.repositories import endpoints as endpoints_repo
from app.repositories import subscriptions as subscriptions_repo
from app.services import audit


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def create_subscription(
    session: AsyncSession,
    *,
    user_ref: str,
    plan: str,
    days: int,
    auto_renew: bool = True,
) -> Subscription:
    """Создать подписку.

    Вторая активная подписка у пользователя невозможна: частичный уникальный
    индекс в БД отдаёт `IntegrityError`, который превращается в доменную
    ошибку. Повторная оплата должна продлевать существующую подписку.
    """
    if days <= 0:
        raise ValueError("days must be positive")

    subscription = Subscription(
        user_ref=user_ref,
        plan=plan,
        status=SubscriptionStatus.ACTIVE,
        expires_at=_utcnow() + timedelta(days=days),
        auto_renew=auto_renew,
    )
    try:
        async with session.begin_nested():
            session.add(subscription)
            await session.flush()
    except IntegrityError as exc:
        raise SubscriptionAlreadyActive(
            f"user {user_ref} already has an active subscription"
        ) from exc

    await audit.record(
        session,
        entity="subscription",
        entity_id=str(subscription.id),
        action="created",
        payload={"plan": plan, "days": days, "user_ref": user_ref},
    )
    return subscription


async def renew(
    session: AsyncSession,
    subscription_id: uuid.UUID,
    *,
    days: int,
    now: datetime | None = None,
) -> Subscription:
    """Продлить подписку на `days` дней.

    Точка отсчёта — `max(now, expires_at)`: просроченная подписка начинает
    отсчёт с текущего момента, активная — с даты окончания.
    """
    if days <= 0:
        raise ValueError("days must be positive")

    moment = now or _utcnow()
    subscription = await subscriptions_repo.get(session, subscription_id)
    if subscription is None:
        raise SubscriptionNotFound(f"subscription {subscription_id} not found")

    base = max(moment, subscription.expires_at)
    subscription.expires_at = base + timedelta(days=days)
    subscription.status = SubscriptionStatus.ACTIVE
    await session.flush()

    await audit.record(
        session,
        entity="subscription",
        entity_id=str(subscription.id),
        action="renewed",
        payload={"days": days, "expires_at": subscription.expires_at.isoformat()},
        note="base = max(now, expires_at)",
    )
    return subscription


async def expire_due(
    session: AsyncSession, *, now: datetime | None = None
) -> int:
    """Перевести в `expired` все активные подписки с истёкшей датой.

    Один UPDATE вместо выборки и обхода в Python: подписок могут быть тысячи,
    и держать их в памяти незачем. Возвращает количество затронутых строк.
    """
    moment = now or _utcnow()
    stmt = (
        update(Subscription)
        .where(
            Subscription.status == SubscriptionStatus.ACTIVE,
            Subscription.expires_at <= moment,
        )
        .values(status=SubscriptionStatus.EXPIRED)
        .returning(Subscription.id)
    )
    expired = list(await session.scalars(stmt))
    if expired:
        await audit.record(
            session,
            entity="subscription",
            entity_id="-",
            action="expired_batch",
            payload={"count": len(expired)},
        )
    return len(expired)


async def rotate_key(
    session: AsyncSession,
    subscription_id: uuid.UUID,
    *,
    endpoint_id: uuid.UUID,
    new_value: str,
) -> AccessKey:
    """Заменить ключ на площадке: старый отзывается, новый выдаётся.

    Отзыв и выдача — в одной транзакции. Иначе при падении между шагами
    пользователь останется и без старого, и без нового ключа.
    """
    subscription = await subscriptions_repo.get(session, subscription_id)
    if subscription is None:
        raise SubscriptionNotFound(f"subscription {subscription_id} not found")

    current = await endpoints_repo.get_active(session, subscription_id, endpoint_id)
    if current is not None:
        await endpoints_repo.revoke(session, current)
        await audit.record(
            session,
            entity="access_key",
            entity_id=str(current.id),
            action="revoked",
            payload={"reason": "rotation"},
        )

    key = await endpoints_repo.issue(
        session,
        subscription_id=subscription_id,
        endpoint_id=endpoint_id,
        value=new_value,
    )
    await audit.record(
        session,
        entity="access_key",
        entity_id=str(key.id),
        action="issued",
        payload={"endpoint_id": str(endpoint_id)},
    )
    return key


async def revoke_all(
    session: AsyncSession, subscription_id: uuid.UUID, *, reason: str
) -> int:
    """Отозвать все активные ключи подписки (например, при возврате)."""
    stmt = select(AccessKey).where(
        AccessKey.subscription_id == subscription_id,
        AccessKey.status == KeyStatus.ACTIVE,
    )
    keys = list(await session.scalars(stmt))
    for key in keys:
        await endpoints_repo.revoke(session, key)

    if keys:
        await audit.record(
            session,
            entity="subscription",
            entity_id=str(subscription_id),
            action="keys_revoked",
            payload={"count": len(keys)},
            note=reason,
        )
    return len(keys)
