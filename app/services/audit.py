"""Журнал изменений доступа.

Аудит пишется в той же транзакции, что и изменение: отдельная запись
«постфактум» рано или поздно разойдётся с реальностью.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditEvent


async def record(
    session: AsyncSession,
    *,
    entity: str,
    entity_id: str,
    action: str,
    payload: dict[str, Any] | None = None,
    note: str | None = None,
) -> AuditEvent:
    event = AuditEvent(
        entity=entity,
        entity_id=entity_id,
        action=action,
        payload=payload or {},
        note=note,
    )
    session.add(event)
    await session.flush()
    return event
