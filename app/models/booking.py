import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, String,
    UniqueConstraint, false, func, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class BookingStatus(StrEnum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','CONFIRMED','EXPIRED','CANCELLED')",
            name="ck_bookings_status",
        ),
        UniqueConstraint("idempotency_key", name="uq_bookings_idempotency_key"),
        UniqueConstraint("payment_ref", name="uq_bookings_payment_ref"),
        Index(
            "uq_bookings_active_seat",
            "seat_id",
            unique=True,
            postgresql_where=text("status IN ('PENDING','CONFIRMED')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    seat_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("seats.id"))
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), server_default=BookingStatus.PENDING.value
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    payment_ref: Mapped[str | None] = mapped_column(String(128))
    needs_review: Mapped[bool] = mapped_column(Boolean, server_default=false())
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )