import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock
from app.services.booking_service import SeatUnavailable, hold_seat

REQUESTS = 200


@pytest.mark.parametrize("seats_in_play", [1, 10])
async def test_no_double_booking(
    session_factory: async_sessionmaker[AsyncSession],
    seat_ids: list[uuid.UUID],
    seats_in_play: int,
) -> None:
    clock = Clock()

    async def attempt(i: int) -> str:
        async with session_factory() as session:
            try:
                await hold_seat(
                    session,
                    seat_id=seat_ids[i % seats_in_play],
                    user_id=f"user-{i}",
                    idempotency_key=f"key-{i:06d}",
                    clock=clock,
                    ttl_seconds=600,
                )
            except SeatUnavailable:
                return "taken"
            return "ok"

    results = await asyncio.gather(*(attempt(i) for i in range(REQUESTS)))

    assert results.count("ok") == seats_in_play
    assert results.count("taken") == REQUESTS - seats_in_play

    async with session_factory() as session:
        dupes = (
            await session.execute(
                text(
                    "SELECT seat_id FROM bookings WHERE status IN ('PENDING','CONFIRMED') "
                    "GROUP BY seat_id HAVING count(*) > 1"
                )
            )
        ).all()
        active = await session.scalar(
            text("SELECT count(*) FROM bookings WHERE status IN ('PENDING','CONFIRMED')")
        )
        distinct_seats = await session.scalar(
            text(
                "SELECT count(DISTINCT seat_id) FROM bookings "
                "WHERE status IN ('PENDING','CONFIRMED')"
            )
        )
    assert dupes == []
    assert active == seats_in_play
    assert distinct_seats == seats_in_play