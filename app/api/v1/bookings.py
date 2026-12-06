import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock, get_clock
from app.core.config import Settings, get_settings
from app.core.database import get_session
from app.repositories import booking_repo
from app.schemas.booking import BookingOut, HoldRequest
from app.services import booking_service
from app.services.booking_service import IdempotencyKeyReused, SeatNotFound, SeatUnavailable

router = APIRouter(prefix="/bookings", tags=["bookings"])


@router.post("", response_model=BookingOut, status_code=201)
async def create_booking(
    body: HoldRequest,
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128)],
    session: Annotated[AsyncSession, Depends(get_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> object:
    try:
        result = await booking_service.hold_seat(
            session,
            seat_id=body.seat_id,
            user_id=body.user_id,
            idempotency_key=idempotency_key,
            clock=clock,
            ttl_seconds=settings.hold_ttl_seconds,
        )
    except SeatNotFound:
        raise HTTPException(status_code=404, detail="seat not found") from None
    except SeatUnavailable:
        raise HTTPException(status_code=409, detail="seat is not available") from None
    except IdempotencyKeyReused:
        raise HTTPException(status_code=422, detail="Idempotency-Key reused for a different request") from None

    if not result.created:
        response.status_code = 200
    return result.booking


@router.get("/{booking_id}", response_model=BookingOut)
async def get_booking(
    booking_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> object:
    booking = await booking_repo.get_by_id(session, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail="booking not found")
    return booking