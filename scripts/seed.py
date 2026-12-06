import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.database import SessionLocal, engine
from app.models import Event, Seat

EVENT_NAME = "Demo Concert"
SEAT_COUNT = 10

async def main() -> None:
    try:
        async with SessionLocal() as session, session.begin():
            existing = await session.scalar(select(Event).where(Event.name == EVENT_NAME))
            if existing is not None:
                print(f"'{EVENT_NAME}' already here, id={existing.id}")
            else:
                event = Event(name=EVENT_NAME, starts_at=datetime.now(UTC) + timedelta(days=30))
                session.add(event)
                await session.flush()
                session.add_all(
                    Seat(event_id=event.id, label=f"A{i}") for i in range(1, SEAT_COUNT + 1)
                )
            print(f"making: '{EVENT_NAME}', {SEAT_COUNT}seats. id={event.id}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())