import argparse
import asyncio
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict


class SimulatorSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    webhook_secret: str
    webhook_url: str = "http://localhost:8000/api/v1/webhooks/payment"

@dataclass(frozen=True)
class Delivery:
    label: str
    status_code: str
    body : str


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def make_event(
        booking_id: str,payment_ref: str, event_type: str, event_id: str | None = None
) -> bytes:
    return json.dumps(
        {
            "event_id": event_id or f"evt_{uuid.uuid4().hex}",
            "type": event_type,
            "booking_id": booking_id,
            "payment_ref": payment_ref,
        }
    ).encode()


async def send(
client: httpx.AsyncClient,
    settings: SimulatorSettings,
    body: bytes,
    *,
    label: str,
    timestamp: int | None = None,
    signature: str | None = None,
) -> Delivery:
    ts = str(timestamp if timestamp is not None else int(time.time()))
    sig = signature if signature is not None else sign(settings.webhook_secret, ts, body)
    resp = await client.post(
        settings.webhook_url,
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": ts,
            "X-Webhook-Signature": sig,
        }
    )
    return Delivery(
        label,
        resp.status_code,
        resp.text
    )

Scenario = Callable[
    [httpx.AsyncClient, SimulatorSettings, str, str], Awaitable[list[Delivery]]
]



async def normal(
    client: httpx.AsyncClient, settings: SimulatorSettings, booking_id: str, payment_ref: str
) -> list[Delivery]:
    body = make_event(booking_id, payment_ref, "payment.succeeded")
    return [await send(client, settings, body, label="succeeded")]


async def failed(
    client: httpx.AsyncClient, settings: SimulatorSettings, booking_id: str, payment_ref: str
) -> list[Delivery]:
    body = make_event(booking_id, payment_ref, "payment.failed")
    return [await send(client, settings, body, label="failed")]


async def duplicate(
    client: httpx.AsyncClient, settings: SimulatorSettings, booking_id: str, payment_ref: str
) -> list[Delivery]:
    body = make_event(booking_id, payment_ref, "payment.succeeded")
    deliveries = []
    for i in range(1, 4):
        deliveries.append(await send(client, settings, body, label=f"delivery #{i}"))
    return deliveries


async def bad_signature(
    client: httpx.AsyncClient, settings: SimulatorSettings, booking_id: str, payment_ref: str
) -> list[Delivery]:
    body = make_event(booking_id, payment_ref, "payment.succeeded")
    return [await send(client, settings, body, label="forged", signature="0" * 64)]


async def stale_timestamp(
    client: httpx.AsyncClient, settings: SimulatorSettings, booking_id: str, payment_ref: str
) -> list[Delivery]:
    body = make_event(booking_id, payment_ref, "payment.succeeded")
    old = int(time.time()) - 1800
    return [await send(client, settings, body, label="replayed", timestamp=old)]


async def out_of_order(
    client: httpx.AsyncClient, settings: SimulatorSettings, booking_id: str, payment_ref: str
) -> list[Delivery]:
    failed_body = make_event(booking_id, payment_ref, "payment.failed")
    succeeded_body = make_event(booking_id, payment_ref, "payment.succeeded")
    return [
        await send(client, settings, succeeded_body, label="succeeded (delivered first)"),
        await send(client, settings, failed_body, label="failed (delivered late)"),
    ]


SCENARIOS: dict[str, Scenario] = {
    "normal": normal,
    "failed": failed,
    "duplicate": duplicate,
    "bad_signature": bad_signature,
    "stale_timestamp": stale_timestamp,
    "out_of_order": out_of_order,
}


async def run(scenario: str, booking_id: str, payment_ref: str) -> None:
    settings = SimulatorSettings()
    async with httpx.AsyncClient(timeout=10) as client:
        for d in await SCENARIOS[scenario](client, settings, booking_id, payment_ref):
            print(f"[{scenario}] {d.label}: {d.status_code} {d.body}")


def main() -> None:
    parser = argparse.ArgumentParser(description="API-তে সরাসরি chaos webhook পাঠায়")
    parser.add_argument("scenario", choices=sorted(SCENARIOS))
    parser.add_argument("booking_id")
    parser.add_argument("--payment-ref", default=None)
    args = parser.parse_args()
    ref = args.payment_ref or f"pay_{uuid.uuid4().hex[:16]}"
    asyncio.run(run(args.scenario, args.booking_id, ref))


if __name__ == "__main__":
    main()