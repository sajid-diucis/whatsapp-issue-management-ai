"""WhatsApp Cloud API webhook endpoints (verification + event ingestion)."""

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.ingestion.service import ingest_events
from app.providers.meta.provider import MetaCloudAPIProvider
from app.providers.waha.provider import WAHAProvider

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def _provider(settings: Settings) -> MetaCloudAPIProvider:
    return MetaCloudAPIProvider(settings)


@router.get("/whatsapp")
async def verify_whatsapp_webhook(request: Request, settings: Settings = Depends(get_settings)):
    """Meta Cloud API subscription verification request.

    Returns the `hub.challenge` value as plain text only when the
    `hub.verify_token` matches the configured token.
    """
    params = request.query_params
    provider = _provider(settings)
    valid = provider.validate_webhook_verification(
        params.get("hub.mode"),
        params.get("hub.verify_token"),
        params.get("hub.challenge"),
    )
    if not valid:
        logger.warning("Webhook verification rejected (mode=%s)", params.get("hub.mode"))
        raise HTTPException(status_code=403, detail="verification failed")
    return PlainTextResponse(params.get("hub.challenge", ""))


@router.post("/whatsapp")
async def receive_whatsapp_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Ingest an authenticated Meta Cloud API webhook event.

    The request is rejected unless its `X-Hub-Signature-256` header matches an
    HMAC-SHA256 of the raw body signed with the configured app secret.
    """
    provider = _provider(settings)
    body = await request.body()
    if not provider.verify_webhook_request(request.headers, body):
        logger.warning("Webhook event rejected: invalid signature")
        raise HTTPException(status_code=403, detail="invalid signature")

    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid JSON payload") from None

    events = provider.parse_webhook(payload)
    if not events:
        logger.info("Webhook event contained no messages; ignored")
        return {"status": "ignored", "messages": 0}

    counts = await ingest_events(db, events, settings.job_max_attempts)
    logger.info(
        "Ingested webhook: created=%s duplicates=%s skipped=%s",
        counts["created"],
        counts["duplicates"],
        counts["skipped"],
    )
    return {"status": "received", **counts}


@router.post("/waha")
async def receive_waha_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Ingest an authenticated WAHA (WhatsApp HTTP API) webhook event.

    WAHA does not use hub-style GET verification. Instead, when an `hmac.key`
    is configured (global `WHATSAPP_HOOK_HMAC_KEY` or per-session), every POST
    carries `X-Webhook-Hmac` - an HMAC-SHA512 of the raw body. Events are
    rejected unless that signature matches the configured `WAHA_WEBHOOK_SECRET`.
    """
    provider = WAHAProvider(settings)
    body = await request.body()
    if not provider.verify_webhook_request(request.headers, body):
        logger.warning("WAHA webhook event rejected: invalid HMAC signature")
        raise HTTPException(status_code=403, detail="invalid signature")

    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid JSON payload") from None

    events = provider.parse_webhook(payload)
    if not events:
        logger.info("WAHA webhook event contained no inbound messages; ignored")
        return {"status": "ignored", "messages": 0}

    counts = await ingest_events(db, events, settings.job_max_attempts)
    logger.info(
        "Ingested WAHA webhook: created=%s duplicates=%s skipped=%s",
        counts["created"],
        counts["duplicates"],
        counts["skipped"],
    )
    return {"status": "received", **counts}
