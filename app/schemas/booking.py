import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class HoldRequest(BaseModel):
    seat_id: uuid.UUID
    user_id: str = Field(min_length=1, max_length=64)


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    seat_id: uuid.UUID
    user_id: str
    status: str
    expires_at: datetime
    created_at: datetime
    payment_ref: str | None
    confirmed_at: datetime | None
    needs_review: bool


class SeatOut(BaseModel):
    id: uuid.UUID
    label: str
    available: bool