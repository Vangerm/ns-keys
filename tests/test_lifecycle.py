"""Тесты жизненного цикла подписки: продление, истечение, границы."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import SubscriptionStatus
from app.errors import SubscriptionAlreadyActive, SubscriptionNotFound
from app.services import lifecycle


async def test_create_subscription_starts_active(session):
    sub = await lifecycle.create_subscription(
        session, user_ref="user-42", plan="monthly", days=30
    )

    assert sub.status == SubscriptionStatus.ACTIVE
    assert sub.expires_at > datetime.now(UTC)
    assert (sub.expires_at - datetime.now(UTC)).days == 29


async def test_second_active_subscription_is_rejected(session):
    await lifecycle.create_subscription(
        session, user_ref="user-42", plan="monthly", days=30
    )

    with pytest.raises(SubscriptionAlreadyActive):
        await lifecycle.create_subscription(
            session, user_ref="user-42", plan="monthly", days=30
        )


async def test_renew_extends_from_expiry(session, subscription):
    """Активная подписка продлевается от даты окончания, а не от «сейчас»."""
    before = subscription.expires_at

    renewed = await lifecycle.renew(session, subscription.id, days=30)

    assert renewed.expires_at == before + timedelta(days=30)


async def test_renew_expired_starts_from_now(session, subscription):
    """Просроченная подписка не «съедает» дни: отсчёт с текущего момента."""
    now = datetime.now(UTC)
    subscription.expires_at = now - timedelta(days=5)
    subscription.status = SubscriptionStatus.EXPIRED
    await session.flush()

    renewed = await lifecycle.renew(session, subscription.id, days=10, now=now)

    assert renewed.expires_at == now + timedelta(days=10)
    assert renewed.status == SubscriptionStatus.ACTIVE


async def test_renew_unknown_subscription(session):
    import uuid

    with pytest.raises(SubscriptionNotFound):
        await lifecycle.renew(session, uuid.uuid4(), days=30)


async def test_renew_rejects_non_positive_days(session, subscription):
    with pytest.raises(ValueError):
        await lifecycle.renew(session, subscription.id, days=0)


async def test_expire_due_touches_only_expired(session):
    """Истечение — один UPDATE по нужным строкам, свежие подписки не трогаем."""
    now = datetime.now(UTC)
    expired = await lifecycle.create_subscription(
        session, user_ref="u-expired", plan="monthly", days=1
    )
    expired.expires_at = now - timedelta(minutes=1)
    fresh = await lifecycle.create_subscription(
        session, user_ref="u-fresh", plan="monthly", days=30
    )
    await session.flush()

    affected = await lifecycle.expire_due(session, now=now)

    assert affected == 1
    assert expired.status == SubscriptionStatus.EXPIRED
    assert fresh.status == SubscriptionStatus.ACTIVE


async def test_expire_due_is_idempotent(session):
    now = datetime.now(UTC)
    sub = await lifecycle.create_subscription(
        session, user_ref="u-1", plan="monthly", days=30
    )
    sub.expires_at = now - timedelta(minutes=1)
    await session.flush()

    assert await lifecycle.expire_due(session, now=now) == 1
    assert await lifecycle.expire_due(session, now=now) == 0
