"""M5 reporter identity tests: JID normalization, phone extraction, dedup."""

import pytest
from sqlalchemy import select

from app.models import IssueReport, Message, Reporter
from app.services.reporters import (
    link_reporter_to_reports,
    normalize_jid,
    normalize_phone,
    upsert_reporter,
)


def test_normalize_jid_strips_wa_prefix_and_plus():
    assert normalize_jid("wa:8801711111111@c.us") == "8801711111111@c.us"
    assert normalize_jid("+8801711111111@c.us") == "8801711111111@c.us"
    assert normalize_jid(" 8801711111111@c.us ") == "8801711111111@c.us"
    assert normalize_jid(None) is None
    assert normalize_jid("") is None


def test_normalize_jid_preserves_identity_domain():
    assert normalize_jid("8801711111111@lid") == "8801711111111@lid"
    assert normalize_jid("12025550123@c.us") != normalize_jid("12025550123@lid")


def test_normalize_phone_digits_only():
    assert normalize_phone("+8801711111111@c.us") == "8801711111111"
    assert normalize_phone("0012025550123@c.us") == "12025550123"
    assert normalize_phone("abcdef@c.us") is None


async def test_upsert_creates_reporter(db_session):
    reporter = await upsert_reporter(
        db_session,
        sender_id="8801711111111@c.us",
        sender_name="Rahim",
        channel_id="12025550123@g.us",
        channel_type="group",
    )
    assert reporter is not None
    assert reporter.whatsapp_jid == "8801711111111@c.us"
    assert reporter.phone_normalized == "8801711111111"
    assert reporter.profile_name == "Rahim"
    assert reporter.report_count == 1
    await db_session.commit()


async def test_upsert_dedupes_by_jid_and_counts(db_session):
    first = await upsert_reporter(db_session, sender_id="8801711111111@c.us", sender_name="Rahim")
    assert first is not None
    again = await upsert_reporter(db_session, sender_id="8801711111111@c.us", sender_name="Rahim")
    assert again.id == first.id
    await db_session.commit()
    count = (
        await db_session.execute(
            select(Reporter).where(Reporter.whatsapp_jid == "8801711111111@c.us")
        )
    ).scalars().first()
    assert count.report_count == 2
    await db_session.commit()


async def test_upsert_group_sender_skipped(db_session):
    reporter = await upsert_reporter(
        db_session, sender_id="12025550123@g.us", sender_name="Some Group"
    )
    assert reporter is None


async def test_name_not_downgraded_by_empty(db_session):
    first = await upsert_reporter(db_session, sender_id="8801711111111@c.us", sender_name="Rahim")
    assert first.profile_name == "Rahim"
    again = await upsert_reporter(db_session, sender_id="8801711111111@c.us", sender_name=None)
    assert again.profile_name == "Rahim"
    await db_session.commit()


async def test_link_reporter_to_reports(db_session):
    message = Message(
        provider="waha",
        provider_message_id="wamid.m5rep1",
        sender_id="8801711111111@c.us",
        channel_id="12025550123@g.us",
        channel_type="group",
        message_type="text",
        text="problem",
        raw_payload={},
    )
    db_session.add(message)
    await db_session.flush()
    reporter = await upsert_reporter(db_session, sender_id="8801711111111@c.us")

    from app.models import Issue

    issue = Issue(ref_id="ISS-T", title="t", category="x", status="new")
    db_session.add(issue)
    await db_session.flush()
    db_session.add(IssueReport(issue_id=issue.id, message_id=message.id, reporter_id=message.sender_id))
    await db_session.flush()

    await link_reporter_to_reports(db_session, message_id=message.id, reporter=reporter)
    report = await db_session.scalar(
        select(IssueReport).where(IssueReport.message_id == message.id)
    )
    assert report.reporter_db_id == reporter.id
    await db_session.commit()
