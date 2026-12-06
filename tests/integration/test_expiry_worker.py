import asyncio
import uuid
from contextlib import suppress

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import FakeClock
from app.models import Booking
from app.services.booking_service import hold_seat
from app.workers.expiry import expire_once, run_expiry_loop

Factory = async_sessionmaker[AsyncSession]


async def hold(factory: Factory, seat_id: uuid.UUID, key: str, clock: FakeClock) -> uuid.UUID:
    async with factory() as session:
        result = await hold_seat(
            session,
            seat_id=seat_id,
            user_id="u",
            idempotency_key=key,
            clock=clock,
            ttl_seconds=600,
        )
    return result.booking.id


async def statuses(factory: Factory) -> dict[uuid.UUID, str]:
    async with factory() as session:
        rows = await session.execute(select(Booking.id, Booking.status))
        return {r.id: r.status for r in rows}


async def test_expires_only_stale_pending(
    session_factory: Factory, seat_ids: list[uuid.UUID]
) -> None:
    clock = FakeClock()
    old = await hold(session_factory, seat_ids[0], "key-00000001", clock)
    confirmed = await hold(session_factory, seat_ids[1], "key-00000002", clock)
    async with session_factory() as session, session.begin():
        await session.execute(
            update(Booking).where(Booking.id == confirmed).values(status="CONFIRMED")
        )

    clock.advance(601)
    fresh = await hold(session_factory, seat_ids[2], "key-00000003", clock)

    assert await expire_once(session_factory, clock) == 1
    result = await statuses(session_factory)
    assert result[old] == "EXPIRED"
    assert result[confirmed] == "CONFIRMED"
    assert result[fresh] == "PENDING"


async def test_boundary_matches_hold_seat(
    session_factory: Factory, seat_ids: list[uuid.UUID]
) -> None:
    clock = FakeClock()
    await hold(session_factory, seat_ids[0], "key-00000001", clock)

    clock.advance(599)
    assert await expire_once(session_factory, clock) == 0
    clock.advance(1)
    assert await expire_once(session_factory, clock) == 1


async def test_batches_cover_all_rows(
    session_factory: Factory, seat_ids: list[uuid.UUID]
) -> None:
    clock = FakeClock()
    ids = [await hold(session_factory, seat_ids[i], f"key-{i:08d}", clock) for i in range(5)]
    clock.advance(601)

    assert await expire_once(session_factory, clock, batch_size=2) == 5
    result = await statuses(session_factory)
    assert all(result[i] == "EXPIRED" for i in ids)


async def test_two_workers_never_double_process(session_factory: Factory) -> None:
    clock = FakeClock()
    async with session_factory() as session, session.begin():
        from app.models import Event, Seat

        event = Event(name="Big", starts_at=clock.now())
        session.add(event)
        await session.flush()
        seats = [Seat(event_id=event.id, label=f"S{i}") for i in range(50)]
        session.add_all(seats)
        await session.flush()
        seat_ids = [s.id for s in seats]

    for i, seat_id in enumerate(seat_ids):
        await hold(session_factory, seat_id, f"key-{i:08d}", clock)
    clock.advance(601)

    a, b = await asyncio.gather(
        expire_once(session_factory, clock, batch_size=10),
        expire_once(session_factory, clock, batch_size=10),
    )

    assert a + b == 50
    assert set((await statuses(session_factory)).values()) == {"EXPIRED"}


async def test_loop_sweeps_and_stops_on_cancel(
    session_factory: Factory, seat_ids: list[uuid.UUID]
) -> None:
    clock = FakeClock()
    booking_id = await hold(session_factory, seat_ids[0], "key-00000001", clock)
    clock.advance(601)

    task = asyncio.create_task(run_expiry_loop(session_factory, clock, interval_seconds=0.05))
    try:
        for _ in range(100):
            if (await statuses(session_factory))[booking_id] == "EXPIRED":
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("worker did not expire the booking in time")
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task