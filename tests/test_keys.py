"""Тесты ключей доступа: уникальность, лимиты, ротация, аудит."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.db.models import AccessKey, AuditEvent, KeyStatus
from app.errors import EndpointCapacityExceeded, KeyAlreadyActive
from app.repositories import endpoints as endpoints_repo
from app.services import lifecycle


async def count(session, model) -> int:
    return await session.scalar(select(func.count()).select_from(model))


async def test_issue_creates_active_key(session, subscription, endpoint):
    key = await endpoints_repo.issue(
        session,
        subscription_id=subscription.id,
        endpoint_id=endpoint.id,
        value="KEY-1",
    )

    assert key.status == KeyStatus.ACTIVE
    assert key.revoked_at is None
    assert await count(session, AccessKey) == 1


async def test_second_active_key_is_rejected_by_database(session, subscription, endpoint):
    """Проверка в коде не спасает от гонки — решает частичный уникальный индекс."""
    await endpoints_repo.issue(
        session,
        subscription_id=subscription.id,
        endpoint_id=endpoint.id,
        value="KEY-1",
    )

    with pytest.raises(KeyAlreadyActive):
        await endpoints_repo.issue(
            session,
            subscription_id=subscription.id,
            endpoint_id=endpoint.id,
            value="KEY-2",
        )


async def test_capacity_is_respected(session, endpoint):
    """Площадка на 2 места: третий ключ не выдаётся, ошибка доменная."""
    for i in range(2):
        sub = await lifecycle.create_subscription(
            session, user_ref=f"user-{i}", plan="monthly", days=30
        )
        await endpoints_repo.issue(
            session,
            subscription_id=sub.id,
            endpoint_id=endpoint.id,
            value=f"KEY-{i}",
        )

    third = await lifecycle.create_subscription(
        session, user_ref="user-3", plan="monthly", days=30
    )

    with pytest.raises(EndpointCapacityExceeded):
        await endpoints_repo.issue(
            session,
            subscription_id=third.id,
            endpoint_id=endpoint.id,
            value="KEY-3",
        )


async def test_rotate_revokes_old_and_issues_new(session, subscription, endpoint):
    old = await endpoints_repo.issue(
        session,
        subscription_id=subscription.id,
        endpoint_id=endpoint.id,
        value="KEY-OLD",
    )

    new = await lifecycle.rotate_key(
        session,
        subscription.id,
        endpoint_id=endpoint.id,
        new_value="KEY-NEW",
    )

    assert new.id != old.id
    assert new.status == KeyStatus.ACTIVE
    assert old.status == KeyStatus.REVOKED
    assert old.revoked_at is not None
    assert await endpoints_repo.get_active(session, subscription.id, endpoint.id) == new


async def test_rotation_is_audited(session, subscription, endpoint):
    await lifecycle.rotate_key(
        session, subscription.id, endpoint_id=endpoint.id, new_value="KEY-1"
    )

    actions = list(
        await session.scalars(select(AuditEvent.action).order_by(AuditEvent.id))
    )
    assert actions == ["issued"]


async def test_revoke_all_returns_count(session, subscription, endpoint):
    other = await endpoints_repo.get_by_name(session, endpoint.name)
    assert other is not None

    await endpoints_repo.issue(
        session,
        subscription_id=subscription.id,
        endpoint_id=endpoint.id,
        value="KEY-1",
    )

    revoked = await lifecycle.revoke_all(
        session, subscription.id, reason="refund"
    )

    assert revoked == 1
    assert (
        await session.scalar(
            select(func.count())
            .select_from(AccessKey)
            .where(AccessKey.status == KeyStatus.ACTIVE)
        )
        == 0
    )


async def test_revoke_is_idempotent(session, subscription, endpoint):
    key = await endpoints_repo.issue(
        session,
        subscription_id=subscription.id,
        endpoint_id=endpoint.id,
        value="KEY-1",
    )

    await endpoints_repo.revoke(session, key)
    first_revoked_at = key.revoked_at
    await endpoints_repo.revoke(session, key)

    assert key.revoked_at == first_revoked_at
