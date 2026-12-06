import asyncio
import logging
import uuid
from typing import Literal

import httpx
from fastapi import BackgroundTasks, FastAPI
from pydantic import BaseModel

from simulator.chaos import SCENARIOS, SimulatorSettings

logger = logging.getLogger("uvicorn.error")

app = FastAPI(title="Mock Payment Gateway")


class ChargeRequest(BaseModel):
    booking_id: uuid.UUID
    scenario: Literal[
        "normal", "failed", "duplicate", "bad_signature", "stale_timestamp", "out_of_order"
    ] = "normal"


class ChargeResponse(BaseModel):
    payment_ref: str
    scenario: str


async def deliver(scenario: str, booking_id: str, payment_ref: str) -> None:
    await asyncio.sleep(1)
    try:
        settings = SimulatorSettings()
        async with httpx.AsyncClient(timeout=10) as client:
            deliveries = await SCENARIOS[scenario](client, settings, booking_id, payment_ref)
    except httpx.HTTPError:
        logger.exception("webhook delivery failed (booking=%s)", booking_id)
        return
    for d in deliveries:
        logger.info("[%s] %s -> %s %s", scenario, d.label, d.status_code, d.body)


@app.post("/charge", response_model=ChargeResponse, status_code=202)
async def charge(req: ChargeRequest, background: BackgroundTasks) -> ChargeResponse:
    payment_ref = f"pay_{uuid.uuid4().hex[:16]}"
    background.add_task(deliver, req.scenario, str(req.booking_id), payment_ref)
    return ChargeResponse(payment_ref=payment_ref, scenario=req.scenario)