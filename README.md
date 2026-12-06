# Seatlock Engine

A high-concurrency seat booking backend with a simulated payment gateway.
Built to show how to get these right: no double booking under contention, and webhooks that
are authenticated, replay-resistant, and idempotent.

Stack: Python 3.12, FastAPI, SQLAlchemy 2.0 (async), PostgreSQL 16, Alembic, pytest.

## Guarantees (each one has a test)

| Guarantee | How |
|---|---|
| A seat never has two active bookings | Partial unique index; 200 parallel requests, exactly N winners |
| Client retries do not double-book | `Idempotency-Key` on `POST /bookings` |
| Forged or tampered webhooks are rejected | HMAC-SHA256 over the raw body, constant-time compare |
| Replayed webhooks are rejected | Timestamp tolerance window |
| Duplicate webhooks are processed once | `webhook_events.event_id` unique + `ON CONFLICT DO NOTHING`, same transaction as the state change |
| A crash mid-webhook leaves no half state | Single transaction; the gateway's retry succeeds |
| Late payments never steal a re-sold seat | Booking marked `EXPIRED` + `needs_review` |

## Quick start

```powershell
docker compose up -d
Copy-Item .env.example .env        # set WEBHOOK_SECRET to a long random string
uv sync
uv run alembic upgrade head
uv run python -m scripts.seed      # prints the demo event id
uv run uvicorn app.main:app --reload
```

Interactive API docs: http://localhost:8000/docs

## Try the full payment flow

```powershell
# second terminal: mock payment gateway
uv run uvicorn simulator.gateway:app --port 9000
```

```powershell
$seats = Invoke-RestMethod http://localhost:8000/api/v1/events/<EVENT_ID>/seats
$body  = @{ seat_id = $seats[0].id; user_id = "user-1" } | ConvertTo-Json
$h     = @{ "Idempotency-Key" = "demo-key-$(Get-Random)" }
$b = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/bookings -Headers $h -ContentType "application/json" -Body $body

# scenario: normal | failed | duplicate | bad_signature | stale_timestamp | out_of_order
$pay = @{ booking_id = $b.id; scenario = "duplicate" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:9000/charge -ContentType "application/json" -Body $pay
Start-Sleep 3
Invoke-RestMethod http://localhost:8000/api/v1/bookings/$($b.id)
```

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/events/{id}/seats` | Seat availability |
| POST | `/api/v1/bookings` | Hold a seat (`Idempotency-Key` header required). 201 new, 200 replay, 409 taken |
| GET | `/api/v1/bookings/{id}` | Booking status |
| POST | `/api/v1/webhooks/payment` | Gateway webhook (`X-Webhook-Timestamp`, `X-Webhook-Signature`) |

## Booking lifecycle

```mermaid
stateDiagram-v2
    [*] --> PENDING: hold (TTL 10 min)
    PENDING --> CONFIRMED: payment.succeeded before expiry
    PENDING --> EXPIRED: TTL passed
    EXPIRED --> EXPIRED: late payment (needs_review)
```

## Tests

```powershell
uv run pytest -v
```

Tests run against a real PostgreSQL (`seatlock_test`, created automatically), never SQLite,
because the guarantees depend on PostgreSQL locking and partial indexes.

- `tests/unit`: signature and timestamp verification
- `tests/integration`: booking service, every webhook scenario, expiry worker
- `tests/concurrency`: 200 parallel hold attempts on 1 and 10 seats

## Design

- [ADR 001: preventing double booking](docs/adr/001-db-locking.md)
- [ADR 002: webhook verification and idempotency](docs/adr/002-webhook-idempotency.md)

## Project layout

```
app/
  api/v1/          HTTP layer (raw body read here for HMAC)
  services/        business rules and transactions
  repositories/    all SQL
  workers/         expiry sweeper
  core/            config, db, security (pure HMAC functions), clock
  models/ schemas/
simulator/         mock gateway + chaos scenarios (independent of app code)
migrations/        Alembic
scripts/seed.py
tests/
```

## Status

Phase 1 (core) is complete. Planned: Locust load test with a no-double-booking report,
Dockerfile + one-command startup, CI, a `Payment` model, and a reconciliation job
for lost webhooks.