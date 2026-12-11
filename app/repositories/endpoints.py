"""Запросы по площадкам и ключам доступа."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AccessKey, Endpoint, KeyStatus
from app.errors import (
    EndpointCapacityExceeded,
    EndpointNotFound,
    KeyAlreadyActive,
)


def now() -> datetime:
    return datetime.now(UTC)


async def get_by_name(session: AsyncSession, name: str) -> Endpoint | None:
    return await session.scalar(select(Endpoint).where(Endpoint.name == name))


async def get(session: AsyncSession, endpoint_id: uuid.UUID) -> Endpoint:
    endpoint = await session.get(Endpoint, endpoint_id)
    if endpoint is None:
        raise EndpointNotFound(f"endpoint {endpoint_id} not found")
    return endpoint


async def list_active(session: AsyncSession) -> list[Endpoint]:
    stmt = select(Endpoint).where(Endpoint.is_active.is_(True)).order_by(Endpoint.name)
    return list(await session.scalars(stmt))


async def count_active_keys(session: AsyncSession, endpoint_id: uuid.UUID) -> int:
    stmt = select(func.count()).where(
        AccessKey.endpoint_id == endpoint_id,
        AccessKey.status == KeyStatus.ACTIVE,
    )
    return int(await session.scalar(stmt) or 0)


async def get_active(
    session: AsyncSession, subscription_id: uuid.UUID, endpoint_id: uuid.UUID
) -> AccessKey | None:
    stmt = select(AccessKey).where(
        AccessKey.subscription_id == subscription_id,
        AccessKey.endpoint_id == endpoint_id,
        AccessKey.status == KeyStatus.ACTIVE,
    )
    return await session.scalar(stmt)


async def issue(
    session: AsyncSession,
    *,
    subscription_id: uuid.UUID,
    endpoint_id: uuid.UUID,
    value: str,
) -> AccessKey:
    """Выдать ключ.

    Лимит площадки проверяется здесь, а уникальность активного ключа —
    частичным индексом. Проверка в коде не спасает от гонки, поэтому
    `IntegrityError` превращается в доменную ошибку, а не в 500.
    """
    endpoint = await get(session, endpoint_id)
    used = await count_active_keys(session, endpoint_id)
    if used >= endpoint.capacity:
        raise EndpointCapacityExceeded(
            f"endpoint {endpoint.name}: {used}/{endpoint.capacity} keys"
        )

    key = AccessKey(subscription_id=subscription_id, endpoint_id=endpoint_id, value=value)
    try:
        async with session.begin_nested():
            session.add(key)
            await session.flush()
    except IntegrityError as exc:
        raise KeyAlreadyActive(
            f"subscription {subscription_id} already has an active key "
            f"on endpoint {endpoint.name}"
        ) from exc
    return key


async def revoke(session: AsyncSession, key: AccessKey) -> AccessKey:
    """Отозвать ключ. Повторный отзыв идемпотентен."""
    if key.status == KeyStatus.REVOKED:
        return key
    key.status = KeyStatus.REVOKED
    key.revoked_at = now()
    await session.flush()
    return key
