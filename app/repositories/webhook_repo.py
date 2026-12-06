import uuid
from typing import Any

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import WebhookEvent


async def insert_if_new(
    session: AsyncSession, *, event_id: str, event_type: str, payload: dict[str, Any]
) -> uuid.UUID | None:
    stmt = (
        pg_insert(WebhookEvent)
        .values(event_id=event_id, event_type=event_type, payload=payload)
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(WebhookEvent.id)
    )
    return await session.scalar(stmt)


async def set_outcome(session: AsyncSession, row_id: uuid.UUID, outcome: str) -> None:
    await session.execute(
        update(WebhookEvent)
        .where(WebhookEvent.id == row_id)
        .values(outcome=outcome)
    )