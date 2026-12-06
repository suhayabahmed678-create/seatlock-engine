# ADR 001: Prevent double booking with a partial unique index

Status: Accepted

## Context

Many clients can try to hold the same seat at the same moment. An application-level
"check if free, then insert" races: two requests both see the seat as free and both insert.
The system must guarantee that a seat never has two active bookings, no matter how many
API instances run or how the code evolves.

## Decision

A booking row *is* the hold. The invariant is enforced by the database:

```sql
CREATE UNIQUE INDEX uq_bookings_active_seat
ON bookings (seat_id) WHERE status IN ('PENDING', 'CONFIRMED');
```

`hold_seat()` runs in one transaction:

1. Replay check: if the `Idempotency-Key` already exists, return that booking.
2. Verify the seat exists (404 otherwise).
3. Mark this seat's expired `PENDING` bookings as `EXPIRED` (frees the index slot).
4. `INSERT` the new `PENDING` booking inside a savepoint. On `IntegrityError`, look the
   key up again: found means a concurrent retry of the same request won (return it);
   not found means another user took the seat (409).

Webhook confirmation takes `SELECT ... FOR UPDATE` on the booking row, so confirm and expire
serialize on the same row.

Expiry correctness does not depend on the background worker: `hold_seat()` and the webhook
handler both compare `expires_at` to the injected clock. The worker only tidies stale rows,
in batches using `FOR UPDATE SKIP LOCKED` so it never blocks on rows a webhook is processing
and several workers can run side by side.

## Alternatives considered

- **Lock the seat row (`SELECT ... FOR UPDATE` on `seats`).** Correct, but needs a status column
  kept in sync with bookings, and the guarantee lives in code paths rather than in the schema.
- **Optimistic locking (`version` column).** Losers must retry; under heavy contention on a hot
  seat most of the work is wasted.
- **Redis distributed lock.** Adds a second source of truth and lock-expiry/clock problems.
  The database is still required to hold the final state, so the lock cannot be the guarantee.
- **SERIALIZABLE isolation.** Works, but pushes serialization-failure retry logic into every caller.

## Consequences

- The invariant holds even if a future code path forgets to check availability.
- Losing requests pay for one failed `INSERT` (rolled back to the savepoint).
- An expired-but-still-`PENDING` row holds the index slot until `hold_seat()` or the worker
  expires it, which is why step 3 exists.
- The design relies on PostgreSQL partial indexes.
- A benchmark comparing these strategies under load is planned (Phase 2). No performance claims
  are made until it exists.