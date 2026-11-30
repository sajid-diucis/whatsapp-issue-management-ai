"""Structured extraction schema validated with Pydantic.

Matches the M2.1 spec: every AI response is validated against
``ExtractionResult`` before it is persisted or reported as successful.
"""

import enum

from pydantic import BaseModel, Field


class Intent(str, enum.Enum):
    """Observed intent of an inbound message (an observation, not a state)."""

    new_issue = "new_issue"
    additional_information = "additional_information"
    unresolved = "unresolved"
    reported_resolved = "reported_resolved"
    unrelated = "unrelated"
    unclear = "unclear"


class Urgency(str, enum.Enum):
    """Suggested urgency from the reporter's situation, not admin priority."""

    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"
    unknown = "unknown"


class ExtractionResult(BaseModel):
    """Structured understanding of one inbound chat message.

    Rules enforced by the prompt and validators:
    - Missing facts (e.g. location) must be null, never invented.
    - ``confidence`` is a 0..1 model score, not an administrative priority.
    - ``intent`` is an observation; it never changes issue state by itself.
    """

    is_issue: bool
    issue_title: str | None = None
    problem_description: str | None = None
    category: str | None = None
    location: str | None = None
    urgency: Urgency = Urgency.unknown
    intent: Intent = Intent.unclear
    confidence: float = Field(ge=0.0, le=1.0)
    missing_information: str | None = None
    language: str | None = None


class IssueCandidate(BaseModel):
    """A compact view of an existing issue for duplicate judgment."""

    issue_id: int
    ref_id: str
    title: str | None = None
    description: str | None = None
    status: str | None = None


class DuplicateVerdict(BaseModel):
    """AI judgment for one candidate issue."""

    issue_id: int
    is_duplicate: bool
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str | None = None
