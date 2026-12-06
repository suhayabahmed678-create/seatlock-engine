import uuid

from pydantic import BaseModel, Field


class PaymentEvent(BaseModel):
    event_id: str = Field(min_length=1, max_length=128)
    type: str = Field(min_length=1, max_length=64)
    booking_id: uuid.UUID
    payment_ref: str = Field(min_length=1, max_length=128)