"""Lightweight, dependency-free text normalization for duplicate scoring."""

import re

# Bangla digits are normalized to Latin digits so "3" and "৩" score equal.
_BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_WORD_RE = re.compile(r"[^\w\u0980-\u09FF]+", re.UNICODE)

# Tiny English-only function-word set. Bangla/Banglish words (e.g. "na",
# "amar") are deliberately NOT stopwords: they carry negation/ownership and
# often appear in both a report and its duplicate, so removing them would
# hide genuinely similar pairs during candidate selection.
_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is",
    "are", "was", "were", "be", "it", "we", "you", "i", "my", "me", "am",
}


def tokenize(text: str | None) -> list[str]:
    """Return normalized content tokens of ``text`` (lowercased, no punctuation)."""
    if not text:
        return []
    lowered = text.lower().translate(_BANGLA_DIGITS)
    cleaned = _WORD_RE.sub(" ", lowered)
    return [tok for tok in cleaned.split() if tok and tok not in _STOPWORDS]


def overlap_dice(a: str | None, b: str | None) -> float:
    """Dice coefficient over normalized token sets (0..1).

    Dice favors shared tokens more than Jaccard and is cheap. It is used
    only to pick candidates and to catch near-exact titles - the final
    merge decision is semantic (LLM judge) except for very high scores,
    so it never decides on paraphrases by itself.
    """
    ta = set(tokenize(a))
    tb = set(tokenize(b))
    if not ta or not tb:
        return 0.0
    intersect = len(ta & tb)
    return (2.0 * intersect) / (len(ta) + len(tb))
