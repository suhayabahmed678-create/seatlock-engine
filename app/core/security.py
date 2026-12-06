import hashlib
import hmac
from datetime import datetime

class SignatureError(Exception):
    pass


class InvalidSignature(SignatureError):
    pass


class InvalidTimestamp(SignatureError):
    pass


class TimestampOutOfTolerance(SignatureError):
    pass


def compute_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    """HMAC-SHA256(secret, "<timestamp>.<raw_body>") -> hex"""
    message = timestamp.encode() + b"." + raw_body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()

def verify_webhook(
    *,
    secret: str,
    timestamp: str,
    signature: str,
    raw_body: bytes,
    now: datetime,
    tolerance_seconds: int,
) -> None:

    expected = compute_signature(secret, timestamp, raw_body)
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise InvalidSignature("Signature did not match")

    try:
        sent_at = int(timestamp)
    except ValueError as exe:
        raise InvalidTimestamp("timestamp is not an integer") from exe

    if abs(int(now.timestamp()) - sent_at) > tolerance_seconds:
        raise TimestampOutOfTolerance("timestamp outside tolerance window")
