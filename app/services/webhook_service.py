import json
import logging
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.security import verify_webhook
from app.models import Booking, BookingStatus
from app.repositories import booking_repo, webhook_repo
from app.schemas.webhook import PaymentEvent

logger = logging.getLogger("seatlock.webhooks")

SUCCEEDED = "payment.succeeded"
FAILED = "payment.failed"


class InvalidPayload(Exception):
    """Raised when the payload is invalid"""


class Outcome(StrEnum):
    PROCESSED = "PROCESSED"
    DUPLICATE = "DUPLICATE"
    ALREADY_CONFIRMED = "ALREADY_CONFIRMED"
    DUPLICATE_PAYMENT = "DUPLICATE_PAYMENT"
    LATE_PAYMENT = "LATE_PAYMENT"
    PAYMENT_FAILED_RECORDED = "PAYMENT_FAILED_RECORDED"
    IGNORED_STALE_FAILURE = "IGNORED_STALE_FAILURE"
    IGNORED_UNKNOWN_BOOKING = "IGNORED_UNKNOWN_BOOKING"
    IGNORED_UNKNOWN_TYPE = "IGNORED_UNKNOWN_TYPE"



@dataclass(frozen=True)
class WebhookResult:
    outcome: str
    duplicate: bool

def _on_succeeded(booking: Booking, event: PaymentEvent, now: datetime) -> Outcome:
    if booking.status == BookingStatus.CONFIRMED.value:
        if booking.payment_ref != event.payment_ref:
            booking.needs_review = True
            return Outcome.DUPLICATE_PAYMENT
        return Outcome.ALREADY_CONFIRMED

    if booking.status == BookingStatus.PENDING.value and booking.expires_at > now:
        booking.status = BookingStatus.CONFIRMED.value
        booking.payment_ref = event.payment_ref
        booking.confirmed_at = now
        return Outcome.PROCESSED

    if booking.status == BookingStatus.PENDING.value:
        booking.status = BookingStatus.EXPIRED.value
    booking.needs_review = True
    if booking.payment_ref is None:
        booking.payment_ref = event.payment_ref
    return Outcome.LATE_PAYMENT

def _on_failed(booking: Booking) -> Outcome:
    if booking.status == BookingStatus.CONFIRMED.value:
        return Outcome.IGNORED_STALE_FAILURE
    return Outcome.PAYMENT_FAILED_RECORDED

async def _apply(session: AsyncSession, event: PaymentEvent, now: datetime) -> Outcome:
    if event.type not in (SUCCEEDED, FAILED):
        return Outcome.IGNORED_UNKNOWN_TYPE

    booking = await booking_repo.get_for_update(session, event.booking_id)
    if booking is None:
        return Outcome.IGNORED_UNKNOWN_BOOKING

    if event.type == SUCCEEDED:
        return _on_succeeded(booking, event, now)
    return _on_failed(booking)


async def handle_payment_webhook(
    session: AsyncSession,
    *,
    raw_body: bytes,
    timestamp: str,
    signature: str,
    secret: str,
    tolerance_seconds: int,
    clock: Clock,
) -> WebhookResult:
    now = clock.now()


    verify_webhook(
        secret=secret,
        timestamp=timestamp,
        signature=signature,
        raw_body=raw_body,
        now=now,
        tolerance_seconds=tolerance_seconds,
    )

    try:
        event = PaymentEvent.model_validate_json(raw_body)
        payload = json.loads(raw_body)
    except ValueError as exc:
        raise InvalidPayload("malformed webhook payload") from exc

    async with session.begin():
        row_id = await webhook_repo.insert_if_new(
            session,event_id=event.event_id,event_type=event.type,payload=payload
        )
        if row_id is None:
            logger.info("webhook duplicate event_id=%s", event.event_id)
            return WebhookResult(Outcome.DUPLICATE.value, duplicate=True)

        outcome = await _apply(session, event, now)
        await webhook_repo.set_outcome(session, row_id, outcome.value)

    logger.info(
        "webhook event_id=%s type=%s booking=%s outcome=%s",
        event.event_id,
        event.type,
        event.booking_id,
        outcome.value,
    )
    return WebhookResult(outcome.value, duplicate=False)
