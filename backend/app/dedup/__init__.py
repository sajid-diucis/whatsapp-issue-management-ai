"""Semantic duplicate detection (M2.2).

Exposes ``find_duplicate_issue`` for the worker and the intent gate constant
used by the persistence layer.
"""

from app.dedup.matcher import find_duplicate_issue
from app.dedup.rules import ACTIVE_ISSUE_STATUSES, DEDUP_INTENTS

__all__ = [
    "ACTIVE_ISSUE_STATUSES",
    "DEDUP_INTENTS",
    "find_duplicate_issue",
]
