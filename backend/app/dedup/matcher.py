"""Semantic duplicate detection: link a new report to an existing issue.

Two-stage, deliberately conservative matching:

1. A cheap, dependency-free lexical stage scores the new extraction against
   open issues (title + description token overlap) and ranks a small
   candidate set. When nothing overlaps (different languages/scripts) the
   most recently updated open issues are used instead, so cross-language
   duplicates are still judged.
2. A near-exact lexical match (very high overlap) is linked without an AI
   call - wording barely differs, so the cost is zero.
3. Otherwise the AI provider (Groq) judges the whole candidate set in one
   structured call. The new report is linked only when exactly one
   candidate is judged a confident duplicate. Any uncertainty, multiple
   matches, low confidence, or provider failure falls back to creating a
   new issue.

Location is deliberately not part of matching; resolved/closed issues are
never reused automatically for a new report.
"""

import logging

from sqlalchemy import select

from app.ai import get_ai_provider
from app.ai.schemas import IssueCandidate
from app.core.config import Settings
from app.core.database import session_factory as _app_session_factory
from app.dedup.normalize import overlap_dice
from app.dedup.rules import ACTIVE_ISSUE_STATUSES
from app.models import Issue

logger = logging.getLogger(__name__)

ACTIVE_ISSUE_LIMIT = 30


def _report_text(extraction) -> str:
    """Concatenate the extracted title and description for scoring."""
    return " ".join(
        part for part in (extraction.issue_title or "", extraction.problem_description or "") if part
    )


def _issue_text(issue: Issue) -> str:
    return " ".join(part for part in (issue.title or "", issue.description or "") if part)


def _to_candidate(issue: Issue) -> IssueCandidate:
    return IssueCandidate(
        issue_id=issue.id,
        ref_id=issue.ref_id,
        title=issue.title,
        description=issue.description,
        status=issue.status,
    )


async def _active_issues(session_factory) -> list[Issue]:
    """Return the most recently updated open issues (newest first)."""
    async with session_factory() as session:
        stmt = (
            select(Issue)
            .where(Issue.status.in_(ACTIVE_ISSUE_STATUSES))
            .order_by(Issue.updated_at.desc())
            .limit(ACTIVE_ISSUE_LIMIT)
        )
        return list((await session.scalars(stmt)).all())


async def find_duplicate_issue(
    *, extraction, settings: Settings, provider=None, session_factory=None
) -> Issue | None:
    """Return the existing open issue a new report is a duplicate of, or None.

    Returns None when duplicate detection is disabled, there are no open
    issues, no candidate passes the cheap pre-filter, the judge is unsure,
    or the judgment call fails - all of which mean a new issue is created.
    """
    if not settings.dedup_enabled:
        return None

    report_text = _report_text(extraction)
    if not report_text.strip():
        return None

    issues = await _active_issues(session_factory or _app_session_factory)
    if not issues:
        return None

    scored: list[tuple[float, Issue]] = []
    for issue in issues:
        score = overlap_dice(report_text, _issue_text(issue))
        if score >= settings.dedup_prefilter_min_score:
            scored.append((score, issue))
    if not scored:
        # No lexical overlap can mean a different script (Bangla report vs
        # a Banglish/English issue). Fall back to the most recently updated
        # open issues so the semantic judge can still catch cross-language
        # duplicates; the candidate cap keeps the LLM call bounded.
        scored = [(0.0, issue) for issue in issues[: settings.dedup_max_candidates]]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    scored = scored[: settings.dedup_max_candidates]
    if not scored:
        return None

    best_score, best = scored[0]
    if best_score >= settings.dedup_exact_title_min_score:
        return best

    candidates = [_to_candidate(issue) for _, issue in scored]
    try:
        verdicts = await (provider or get_ai_provider()).judge_duplicates(extraction, candidates)
    except Exception:  # noqa: BLE001 - duplicate detection is best-effort
        logger.exception("Duplicate judgment failed; treating report as a new issue")
        return None

    if not verdicts:
        return None
    issue_by_id = {issue.id: issue for _, issue in scored}
    confident = [
        v
        for v in verdicts
        if v.is_duplicate and v.confidence >= settings.dedup_min_confidence
    ]
    if len(confident) == 1:
        return issue_by_id.get(confident[0].issue_id)
    # No confident match, or several equally good matches: creating a new
    # issue is safer than risking an incorrect merge.
    return None
