import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock, FakeClock
from app.services.booking_service import (
    HoldResult,
    IdempotencyKeyReused,
    SeatNotFound,
    SeatUnavailable,
    hold_seat,
)

Factory = async_sessionmaker[AsyncSession]


async def hold(
    factory: Factory, seat_id: uuid.UUID, user: str, key: str, clock: Clock
) -> HoldResult:
    async with factory() as session:
        return await hold_seat(
            session,
            seat_id=seat_id,
            user_id=user,
            idempotency_key=key,
            clock=clock,
            ttl_seconds=600,
        )


async def test_hold_creates_pending_booking(session_factory: Factory, seat_ids: list[uuid.UUID]) -> None:
    result = await hold(session_factory, seat_ids[0], "u1", "key-00000001", Clock())
    assert result.created is True
    assert result.booking.status == "PENDING"


async def test_held_seat_is_unavailable_to_others(session_factory: Factory, seat_ids: list[uuid.UUID]) -> None:
    await hold(session_factory, seat_ids[0], "u1", "key-00000001", Clock())
    with pytest.raises(SeatUnavailable):
        await hold(session_factory, seat_ids[0], "u2", "key-00000002", Clock())


async def test_expired_hold_can_be_taken(session_factory: Factory, seat_ids: list[uuid.UUID]) -> None:
    clock = FakeClock()
    await hold(session_factory, seat_ids[0], "u1", "key-00000001", clock)

    clock.advance(599)
    with pytest.raises(SeatUnavailable):
        await hold(session_factory, seat_ids[0], "u2", "key-00000002", clock)

    clock.advance(2)
    result = await hold(session_factory, seat_ids[0], "u2", "key-00000002", clock)
    assert result.created is True

    async with session_factory() as session:
        old = await session.scalar(
            text("SELECT status FROM bookings WHERE idempotency_key = 'key-00000001'")
        )
    assert old == "EXPIRED"


async def test_same_key_replays_same_booking(session_factory: Factory, seat_ids: list[uuid.UUID]) -> None:
    first = await hold(session_factory, seat_ids[0], "u1", "key-00000001", Clock())
    again = await hold(session_factory, seat_ids[0], "u1", "key-00000001", Clock())
    assert again.created is False
    assert again.booking.id == first.booking.id


async def test_same_key_different_seat_is_rejected(session_factory: Factory, seat_ids: list[uuid.UUID]) -> None:
    await hold(session_factory, seat_ids[0], "u1", "key-00000001", Clock())
    with pytest.raises(IdempotencyKeyReused):
        await hold(session_factory, seat_ids[1], "u1", "key-00000001", Clock())


async def test_unknown_seat(session_factory: Factory) -> None:
    with pytest.raises(SeatNotFound):
        await hold(session_factory, uuid.uuid4(), "u1", "key-00000001", Clock())


async def test_concurrent_retries_with_same_key_create_one_booking(
    session_factory: Factory, seat_ids: list[uuid.UUID]
) -> None:
    results = await asyncio.gather(
        *(hold(session_factory, seat_ids[0], "u1", "key-00000001", Clock()) for _ in range(50))
    )
    assert sum(r.created for r in results) == 1
    assert len({r.booking.id for r in results}) == 1