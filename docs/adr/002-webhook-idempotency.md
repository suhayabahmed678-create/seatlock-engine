# ADR 002: Webhook verification and idempotency

Status: Accepted

## Context

A payment gateway delivers webhooks at least once. It retries on non-2xx responses, may send
duplicates, may deliver events out of order, and anyone on the internet can POST to the endpoint.

## Decision

**Verification happens before any database write.**

- Signature: `HMAC-SHA256(secret, "<timestamp>.<raw_body>")`, compared with `hmac.compare_digest`.
  The handler reads `await request.body()` first; the signature covers the exact bytes received,
  not re-serialized JSON.
- Timestamp: rejected if more than `WEBHOOK_TOLERANCE_SECONDS` (default 300) away from the
  server clock, in either direction. This limits replay of captured requests.
- Failures return 401 (signature/headers) or 400 (timestamp/payload) and write nothing, so
  an attacker cannot fill `webhook_events`.

**Deduplication and state change share one transaction.**

```sql
INSERT INTO webhook_events (event_id, ...) VALUES (...)
ON CONFLICT (event_id) DO NOTHING RETURNING id;
```

No row returned means duplicate: respond 200 and do nothing. Otherwise the booking is updated
and the outcome recorded in the same transaction. A crash rolls back both, so the gateway's retry
is processed normally. Concurrent duplicates serialize on the unique index; exactly one wins.

**Outcomes for edge cases** (all return 200, because retrying would not change the result):

| Situation | Outcome | Booking |
|---|---|---|
| `succeeded`, hold valid | `PROCESSED` | `CONFIRMED` |
| `succeeded`, hold expired | `LATE_PAYMENT` | `EXPIRED`, `needs_review = true` |
| `failed` after `CONFIRMED` | `IGNORED_STALE_FAILURE` | stays `CONFIRMED` |
| `failed`, still `PENDING` | `PAYMENT_FAILED_RECORDED` | stays `PENDING` until TTL |
| second `succeeded`, same `payment_ref` | `ALREADY_CONFIRMED` | unchanged |
| second `succeeded`, different `payment_ref` | `DUPLICATE_PAYMENT` | `needs_review = true` |

A late payment never re-takes the seat, because another user may already hold it.
It is flagged for refund instead.

## Consequences

- Safe under retries, duplicates, reordering, and mid-request crashes.
- `webhook_events` grows without bound; a retention policy is needed in production.
- Duplicates are detected by `event_id` only; the payload is not compared with the stored one.
- Clients also send `Idempotency-Key` on `POST /bookings`, stored as a unique column on
  `bookings`. It makes hold creation retry-safe and is independent of webhook dedupe.
- Flagged bookings (`needs_review`) have no automated refund yet; reconciliation is Phase 2.