"""M5 context-aware reply handling (CRH): linking, ambiguity, expiry."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.ai.schemas import ExtractionResult, Intent, Urgency
from app.models import (
    CommunicationMessage,
    ConversationContext,
    Issue,
    Message,
    Reporter,
)
from app.services import crh
from app.services.reporters import upsert_reporter


def _extraction(location=None, text="Mirpur 10, near metro station"):
    return ExtractionResult(
        is_issue=True,
        issue_title="Road damage",
        problem_description=text,
        category="infrastructure",
        location=location,
        urgency=Urgency.medium,
        intent=Intent.additional_information,
        confidence=0.85,
        missing_information=None,
        language="bn",
    )


async def _reporter(db_session, jid="8801711111111@c.us", name="Rahim"):
    return await upsert_reporter(db_session, sender_id=jid, sender_name=name)


async def _dm_message(db_session, reporter, message_id="wamid.crh1", text="Mirpur 10 te"):
    message = Message(
        provider="waha",
        provider_message_id=message_id,
        sender_id=reporter.whatsapp_jid,
        channel_id=reporter.whatsapp_jid,
        channel_type="private",
        message_type="text",
        text=text,
        raw_payload={},
    )
    db_session.add(message)
    await db_session.flush()
    return message


async def _issue(db_session, reporter, source_message):
    from app.models import IssueReport

    issue = Issue(ref_id="ISS-9001", title="Road damage", category="infrastructure", status="new")
    db_session.add(issue)
    await db_session.flush()
    db_session.add(IssueReport(issue_id=issue.id, message_id=source_message.id, reporter_id=reporter.whatsapp_jid, reporter_db_id=reporter.id))
    await db_session.flush()
    return issue


async def _open_context(db_session, reporter, issue, missing="location", origin="auto_followup"):
    context = ConversationContext(
        conversation_id=f"{origin}-ctx-{missing}",
        reporter_id=reporter.id,
        issue_id=issue.id if issue else None,
        state="WAITING_FOR_REPORTER",
        pending_question=f"waiting for {missing}",
        missing_information=missing,
        origin=origin,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=72),
    )
    db_session.add(context)
    await db_session.flush()
    return context


async def test_reply_linked_to_single_context_and_fills_missing(db_session):
    reporter = await _reporter(db_session)
    source = await _dm_message(db_session, reporter, message_id="wamid.crh_src")
    issue = await _issue(db_session, reporter, source)
    context = await _open_context(db_session, reporter, issue, missing="location")
    assert issue.location is None

    reply = await _dm_message(db_session, reporter, message_id="wamid.crh_reply", text="Mirpur 10 te")
    decision = await crh.handle_private_reply(
        db_session, message=reply, reporter=reporter, extraction=_extraction(location="Mirpur 10, Dhaka")
    )
    assert decision["action"] == "linked"
    assert decision["issue_id"] == issue.id

    assert issue.location == "Mirpur 10, Dhaka"
    refreshed = await db_session.get(ConversationContext, context.id)
    assert refreshed.state == "COMPLETED"
    comm = await db_session.scalar(
        select(CommunicationMessage).where(CommunicationMessage.message_id == reply.id)
    )
    assert comm is not None
    assert comm.kind == "reply"
    assert comm.issue_id == issue.id
    await db_session.commit()


async def test_reply_without_context_not_attached(db_session):
    reporter = await _reporter(db_session)
    reply = await _dm_message(db_session, reporter, message_id="wamid.crh_new")
    decision = await crh.handle_private_reply(
        db_session, message=reply, reporter=reporter, extraction=_extraction()
    )
    assert decision["action"] == "no_context"
    assert await db_session.scalar(
        select(CommunicationMessage.id).where(CommunicationMessage.message_id == reply.id)
    ) is None
    await db_session.commit()


async def test_multiple_pending_contexts_are_ambiguous(db_session):
    reporter = await _reporter(db_session)
    source = await _dm_message(db_session, reporter, message_id="wamid.crh_src2")
    issue = await _issue(db_session, reporter, source)
    c1 = await _open_context(db_session, reporter, issue, missing="location")
    c2 = await _open_context(db_session, reporter, issue, missing="photos", origin="admin_dm")

    reply = await _dm_message(db_session, reporter, message_id="wamid.crh_amb")
    decision = await crh.handle_private_reply(
        db_session, message=reply, reporter=reporter, extraction=_extraction()
    )
    assert decision["action"] == "ambiguous"
    assert await db_session.get(ConversationContext, c1.id) is not None
    assert (await db_session.get(ConversationContext, c1.id)).state == "WAITING_FOR_ADMIN"
    assert (await db_session.get(ConversationContext, c2.id)).state == "WAITING_FOR_ADMIN"
    note = await db_session.scalar(
        select(CommunicationMessage).where(CommunicationMessage.kind == "note")
    )
    assert note is not None
    await db_session.commit()


async def test_expired_context_not_used(db_session):
    reporter = await _reporter(db_session)
    source = await _dm_message(db_session, reporter, message_id="wamid.crh_src3")
    issue = await _issue(db_session, reporter, source)
    context = ConversationContext(
        conversation_id="expired-ctx",
        reporter_id=reporter.id,
        issue_id=issue.id,
        state="WAITING_FOR_REPORTER",
        pending_question="waiting for location",
        missing_information="location",
        origin="auto_followup",
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db_session.add(context)
    await db_session.flush()

    reply = await _dm_message(db_session, reporter, message_id="wamid.crh_exp")
    decision = await crh.handle_private_reply(
        db_session, message=reply, reporter=reporter, extraction=_extraction()
    )
    assert decision["action"] in ("expired", "no_context")
    assert (await db_session.get(ConversationContext, context.id)).state == "EXPIRED"
    await db_session.commit()
