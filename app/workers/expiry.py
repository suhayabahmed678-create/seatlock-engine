import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock
from app.repositories import booking_repo

logger = logging.getLogger("seatlock.expiry")


async def expire_once(
    session_factory: async_sessionmaker[AsyncSession], clock: Clock, batch_size: int = 500
) -> int:
    total = 0
    while True:
        async with session_factory() as session, session.begin():
            n = await booking_repo.expire_stale_batch(session, clock.now(), batch_size)
        total += n
        if n < batch_size:
            return total


async def run_expiry_loop(
    session_factory: async_sessionmaker[AsyncSession],
    clock: Clock,
    interval_seconds: float,
    batch_size: int = 500,
) -> None:
    while True:
        try:
            expired = await expire_once(session_factory, clock, batch_size)
            if expired:
                logger.info("expired %d stale holds", expired)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("expiry sweep failed; will retry")
        await asyncio.sleep(interval_seconds)