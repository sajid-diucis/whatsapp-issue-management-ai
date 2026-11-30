"""Intent and status rules that gate duplicate detection.

Duplicate detection only runs for genuine issue-related reports and only
considers issues in an active state; resolved/closed issues are never
reused automatically, and ordinary conversation never enters this path.
"""

from app.ai.schemas import Intent
from app.models.enums import IssueStatus

# Intents that may describe an existing problem and therefore participate
# in duplicate detection. Greetings, announcements, questions unrelated to
# an existing issue, and reported_resolved reports never enter this path.
DEDUP_INTENTS = {
    Intent.new_issue.value,
    Intent.additional_information.value,
    Intent.unresolved.value,
}

# Statuses eligible to receive new reports as duplicates. A resolved or
# closed issue is not automatically merged into; a fresh report about the
# same problem then starts a new issue (resolution-verification happens
# administratively in a later milestone).
ACTIVE_ISSUE_STATUSES = {
    IssueStatus.new.value,
    IssueStatus.assigned.value,
    IssueStatus.in_progress.value,
    IssueStatus.waiting.value,
}
