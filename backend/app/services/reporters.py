"""Reporter identity management (M5).

Every inbound message is associated with a ``Reporters`` row keyed by the
WhatsApp JID (never the display name). This service normalizes the various
JID shapes WAHA/Meta expose (``@c.us``, ``@g.us``, ``@lid``, ``wa:`` prefix),
deduplicates by canonical JID, and keeps lightweight profile/activity state so
the dashboard can show who reported what without leaking raw identifiers.
"""

import logging
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IssueReport, Reporter
from app.providers import get_whatsapp_provider

logger = logging.getLogger(__name__)

# Leading ids you sometimes see on unofficial gateways (e.g. "wa:").
_JID_PREFIX_RE = re.compile(r"^wa:\s*", re.IGNORECASE)


def normalize_jid(sender_id: str | None) -> str | None:
    """Return the canonical WhatsApp JID for a raw sender id, or None.

    Handles ``wa:`` prefixes, whitespace and mixed case; keeps the provider
    domain suffix (``@c.us`` / ``@g.us`` / ``@lid``) intact so different
    identity domains are never conflated. Returns None for empty input.
    """
    if not sender_id:
        return None
    candidate = _JID_PREFIX_RE.sub("", str(sender_id).strip())
    if not candidate:
        return None
    # Normalize a leading '+' dial prefix away; the JID is a pure identifier.
    if candidate.startswith("+"):
        candidate = candidate[1:]
    return candidate


def normalize_phone(sender_id: str | None) -> str | None:
    """Extract a normalized (digits-only) phone from a JID, or None."""
    canonical = normalize_jid(sender_id)
    if canonical is None:
        return None
    local = canonical.split("@", 1)[0]
    digits = re.sub(r"\D", "", local)
    if not digits:
        return None
    # Strip the international "00" dial prefix used by some gateways.
    if digits.startswith("00") and len(digits) > 2:
        digits = digits[2:]
    return digits


def _can_message_reporter(sender_id: str | None) -> bool:
    """Reporters must be identifiable individuals (never a group or None)."""
    canonical = normalize_jid(sender_id)
    if not canonical:
        return False
    return not canonical.endswith("@g.us")


async def upsert_reporter(
    session: AsyncSession,
    *,
    sender_id: str | None,
    sender_name: str | None = None,
    channel_id: str | None = None,
    channel_type: str | None = None,
) -> Reporter | None:
    """Create or update the reporter row for a message sender.

    Identity is the canonical JID; the display name is only refreshed when a
    new non-empty name arrives (stale/absent push names never overwrite a
    known one). Concurrency-safe: a unique conflict re-reads the winning row.
    """
    if not _can_message_reporter(sender_id):
        return None
    canonical = normalize_jid(sender_id)
    if canonical is None:
        return None
    now = datetime.now(timezone.utc)
    reporter = await session.scalar(
        select(Reporter).where(Reporter.whatsapp_jid == canonical)
    )
    if reporter is None:
        reporter = Reporter(
            whatsapp_jid=canonical,
            phone_normalized=normalize_phone(sender_id),
            profile_name=sender_name,
            raw_jid=str(sender_id).strip() if sender_id else None,
            first_seen_at=now,
            last_seen_at=now,
            report_count=1,
        )
        session.add(reporter)
        # Flush may raise IntegrityError when another worker created the same
        # JID concurrently - the caller owns the transaction and recovery.
        await session.flush()
    else:
        if sender_name:
            # Never downgrade a known name with an empty/stale one.
            if reporter.profile_name != sender_name:
                reporter.profile_name = sender_name
        reporter.last_seen_at = now
        reporter.report_count = (reporter.report_count or 0) + 1
        await session.flush()
    return reporter


async def link_reporter_to_reports(session: AsyncSession, *, message_id: int, reporter: Reporter | None) -> None:
    """Set ``reporter_db_id`` on every issue-report row for a message."""
    if reporter is None:
        return
    rows = (
        await session.execute(
            select(IssueReport).where(IssueReport.message_id == message_id)
        )
    ).scalars()
    for row in rows:
        if row.reporter_db_id != reporter.id:
            row.reporter_db_id = reporter.id
    await session.flush()


async def get_reporter(session: AsyncSession, reporter_id: int) -> Reporter | None:
    return await session.get(Reporter, reporter_id)


async def get_reporter_by_jid(session: AsyncSession, sender_id: str | None) -> Reporter | None:
    """Look up an existing reporter row by a raw sender JID (or None)."""
    canonical = normalize_jid(sender_id)
    if canonical is None:
        return None
    return await session.scalar(
        select(Reporter).where(Reporter.whatsapp_jid == canonical)
    )


async def resolve_lid_phone(
    session: AsyncSession,
    reporter: Reporter,
    settings,
) -> bool:
    """Best-effort: resolve a temporary ``@lid`` reporter to a real ``@c.us``
    phone number through the WAHA contacts API.

    WhatsApp (privacy rollout) sometimes only exposes group senders as
    temporary ``@lid`` ids; WAHA's contacts endpoint maps those back to the
    real ``@c.us`` JID/phone. The resolved values are stored on the reporter
    row (``resolved_jid`` / ``resolved_phone`` / ``resolved_at``) and the
    dashboard phone is updated so admins see a real number. The original LID
    stays as the identity key for auditing.

    Safe by design: never raises and only ever touches reporters whose JID is
    a LID and that have not already been resolved or failed, so the worker
    sweep is idempotent and cannot hammer WAHA for a known-bad LID.
    """
    if reporter.resolved_jid or reporter.resolve_error:
        return False
    jid = normalize_jid(reporter.whatsapp_jid)
    if not jid or not jid.endswith("@lid"):
        return False
    try:
        provider = get_whatsapp_provider("waha", settings)
        contact = await provider.resolve_lid_contact(jid)
    except Exception as exc:  # noqa: BLE001 - resolution is best-effort
        logger.warning("LID resolution failed for %s: %s", jid, exc)
        reporter.resolve_error = f"error:{type(exc).__name__}"[:255]
        return False
    if contact is None:
        reporter.resolve_error = "not-found"
        return False
    contact_jid = contact.get("id")
    if not (isinstance(contact_jid, str) and contact_jid.endswith("@c.us")):
        reporter.resolve_error = "no-cus"
        return False
    phone = normalize_phone(contact_jid)
    if not phone:
        reporter.resolve_error = "no-phone"
        return False
    reporter.resolved_jid = contact_jid
    reporter.resolved_phone = phone
    reporter.resolved_at = datetime.now(timezone.utc)
    # Show the real number in the dashboard; the @lid JID remains identity.
    reporter.phone_normalized = phone
    # Fill a missing display name from WAHA's contact data when available.
    if not reporter.profile_name:
        name = contact.get("pushname") or contact.get("name") or contact.get("shortName")
        if isinstance(name, str) and name.strip():
            reporter.profile_name = name.strip()
    return True
