import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock, get_clock
from app.core.database import get_session
from app.repositories import booking_repo
from app.schemas.booking import SeatOut


router = APIRouter(prefix="/events", tags=["events"])


@router.get("/{event_id}/seats", response_model=list[SeatOut])
async def list_seats(
        event_id: uuid.UUID,
        session: Annotated[AsyncSession, Depends(get_session)],
        clock: Annotated[Clock, Depends(get_clock)],
) -> list[SeatOut]:
    rows = await booking_repo.list_seat_availability(session,event_id,clock.now())
    if not rows:
        raise HTTPException(status_code=404, detail="Seat not found")
    return [SeatOut(id=i, label=label, available=avail) for i, label, avail in rows]
