"""Deterministic noise filter: cheap rules run before any AI call.

Clearly conversational messages (greetings, thanks, single words, emoji) are
flagged ``is_noise``; the worker then skips the paid AI call and records a
rule-based ``unrelated`` extraction. Ambiguous messages are NOT filtered here -
they go to the AI provider, which decides relevance.
"""

import re

# Single tokens considered noise (English + Bangla), after normalization.
_SINGLE_WORD_NOISE = {
    "hi", "hii", "hiii", "hello", "hey", "yo", "salam", "salaam", "ok", "okay",
    "k", "kk", "kka", "yes", "yeah", "yep", "no", "nope", "na", "thanks",
    "thank", "thx", "ty", "tysm", "welcome", "bye", "byee", "goodbye", "tc",
    "gm", "bn", "en", "\u09a7\u09a8\u09cd\u09af\u09ac\u09be\u09a6", "\u0986\u09b8\u09b8\u09be\u09b2\u09be\u09ae\u09c1", "\u0993\u09af\u09bc\u09be\u09b2\u09be\u0987\u0995\u09c1\u09ae", "\u09a0\u09bf\u0995", "\u0986\u099b\u09c7", "\u0986\u099a\u09cd\u099b\u09be",
    "\u09b9\u09cd\u09af\u09be\u0981", "\u09a8\u09be", "\u09ad\u09be\u09b2\u09cb", "\u09a5\u09be\u0995\u09ac\u09c7", "\u09b6\u09c1\u09ad",
}

# Multi-word phrases considered noise (normalized, space-joined).
_PHRASE_NOISE = {
    "good morning", "good afternoon", "good evening", "good night", "g morning",
    "g night", "thank you", "thanks a lot", "thank u", "take care",
    "have a nice day", "you are welcome", "ur welcome", "was salam",
    "assalamu alaikum", "assalamualaikum", "walikum assalam", "owaikumu salam",
    "\u09b6\u09c1\u09ad \u09b8\u0995\u09be\u09b2", "\u09b6\u09c1\u09ad \u09a6\u09c1\u09aa\u09c1\u09b0", "\u09b6\u09c1\u09ad \u09b8\u09a8\u09cd\u09a7\u09cd\u09af\u09be", "\u09b6\u09c1\u09ad \u09b0\u09be\u09a4\u09cd\u09b0\u09bf", "\u09a0\u09bf\u0995 \u0986\u099b\u09c7", "\u0986\u09b8\u09b8\u09be\u09b2\u09be\u09ae\u09c1 \u0986\u09b2\u09be\u0987\u0995\u09c1\u09ae",
    "\u0993\u09af\u09bc\u09be\u09b2\u09be\u0987\u0995\u09c1\u09ae \u09b8\u09be\u09b2\u09be\u09ae", "\u09a7\u09a8\u09cd\u09af\u09ac\u09be\u09a6 \u0985\u09a8\u09c7\u0995", "\u0995\u09c7\u09ae\u09a8 \u0986\u099b\u09c7\u09a8", "\u0995\u09c7\u09ae\u09a8 \u0986\u099b\u09cb", "\u09ad\u09be\u09b2\u09cb \u0986\u099b\u09bf", "\u09ad\u09be\u09b2\u09cb \u0986\u099b\u09c7\u09a8",
    "good morning everyone", "good evening everyone", "good morning all", "good evening all", "good afternoon all",
    "hello everyone", "hi everyone",
}

_WORD_RE = re.compile(r"[^\w\u0980-\u09FF]+", re.UNICODE)


def _normalize(text: str) -> str:
    """Lowercase and collapse punctuation/whitespace (keeps Bangla letters)."""
    return _WORD_RE.sub(" ", text).strip().lower()


def is_noise(text: str | None) -> bool:
    """Return True when the message is unambiguously conversational noise.

    Conservative: only obvious cases are filtered. A message that is even
    plausibly a problem report is returned as NOT noise so the AI can judge it.
    """
    if text is None:
        return True
    stripped = text.strip()
    if not stripped:
        return True
    # Emoji / symbol-only messages carry no reportable content.
    if not any(ch.isalnum() for ch in stripped):
        return True

    normalized = _normalize(stripped)
    if not normalized:
        return True
    tokens = normalized.split()

    if len(tokens) == 1:
        return tokens[0] in _SINGLE_WORD_NOISE
    if len(tokens) <= 6:
        joined = " ".join(tokens)
        return joined in _PHRASE_NOISE
    return False