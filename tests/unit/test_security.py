from datetime import UTC, datetime

import pytest

from app.core.security import (
    InvalidSignature,
    InvalidTimestamp,
    TimestampOutOfTolerance,
    compute_signature,
    verify_webhook,
)

SECRET = "test-secret"
BODY = b'{"event_id":"evt_1","type":"payment.succeeded"}'
NOW = datetime(2026, 11, 21, 12, 0, 0, tzinfo=UTC)
TS = str(int(NOW.timestamp()))


def _verify(*, timestamp: str = TS, body: bytes = BODY, secret: str = SECRET) -> None:
    # signature সবসময় আসল SECRET ও আসল BODY দিয়ে বানানো হয়
    signature = compute_signature(SECRET, timestamp, BODY)
    verify_webhook(
        secret=secret,
        timestamp=timestamp,
        signature=signature,
        raw_body=body,
        now=NOW,
        tolerance_seconds=300,
    )


def test_valid_webhook_passes() -> None:
    _verify()


def test_tampered_body_is_rejected() -> None:
    with pytest.raises(InvalidSignature):
        _verify(body=b'{"event_id":"evt_1","type":"payment.failed"}')


def test_wrong_secret_is_rejected() -> None:
    with pytest.raises(InvalidSignature):
        _verify(secret="wrong-secret")


def test_stale_timestamp_is_rejected() -> None:
    with pytest.raises(TimestampOutOfTolerance):
        _verify(timestamp=str(int(NOW.timestamp()) - 1800))


def test_future_timestamp_is_rejected() -> None:
    with pytest.raises(TimestampOutOfTolerance):
        _verify(timestamp=str(int(NOW.timestamp()) + 1800))


def test_boundary_timestamp_passes() -> None:
    _verify(timestamp=str(int(NOW.timestamp()) - 300))


def test_non_integer_timestamp_is_rejected() -> None:
    with pytest.raises(InvalidTimestamp):
        _verify(timestamp="abc")