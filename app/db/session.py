"""Сессии БД и единая точка создания движка."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_engine(dsn: str, *, echo: bool = False, pool_size: int = 5) -> AsyncEngine:
    """Движок с пулом. SQLite в тестах не принимает параметры пула."""
    kwargs: dict[str, object] = {"echo": echo}
    if not dsn.startswith("sqlite"):
        kwargs.update(pool_size=pool_size, pool_pre_ping=True)
    return create_async_engine(dsn, **kwargs)


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session_scope(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Транзакция на вызов: коммит при успехе, откат при исключении.

    Отдельная функция, потому что «открыть сессию и забыть про commit»
    — самый частый источник потерянных записей.
    """
    async with sessionmaker() as session:
        async with session.begin():
            yield session
