"""Фикстуры: SQLite в памяти, схема из моделей, готовые площадки."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models import Endpoint, Subscription, SubscriptionStatus


@pytest_asyncio.fixture
async def sessionmaker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    await engine.dispose()


@pytest_asyncio.fixture
async def session(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with sessionmaker() as session:
        yield session


@pytest_asyncio.fixture
async def endpoint(session: AsyncSession) -> Endpoint:
    endpoint = Endpoint(
        name="eu-1", api_url="https://eu-1.example.com/api", region="eu", capacity=2
    )
    session.add(endpoint)
    await session.flush()
    return endpoint


@pytest_asyncio.fixture
async def subscription(session: AsyncSession) -> Subscription:
    subscription = Subscription(
        user_ref="user-1",
        plan="monthly",
        status=SubscriptionStatus.ACTIVE,
        expires_at=datetime.now(UTC) + timedelta(days=10),
    )
    session.add(subscription)
    await session.flush()
    return subscription
