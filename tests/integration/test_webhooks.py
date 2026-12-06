import asyncio
import json
import uuid

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import FakeClock
from app.core.security import compute_signature
from app.models import Booking, WebhookEvent
from app.repositories import webhook_repo
from app.services.booking_service import hold_seat

SECRET = "test-secret"  # tests/integration/conftest.py-র সাথে এক
URL = "/api/v1/webhooks/payment"
Factory = async_sessionmaker[AsyncSession]


# ---------- helpers ----------


def make_body(
    booking_id: uuid.UUID,
    event_type: str = "payment.succeeded",
    *,
    event_id: str | None = None,
    payment_ref: str = "pay_1",
) -> bytes:
    return json.dumps(
        {
            "event_id": event_id or f"evt_{uuid.uuid4().hex}",
            "type": event_type,
            "booking_id": str(booking_id),
            "payment_ref": payment_ref,
        }
    ).encode()


def signed_headers(body: bytes, timestamp: int) -> dict[str, str]:
    ts = str(timestamp)
    return {
        "Content-Type": "application/json",
        "X-Webhook-Timestamp": ts,
        "X-Webhook-Signature": compute_signature(SECRET, ts, body),
    }


async def deliver(
    client: AsyncClient, clock: FakeClock, body: bytes, *, timestamp_offset: int = 0
) -> httpx.Response:
    ts = int(clock.now().timestamp()) + timestamp_offset
    return await client.post(URL, content=body, headers=signed_headers(body, ts))


async def make_booking(
    factory: Factory,
    seat_id: uuid.UUID,
    clock: FakeClock,
    user: str = "u1",
    key: str = "key-00000001",
) -> uuid.UUID:
    async with factory() as session:
        result = await hold_seat(
            session,
            seat_id=seat_id,
            user_id=user,
            idempotency_key=key,
            clock=clock,
            ttl_seconds=600,
        )
    return result.booking.id


async def load_booking(factory: Factory, booking_id: uuid.UUID) -> Booking:
    async with factory() as session:
        booking = await session.get(Booking, booking_id)
    assert booking is not None
    return booking


async def webhook_count(factory: Factory) -> int:
    async with factory() as session:
        return int(await session.scalar(select(func.count()).select_from(WebhookEvent)) or 0)


# ---------- happy path ও idempotency ----------


async def test_valid_webhook_confirms_booking(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)

    resp = await deliver(client, clock, make_body(booking_id))

    assert resp.status_code == 200
    assert resp.json() == {"outcome": "PROCESSED", "duplicate": False}
    booking = await load_booking(session_factory, booking_id)
    assert booking.status == "CONFIRMED"
    assert booking.payment_ref == "pay_1"
    assert booking.confirmed_at is not None


async def test_duplicate_delivery_is_processed_once(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)
    body = make_body(booking_id)

    responses = [await deliver(client, clock, body) for _ in range(3)]

    assert [r.status_code for r in responses] == [200, 200, 200]
    assert responses[0].json()["outcome"] == "PROCESSED"
    assert responses[1].json() == {"outcome": "DUPLICATE", "duplicate": True}
    assert responses[2].json() == {"outcome": "DUPLICATE", "duplicate": True}
    assert await webhook_count(session_factory) == 1


async def test_concurrent_duplicates_are_processed_once(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)
    body = make_body(booking_id)

    responses = await asyncio.gather(*(deliver(client, clock, body) for _ in range(20)))

    outcomes = [r.json()["outcome"] for r in responses]
    assert outcomes.count("PROCESSED") == 1
    assert outcomes.count("DUPLICATE") == 19
    assert await webhook_count(session_factory) == 1
    assert (await load_booking(session_factory, booking_id)).status == "CONFIRMED"


# ---------- security ----------


async def test_bad_signature_is_rejected(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)
    body = make_body(booking_id)
    headers = signed_headers(body, int(clock.now().timestamp()))
    headers["X-Webhook-Signature"] = "0" * 64

    resp = await client.post(URL, content=body, headers=headers)

    assert resp.status_code == 401
    assert (await load_booking(session_factory, booking_id)).status == "PENDING"
    assert await webhook_count(session_factory) == 0


async def test_tampered_body_is_rejected(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)
    signed_body = make_body(booking_id, "payment.failed", event_id="evt_a")
    sent_body = make_body(booking_id, "payment.succeeded", event_id="evt_a")
    headers = signed_headers(signed_body, int(clock.now().timestamp()))

    resp = await client.post(URL, content=sent_body, headers=headers)

    assert resp.status_code == 401
    assert (await load_booking(session_factory, booking_id)).status == "PENDING"


async def test_stale_timestamp_is_rejected(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)

    resp = await deliver(client, clock, make_body(booking_id), timestamp_offset=-1800)

    assert resp.status_code == 400
    assert (await load_booking(session_factory, booking_id)).status == "PENDING"
    assert await webhook_count(session_factory) == 0


async def test_missing_headers_are_rejected(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)

    resp = await client.post(URL, content=make_body(booking_id))

    assert resp.status_code == 401


@pytest.mark.parametrize("body", [b"not json", b'{"event_id": "evt_x"}'])
async def test_malformed_payload_with_valid_signature_is_rejected(
    client: AsyncClient, clock: FakeClock, body: bytes
) -> None:
    resp = await deliver(client, clock, body)
    assert resp.status_code == 400


# ---------- ব্যবসায়িক edge case ----------


async def test_late_payment_after_hold_expired(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)
    clock.advance(601)  # TTL (600s) পেরিয়ে গেছে

    resp = await deliver(client, clock, make_body(booking_id))

    assert resp.status_code == 200
    assert resp.json()["outcome"] == "LATE_PAYMENT"
    booking = await load_booking(session_factory, booking_id)
    assert booking.status == "EXPIRED"
    assert booking.needs_review is True
    assert booking.confirmed_at is None


async def test_late_payment_does_not_steal_reassigned_seat(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    first = await make_booking(session_factory, seat_ids[0], clock, "u1", "key-00000001")
    clock.advance(601)
    second = await make_booking(session_factory, seat_ids[0], clock, "u2", "key-00000002")

    resp = await deliver(client, clock, make_body(first, payment_ref="pay_late"))

    assert resp.json()["outcome"] == "LATE_PAYMENT"
    b1 = await load_booking(session_factory, first)
    b2 = await load_booking(session_factory, second)
    assert (b1.status, b1.needs_review) == ("EXPIRED", True)
    assert b2.status == "PENDING"  # নতুন ইউজারের hold অক্ষত


async def test_succeeded_after_failed_still_confirms(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)

    failed = await deliver(client, clock, make_body(booking_id, "payment.failed"))
    assert failed.json()["outcome"] == "PAYMENT_FAILED_RECORDED"
    assert (await load_booking(session_factory, booking_id)).status == "PENDING"

    succeeded = await deliver(client, clock, make_body(booking_id))
    assert succeeded.json()["outcome"] == "PROCESSED"
    assert (await load_booking(session_factory, booking_id)).status == "CONFIRMED"


async def test_failed_after_succeeded_is_ignored(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)

    await deliver(client, clock, make_body(booking_id))
    late_failure = await deliver(client, clock, make_body(booking_id, "payment.failed"))

    assert late_failure.json()["outcome"] == "IGNORED_STALE_FAILURE"
    assert (await load_booking(session_factory, booking_id)).status == "CONFIRMED"


async def test_second_success_event_with_same_payment_ref(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)

    await deliver(client, clock, make_body(booking_id, payment_ref="pay_1"))
    again = await deliver(client, clock, make_body(booking_id, payment_ref="pay_1"))

    assert again.json()["outcome"] == "ALREADY_CONFIRMED"
    assert (await load_booking(session_factory, booking_id)).needs_review is False


async def test_second_success_with_different_payment_ref_flags_review(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)

    await deliver(client, clock, make_body(booking_id, payment_ref="pay_1"))
    again = await deliver(client, clock, make_body(booking_id, payment_ref="pay_2"))

    assert again.json()["outcome"] == "DUPLICATE_PAYMENT"
    booking = await load_booking(session_factory, booking_id)
    assert booking.status == "CONFIRMED"
    assert booking.payment_ref == "pay_1"
    assert booking.needs_review is True


async def test_unknown_booking_is_acknowledged(
    client: AsyncClient, session_factory: Factory, clock: FakeClock
) -> None:
    resp = await deliver(client, clock, make_body(uuid.uuid4()))

    assert resp.status_code == 200
    assert resp.json()["outcome"] == "IGNORED_UNKNOWN_BOOKING"
    assert await webhook_count(session_factory) == 1


async def test_unknown_event_type_is_acknowledged(
    client: AsyncClient, session_factory: Factory, seat_ids: list[uuid.UUID], clock: FakeClock
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)

    resp = await deliver(client, clock, make_body(booking_id, "refund.created"))

    assert resp.json()["outcome"] == "IGNORED_UNKNOWN_TYPE"
    assert (await load_booking(session_factory, booking_id)).status == "PENDING"


# ---------- crash safety ----------


async def test_crash_midway_rolls_back_everything(
    client: AsyncClient,
    session_factory: Factory,
    seat_ids: list[uuid.UUID],
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    booking_id = await make_booking(session_factory, seat_ids[0], clock)
    body = make_body(booking_id)

    async def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("simulated crash")

    monkeypatch.setattr(webhook_repo, "set_outcome", boom)
    with pytest.raises(RuntimeError):
        await deliver(client, clock, body)
    monkeypatch.undo()

    # dedupe row-ও নেই, booking-ও বদলায়নি
    assert await webhook_count(session_factory) == 0
    assert (await load_booking(session_factory, booking_id)).status == "PENDING"

    # গেটওয়ের retry এবার সফলভাবে প্রসেস হয়
    retry = await deliver(client, clock, body)
    assert retry.json()["outcome"] == "PROCESSED"