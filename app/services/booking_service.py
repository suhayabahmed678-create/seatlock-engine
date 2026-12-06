import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.models import Booking
from app.repositories import booking_repo

class BookingError(Exception):
    pass

class SeatNotFound(BookingError):
    pass

class SeatUnavailable(BookingError):
    pass

class IdempotencyKeyReused(BookingError):
    """একই Idempotency-Key ভিন্ন seat/user-এর জন্য ব্যবহার করা হয়েছে।"""

@dataclass(frozen=True)
class HoldResult:
    booking:Booking
    created: bool


def _replay(existing: Booking, seat_id: uuid.UUID, user_id: str) -> HoldResult:
    if existing.seat_id != seat_id or existing.user_id != user_id:
        raise IdempotencyKeyReused(existing.idempotency_key)
    return HoldResult(existing , created= False )


async def hold_seat(
    session: AsyncSession,
    *,
    seat_id: uuid.UUID,
    user_id: str,
    idempotency_key: str,
    clock: Clock,
    ttl_seconds: int,
) -> HoldResult:
    now = clock.now()

    async with session.begin():
        existing = await booking_repo.get_by_idempotency_key(session, idempotency_key)
        if existing is not None:
            return _replay(existing, seat_id, user_id)

        if not await booking_repo.seat_exists(session, seat_id):
            raise SeatNotFound(str(seat_id))

        await booking_repo.expire_stale_for_seat(session, seat_id, now)

        try:
            async with session.begin_nested():
                booking = await booking_repo.insert_pending(
                    session,
                    seat_id=seat_id,
                    user_id=user_id,
                    idempotency_key=idempotency_key,
                    expires_at=now + timedelta(seconds=ttl_seconds),
                )
        except IntegrityError:
            existing = await booking_repo.get_by_idempotency_key(session, idempotency_key)
            if existing is not None:
                return _replay(existing, seat_id, user_id)
            raise SeatUnavailable(str(seat_id)) from None

        return HoldResult(booking, created=True)

replay = _replay
