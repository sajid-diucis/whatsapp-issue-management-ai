"""M2.2 duplicate detection tests: semantic matching, linking, concurrency.

The AI judge and WhatsApp outbound are mocked - no real Groq or WAHA calls are
made, and no real WhatsApp message is sent.
"""

import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from app.ai.schemas import DuplicateVerdict, ExtractionResult, Intent, Urgency
from app.core.config import Settings
from app.dedup import find_duplicate_issue
from app.dedup.normalize import overlap_dice, tokenize
from app.jobs.worker import run_once
from app.models import (
    BackgroundJob,
    Issue,
    IssueReport,
    IssueStatus,
    JobStatus,
    Message,
    MessageExtraction,
    MessageStatus,
    OutboundKind,
    OutboundMessage,
)
from app.notifications.service import resolve_issue_link

from conftest import postgres_required

SENDER_A = "8801711111111@c.us"
SENDER_B = "8801711111112@c.us"


def _extraction(
    *,
    title="Website open hocche na",
    desc="Website open hocche na",
    intent=Intent.new_issue,
    language="en-bn",
    confidence=0.9,
    is_issue=True,
):
    return ExtractionResult(
        is_issue=is_issue,
        issue_title=title,
        problem_description=desc,
        category="it",
        location=None,
        urgency=Urgency.medium,
        intent=intent,
        confidence=confidence,
        missing_information=None,
        language=language,
    )


class _FakeAI:
    """Scripted AI provider: fixed extraction plus a configurable judge."""

    name = "groq"

    def __init__(self, result, judge=None):
        self.result = result
        self.judge = judge  # callable(candidates) -> list[DuplicateVerdict] | None
        self.extract_calls = 0
        self.judge_calls = 0

    def model_name(self):
        return "fake-model"

    async def extract(self, text):
        self.extract_calls += 1
        return self.result

    async def judge_duplicates(self, report, candidates):
        self.judge_calls += 1
        if self.judge is not None:
            return self.judge(candidates)
        return None


class _FakeSender:
    def __init__(self, response_id="wamid.sent"):
        self.response_id = response_id
        self.calls = []

    async def send_text(self, chat_id, text, *, reply_to=None):
        self.calls.append({"chat_id": chat_id, "text": text, "reply_to": reply_to})
        return self.response_id


@pytest.fixture(autouse=True)
def _worker_uses_test_session_factory(db_session_factory, monkeypatch):
    import app.jobs.worker as worker

    monkeypatch.setattr(worker, "session_factory", db_session_factory)


async def _seed_issue_and_source_report(
    session_factory,
    *,
    title,
    description,
    sender_id=SENDER_A,
    intent=Intent.new_issue,
):
    """Create an open issue the normal way (source message + extraction + report)."""
    async with session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id="wamid.source",
            sender_id=sender_id,
            channel_id=sender_id,
            channel_type="private",
            message_type="text",
            text=title,
            raw_payload={"type": "text"},
            processing_status=MessageStatus.processed,
        )
        session.add(message)
        await session.flush()
        extraction = MessageExtraction(
            message_id=message.id,
            provider="groq",
            model="fake",
            schema_version=1,
            is_issue=True,
            issue_title=title,
            problem_description=description,
            category="it",
            urgency=Urgency.medium.value,
            intent=intent.value,
            confidence=0.9,
            language="en-bn",
        )
        session.add(extraction)
        issue = await resolve_issue_link(session, message=message, extraction=extraction)
        await session.commit()
        return issue.id


async def _seed_resolved_issue(session_factory, *, title, description, sender_id=SENDER_A):
    """Create a resolved issue directly so it is excluded from matching."""
    async with session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id="wamid.resolved",
            sender_id=sender_id,
            channel_id=sender_id,
            channel_type="private",
            message_type="text",
            text=title,
            raw_payload={"type": "text"},
            processing_status=MessageStatus.processed,
        )
        session.add(message)
        await session.flush()
        issue = Issue(
            ref_id="",
            title=title,
            description=description,
            category="it",
            status=IssueStatus.resolved.value,
            resolved_at=datetime.now(timezone.utc),
            source_message_id=message.id,
        )
        session.add(issue)
        await session.flush()
        issue.ref_id = f"ISS-{issue.id:04d}"
        session.add(IssueReport(issue_id=issue.id, message_id=message.id, reporter_id=sender_id))
        await session.commit()
        return issue.id


async def _seed_message_and_job(
    session_factory,
    *,
    text="Site e dhukte parchi na",
    message_id_str="wamid.new",
    sender_id=SENDER_B,
):
    async with session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id=message_id_str,
            sender_id=sender_id,
            channel_id=sender_id,
            channel_type="private",
            message_type="text",
            text=text,
            raw_payload={"type": "text"},
            processing_status=MessageStatus.queued,
        )
        session.add(message)
        await session.flush()
        message_id = message.id
        session.add(
            BackgroundJob(
                job_type="process_message",
                payload={"message_id": message_id},
                status=JobStatus.queued,
                attempts=0,
                max_attempts=3,
            )
        )
        await session.commit()
        return message_id


async def _issue_count(session_factory) -> int:
    async with session_factory() as session:
        return await session.scalar(select(func.count()).select_from(Issue))


async def _report_rows(session_factory, issue_id):
    async with session_factory() as session:
        return (
            await session.scalars(
                select(IssueReport).where(IssueReport.issue_id == issue_id).order_by(IssueReport.id)
            )
        ).all()


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def test_normalization_maps_bangla_digits():
    assert tokenize("3 din") == tokenize("৩ din")


def test_overlap_scores_similar_banglish():
    # Both halves share "na"; the paraphrase itself has no shared content token,
    # so the score is small but above zero - it must still become a candidate.
    score = overlap_dice("Website open hocche na", "Site e dhukte parchi na")
    assert score > 0


async def test_cross_script_report_reaches_judge_and_stays_new(db_session_factory):
    # Bangla report vs Banglish issue: zero token overlap, so the matcher
    # falls back to the most recent open issues and still asks the judge.
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )
    calls = {"n": 0}

    class Judge:
        async def judge_duplicates(self, report, candidates):
            calls["n"] += 1
            assert len(candidates) == 1
            return [
                DuplicateVerdict(issue_id=issue_id, is_duplicate=False, confidence=0.5, reason="different")
            ]

    result = _extraction(title="ওয়েবসাইট খোলা যাচ্ছে না", desc="ওয়েবসাইট খোলা যাচ্ছে না")
    found = await find_duplicate_issue(
        extraction=result, settings=Settings(), provider=Judge(), session_factory=db_session_factory
    )
    assert found is None
    assert calls["n"] == 1


async def test_no_active_issues_no_judge_call(db_session_factory):
    calls = {"n": 0}

    class Judge:
        async def judge_duplicates(self, report, candidates):
            calls["n"] += 1
            return []

    found = await find_duplicate_issue(
        extraction=_extraction(), settings=Settings(), provider=Judge(), session_factory=db_session_factory
    )
    assert found is None
    assert calls["n"] == 0  # no open issues: no AI call at all


# ---------------------------------------------------------------------------
# Worker integration
# ---------------------------------------------------------------------------


async def test_same_issue_different_wording_links_to_existing(db_session_factory, monkeypatch):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )
    fake = _FakeAI(
        _extraction(),
        judge=lambda cands: [
            DuplicateVerdict(issue_id=issue_id, is_duplicate=True, confidence=0.95, reason="same login issue")
        ],
    )
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="Site e dhukte parchi na", message_id_str="wamid.d1")

    assert await run_once(limit=5) == 1

    assert await _issue_count(db_session_factory) == 1  # no new issue
    reports = await _report_rows(db_session_factory, issue_id)
    assert len(reports) == 2
    assert {r.reporter_id for r in reports} == {SENDER_A, SENDER_B}


async def test_bangla_banglish_equivalent_linked(db_session_factory, monkeypatch):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory,
        title="ওয়েবসাইট খোলা যাচ্ছে না",
        description="ওয়েবসাইট খোলা যাচ্ছে না",
    )
    fake = _FakeAI(
        _extraction(language="en-bn"),
        judge=lambda cands: [
            DuplicateVerdict(issue_id=issue_id, is_duplicate=True, confidence=0.9, reason="same website issue")
        ],
    )
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="Website open hocche na", message_id_str="wamid.d2")

    await run_once(limit=5)

    assert await _issue_count(db_session_factory) == 1
    assert len(await _report_rows(db_session_factory, issue_id)) == 2


async def test_different_issues_are_not_merged(db_session_factory, monkeypatch):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )
    fake = _FakeAI(
        _extraction(title="Amar team e new member add korte parchi na", desc="Amar team e new member add korte parchi na"),
        judge=lambda cands: [
            DuplicateVerdict(issue_id=issue_id, is_duplicate=False, confidence=0.9, reason="different problem")
        ],
    )
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(
        db_session_factory,
        text="Amar team e new member add korte parchi na",
        message_id_str="wamid.d3",
    )

    await run_once(limit=5)

    assert await _issue_count(db_session_factory) == 2  # report got its own issue
    new_issue = await _report_rows(db_session_factory, issue_id)
    assert len(new_issue) == 1  # existing issue untouched


async def test_similar_wording_different_meaning_not_merged(db_session_factory, monkeypatch):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Can not add new member to team", description="Can not add new member to team"
    )
    fake = _FakeAI(
        _extraction(title="Team member can not log in", desc="Team member can not log in"),
        judge=lambda cands: [
            DuplicateVerdict(issue_id=issue_id, is_duplicate=False, confidence=0.85, reason="different issue")
        ],
    )
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="Team member can not log in", message_id_str="wamid.d4")

    await run_once(limit=5)

    assert await _issue_count(db_session_factory) == 2


async def test_active_issue_eligible_for_dedup(db_session_factory, monkeypatch):
    # in_progress is an active status and must be considered for merging.
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Printer jammed", description="The office printer is jammed"
    )
    async with db_session_factory() as session:
        issue = await session.get(Issue, issue_id)
        issue.status = IssueStatus.in_progress.value
        await session.commit()

    fake = _FakeAI(
        _extraction(title="Office printer jammed again today", desc="Office printer jammed again today"),
        judge=lambda cands: [
            DuplicateVerdict(issue_id=issue_id, is_duplicate=True, confidence=0.95, reason="same printer")
        ],
    )
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="Office printer jammed again today", message_id_str="wamid.d5")

    await run_once(limit=5)

    assert await _issue_count(db_session_factory) == 1
    assert len(await _report_rows(db_session_factory, issue_id)) == 2


async def test_resolved_issue_is_not_reused(db_session_factory, monkeypatch):
    resolved_id = await _seed_resolved_issue(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )
    fake = _FakeAI(_extraction())
    fake.judge = lambda cands: (_ for _ in ()).throw(AssertionError("judge must not run"))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="Site e dhukte parchi na", message_id_str="wamid.d6")

    await run_once(limit=5)

    assert fake.judge_calls == 0
    assert await _issue_count(db_session_factory) == 2  # fresh issue for the new report
    assert len(await _report_rows(db_session_factory, resolved_id)) == 1  # resolved issue untouched


async def test_near_identical_report_linked_without_ai_call(db_session_factory, monkeypatch):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )
    fake = _FakeAI(_extraction(title="Website open hocche na", desc="Website open hocche na"))
    fake.judge = lambda cands: (_ for _ in ()).throw(AssertionError("judge must not be called"))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, message_id_str="wamid.d7")

    await run_once(limit=5)

    assert fake.judge_calls == 0
    assert await _issue_count(db_session_factory) == 1
    assert len(await _report_rows(db_session_factory, issue_id)) == 2


async def test_judge_failure_falls_back_to_new_issue(db_session_factory, monkeypatch):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )
    fake = _FakeAI(
        _extraction(title="Website cannot open", desc="Website cannot open"),
        judge=lambda cands: (_ for _ in ()).throw(RuntimeError("groq down")),
    )
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="Website cannot open", message_id_str="wamid.d8")

    await run_once(limit=5)

    # Best-effort: a judge failure must never corrupt ingestion - a new issue
    # is created and the message is processed normally.
    assert await _issue_count(db_session_factory) == 2
    async with db_session_factory() as session:
        message = await session.scalar(select(Message).where(Message.provider_message_id == "wamid.d8"))
        assert message.processing_status == MessageStatus.processed


async def test_dedup_disabled_creates_new_issue(db_session_factory, monkeypatch):
    await _seed_issue_and_source_report(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )
    fake = _FakeAI(_extraction())
    fake.judge = lambda cands: (_ for _ in ()).throw(AssertionError("judge must not be called"))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    monkeypatch.setattr("app.jobs.worker.get_settings", lambda: Settings(dedup_enabled=False))
    await _seed_message_and_job(db_session_factory, message_id_str="wamid.d9")

    await run_once(limit=5)

    assert fake.judge_calls == 0
    assert await _issue_count(db_session_factory) == 2


# ---------------------------------------------------------------------------
# Replay / idempotency / concurrency
# ---------------------------------------------------------------------------


async def test_message_replay_creates_single_link(db_session_factory, monkeypatch):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )
    fake = _FakeAI(
        _extraction(),
        judge=lambda cands: [
            DuplicateVerdict(issue_id=issue_id, is_duplicate=True, confidence=0.95, reason="same")
        ],
    )
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)

    await _seed_message_and_job(db_session_factory, message_id_str="wamid.replay")
    # duplicate delivery: a second queued job for the same message
    async with db_session_factory() as session:
        message = await session.scalar(select(Message).where(Message.provider_message_id == "wamid.replay"))
        session.add(
            BackgroundJob(
                job_type="process_message",
                payload={"message_id": message.id},
                status=JobStatus.queued,
                attempts=0,
                max_attempts=3,
            )
        )
        await session.commit()

    await run_once(limit=10)

    assert await _issue_count(db_session_factory) == 1
    reports = await _report_rows(db_session_factory, issue_id)
    assert len(reports) == 2  # source + this message, linked exactly once
    async with db_session_factory() as session:
        rows = (
            await session.scalars(
                select(IssueReport).where(IssueReport.message_id == message.id)
            )
        ).all()
        assert len(rows) == 1


async def test_same_message_linked_once(db_session_factory):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Street light not working", description="Street light not working"
    )
    async with db_session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id="wamid.samelink",
            sender_id=SENDER_B,
            channel_id=SENDER_B,
            channel_type="private",
            message_type="text",
            text="Street light not working",
            raw_payload={},
            processing_status=MessageStatus.processed,
        )
        session.add(message)
        await session.flush()
        extraction = MessageExtraction(
            message_id=message.id,
            provider="groq",
            model="fake",
            schema_version=1,
            is_issue=True,
            issue_title="Street light not working",
            problem_description="Street light not working",
            category="lighting",
            urgency=Urgency.medium.value,
            intent=Intent.new_issue.value,
            confidence=0.9,
            language="en",
        )
        issue = await session.get(Issue, issue_id)
        await resolve_issue_link(session, message=message, extraction=extraction, duplicate_issue=issue)
        await resolve_issue_link(session, message=message, extraction=extraction, duplicate_issue=issue)
        await session.commit()
        rows = (
            await session.scalars(select(IssueReport).where(IssueReport.message_id == message.id))
        ).all()
        assert len(rows) == 1


@postgres_required()
async def test_concurrent_reports_keep_one_issue(db_session_factory):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Website open hocche na", description="Website open hocche na"
    )

    async def link_one(pmid, sender):
        async with db_session_factory() as session:
            message = Message(
                provider="waha",
                provider_message_id=pmid,
                sender_id=sender,
                channel_id=sender,
                channel_type="private",
                message_type="text",
                text="Website open hocche na",
                raw_payload={},
                processing_status=MessageStatus.queued,
            )
            session.add(message)
            await session.flush()
            extraction = MessageExtraction(
                message_id=message.id,
                provider="groq",
                model="fake",
                schema_version=1,
                is_issue=True,
                issue_title="Website open hocche na",
                problem_description="Website open hocche na",
                category="it",
                urgency=Urgency.medium.value,
                intent=Intent.new_issue.value,
                confidence=0.9,
                language="en",
            )
            session.add(extraction)
            issue = await session.get(Issue, issue_id)
            await resolve_issue_link(session, message=message, extraction=extraction, duplicate_issue=issue)
            await session.commit()

    await asyncio.gather(
        link_one("wamid.cc1", "8801711111113@c.us"),
        link_one("wamid.cc2", "8801711111114@c.us"),
    )

    assert await _issue_count(db_session_factory) == 1
    assert len(await _report_rows(db_session_factory, issue_id)) == 3  # source + 2 concurrent


# ---------------------------------------------------------------------------
# Acknowledgements and intents
# ---------------------------------------------------------------------------


async def test_ack_references_existing_issue_id(db_session_factory, monkeypatch):
    issue_id = await _seed_issue_and_source_report(
        db_session_factory, title="Street light not working", description="Street light not working"
    )
    async with db_session_factory() as session:
        issue = await session.get(Issue, issue_id)
        ref_id = issue.ref_id

    fake = _FakeAI(
        _extraction(title="Street light not working", desc="Street light not working"),
        judge=lambda cands: [
            DuplicateVerdict(issue_id=issue_id, is_duplicate=True, confidence=0.95, reason="same light")
        ],
    )
    sender = _FakeSender()
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)
    monkeypatch.setattr(
        "app.jobs.worker.get_settings",
        lambda: Settings(whatsapp_ack_enabled=True, whatsapp_resolution_notify_enabled=False, job_max_attempts=3),
    )
    await _seed_message_and_job(
        db_session_factory, text="Street light not working", message_id_str="wamid.ackdup", sender_id=SENDER_B
    )

    await run_once(limit=5)

    async with db_session_factory() as session:
        outbound = await session.scalar(select(OutboundMessage).where(OutboundMessage.kind == OutboundKind.ack.value))
        assert outbound is not None
        assert ref_id in outbound.text
        assert outbound.message_id is not None
    assert sender.calls and sender.calls[0]["chat_id"] == SENDER_B
    assert sender.calls[0]["reply_to"] == "wamid.ackdup"


async def test_multiple_confident_matches_not_merged(db_session_factory, monkeypatch):
    # Two open issues both judged duplicates: merging would be wrong, so a
    # fresh issue is created instead (conservative).
    issue_a = await _seed_issue_and_source_report(
        db_session_factory, title="Website login failed for admin users", description="Website login failed for admin users"
    )
    async with db_session_factory() as session:
        msg = Message(
            provider="waha",
            provider_message_id="wamid.srcb",
            sender_id="8801711111999@c.us",
            channel_id="8801711111999@c.us",
            channel_type="private",
            message_type="text",
            text="Website login problem",
            raw_payload={},
            processing_status=MessageStatus.processed,
        )
        session.add(msg)
        await session.flush()
        issue_b = Issue(ref_id="", title="Website login problem", description="Website login problem", status=IssueStatus.new.value)
        session.add(issue_b)
        await session.flush()
        issue_b.ref_id = f"ISS-{issue_b.id:04d}"
        session.add(IssueReport(issue_id=issue_b.id, message_id=msg.id, reporter_id="8801711111999@c.us"))
        await session.commit()
        issue_b_id = issue_b.id

    fake = _FakeAI(
        _extraction(title="Website login failed", desc="Website login failed"),
        judge=lambda cands: [
            DuplicateVerdict(issue_id=issue_a, is_duplicate=True, confidence=0.9, reason="same"),
            DuplicateVerdict(issue_id=issue_b_id, is_duplicate=True, confidence=0.85, reason="same"),
        ],
    )
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="Website login failed", message_id_str="wamid.dmulti")

    await run_once(limit=5)

    assert fake.judge_calls == 1  # judge path, not the exact-match shortcut
    assert await _issue_count(db_session_factory) == 3  # both + a fresh one


async def test_normal_conversation_creates_no_issue(db_session_factory, monkeypatch):
    fake = _FakeAI(_extraction(intent=Intent.unrelated, is_issue=False))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="Good morning everyone!", message_id_str="wamid.gm")

    await run_once(limit=5)

    assert fake.judge_calls == 0
    assert await _issue_count(db_session_factory) == 0


async def test_unclear_ai_passes_through_without_issue(db_session_factory, monkeypatch):
    fake = _FakeAI(_extraction(intent=Intent.unclear))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    await _seed_message_and_job(db_session_factory, text="kichu ekta problem", message_id_str="wamid.unclear")

    await run_once(limit=5)

    assert fake.judge_calls == 0
    assert await _issue_count(db_session_factory) == 0
