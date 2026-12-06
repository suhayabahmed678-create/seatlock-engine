from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock, get_clock
from app.core.config import Settings, get_settings
from app.core.database import get_session
from app.core.security import InvalidSignature, InvalidTimestamp, TimestampOutOfTolerance
from app.services import webhook_service
from app.services.webhook_service import InvalidPayload


router = APIRouter(prefix="/webhooks", tags=["webhooks"])

@router.post("/payment")
async def payment_webhook(
        request: Request,
        session: Annotated[AsyncSession, Depends(get_session)],
        clock: Annotated[Clock, Depends(get_clock)],
        settings: Annotated[Settings, Depends(get_settings)],
        x_webhook_signature: Annotated[str | None, Header()] = None,
        x_webhook_timestamp: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    if not x_webhook_signature or not x_webhook_timestamp:
        raise HTTPException(status_code=401, detail="missing signature headers")

    raw_body = await request.body()

    try:
        result = await webhook_service.handle_payment_webhook(
            session,
            raw_body=raw_body,
            timestamp=x_webhook_timestamp,
            signature=x_webhook_signature,
            secret=settings.webhook_secret,
            tolerance_seconds=settings.webhook_tolerance_seconds,
            clock=clock,
        )

    except InvalidSignature:
        raise HTTPException(status_code=401, detail="invalid signature") from None
    except (InvalidTimestamp, TimestampOutOfTolerance):
        raise HTTPException(status_code=400, detail="invalid or expired timestamp") from None
    except InvalidPayload:
        raise HTTPException(status_code=400, detail="malformed payload") from None

    return {"outcome": result.outcome, "duplicate": result.duplicate}
