import uuid
from datetime import datetime

from sqlalchemy import and_, exists, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Booking, BookingStatus, Seat


async def get_by_id(session: AsyncSession, booking_id: uuid.UUID) -> Booking | None:
    return await session.get(Booking, booking_id)


async def get_for_update(session: AsyncSession, booking_id: uuid.UUID) -> Booking | None:
    return await session.scalar(
        select(Booking)
        .where(Booking.id == booking_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def seat_exists(session: AsyncSession, seat_id: uuid.UUID) -> bool:
    return bool(await session.scalar(select(exists().where(Seat.id == seat_id))))


async def get_by_idempotency_key(session: AsyncSession, key: str) -> Booking | None:
    return await session.scalar(select(Booking).where(Booking.idempotency_key == key))


async def expire_stale_for_seat(session: AsyncSession, seat_id: uuid.UUID, now: datetime) -> None:
    await session.execute(
        update(Booking)
        .where(
            Booking.seat_id == seat_id,
            Booking.status == BookingStatus.PENDING.value,
            Booking.expires_at <= now,
        )
        .values(status=BookingStatus.EXPIRED.value)
        .execution_options(synchronize_session=False)
    )


async def insert_pending(
    session: AsyncSession,
    *,
    seat_id: uuid.UUID,
    user_id: str,
    idempotency_key: str,
    expires_at: datetime,
) -> Booking:
    booking = await session.scalar(
        insert(Booking)
        .values(
            seat_id=seat_id,
            user_id=user_id,
            status=BookingStatus.PENDING.value,
            expires_at=expires_at,
            idempotency_key=idempotency_key,
        )
        .returning(Booking)
    )
    if booking is None:
        raise RuntimeError("INSERT ... RETURNING did not return a row")
    return booking


async def list_seat_availability(
    session: AsyncSession, event_id: uuid.UUID, now: datetime
) -> list[tuple[uuid.UUID, str, bool]]:
    active = or_(
        Booking.status == BookingStatus.CONFIRMED.value,
        and_(Booking.status == BookingStatus.PENDING.value, Booking.expires_at > now),
    )
    stmt = (
        select(Seat.id, Seat.label, Booking.id.is_(None).label("available"))
        .outerjoin(Booking, and_(Booking.seat_id == Seat.id, active))
        .where(Seat.event_id == event_id)
        .order_by(func.length(Seat.label), Seat.label)
    )
    result = await session.execute(stmt)
    return [(row.id, row.label, row.available) for row in result]


async def expire_stale_batch(session: AsyncSession, now: datetime, limit: int) -> int:
    stale_ids = (
        select(Booking.id)
        .where(Booking.status == BookingStatus.PENDING.value, Booking.expires_at <= now)
        .order_by(Booking.expires_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    result = await session.execute(
        update(Booking)
        .where(Booking.id.in_(stale_ids))
        .values(status=BookingStatus.EXPIRED.value)
        .returning(Booking.id)
        .execution_options(synchronize_session=False)
    )
    return len(result.all())