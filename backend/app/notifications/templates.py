"""Predefined, multilingual outbound message templates.

These are short static strings selected by the extraction language - no AI
call is made to generate them, keeping prompt/token costs flat. Bangla text is
stored as Unicode escape sequences so the source file stays pure ASCII.
"""

ACK_TEMPLATES = {
    "bn": (
        "\u0986\u09aa\u09a8\u09be\u09b0\u0020\u09b8\u09ae\u09b8\u09cd\u09af\u09be\u09b0\u0020"
        "\u09b0\u09bf\u09aa\u09cb\u09b0\u09cd\u099f\u099f\u09bf\u0020\u0986\u09ae\u09b0\u09be\u0020"
        "\u09aa\u09c7\u09af\u09bc\u09c7\u099b\u09bf\u0020\u098f\u09ac\u0982\u0020\u09b0\u09c7\u0995\u09b0\u09cd\u09a1\u0020"
        "\u0995\u09b0\u09c7\u099b\u09bf\u0964\u0020\u09b8\u09ae\u09be\u09a7\u09be\u09a8\u09c7\u09b0\u0020"
        "\u0985\u0997\u09cd\u09b0\u0997\u09a4\u09bf\u0020\u099c\u09be\u09a8\u09be\u09a8\u09cb\u0020\u09b9\u09ac\u09c7\u0964"
    ),
    "banglish": "Apnar problem report peyechi ebong record kora hoyeche. Update hole janano hobe.",
    "en": "We've received and recorded your problem report. We'll notify you when there is an update.",
}

RESOLUTION_TEMPLATES = {
    "bn": (
        "\u0986\u09aa\u09a8\u09be\u09b0\u0020\u09b0\u09bf\u09aa\u09cb\u09b0\u09cd\u099f\u0020\u0995\u09b0\u09be\u0020"
        "\u09b8\u09ae\u09b8\u09cd\u09af\u09be\u099f\u09bf\u0020\u09b8\u09ae\u09be\u09a7\u09be\u09a8\u0020\u0995\u09b0\u09be\u0020"
        "\u09b9\u09af\u09bc\u09c7\u099b\u09c7\u0020\u09ac\u09b2\u09c7\u0020\u099a\u09bf\u09b9\u09cd\u09a8\u09bf\u09a4\u0020"
        "\u0995\u09b0\u09be\u0020\u09b9\u09af\u09bc\u09c7\u099b\u09c7\u0964\u0020\u09b8\u09ae\u09b8\u09cd\u09af\u09be\u0020"
        "\u098f\u0996\u09a8\u0993\u0020\u09a5\u09be\u0995\u09b2\u09c7\u0020\u0986\u09ae\u09be\u09a6\u09c7\u09b0\u0020"
        "\u099c\u09be\u09a8\u09be\u09a8\u0964"
    ),
    "banglish": (
        "Apnar report kora problem ti resolved mark kora hoyeche. "
        "Problem ti ekhono thakle amader janaben."
    ),
    "en": "The reported issue has been marked as resolved. Please let us know if the problem still persists.",
}

FOLLOWUP_TEMPLATES = {
    "location": {
        "bn": (
            "\u0986\u09aa\u09a8\u09be\u09b0\u0020\u09b0\u09bf\u09aa\u09cb\u09b0\u09cd\u099f\u099f\u09bf\u0020"
            "\u0986\u09ae\u09b0\u09be\u0020\u09aa\u09c7\u09af\u09bc\u09c7\u099b\u09bf\u0964\u0020\u09b8\u09ae\u09b8\u09cd\u09af\u09be\u099f\u09bf\u09b0\u0020"
            "\u09b8\u09a0\u09bf\u0995\u0020location\u0020\u099c\u09be\u09a8\u09be\u09ac\u09c7\u09a8\u003f"
        ),
        "banglish": "Apnar report ta peyechi. Problem tar sothik location janaben?",
        "en": "We received your report. Could you tell us the exact location of the problem?",
    },
    "details": {
        "bn": (
            "\u0986\u09aa\u09a8\u09be\u09b0\u0020\u09b0\u09bf\u09aa\u09cb\u09b0\u09cd\u099f\u099f\u09bf\u0020"
            "\u0986\u09ae\u09b0\u09be\u0020\u09aa\u09c7\u09af\u09bc\u09c7\u099b\u09bf\u0964\u0020\u09b8\u09ae\u09b8\u09cd\u09af\u09be\u099f\u09bf\u0020"
            "\u09a8\u09bf\u09af\u09bc\u09c7\u0020\u0986\u09b0\u0993\u0020\u0995\u09bf\u099b\u09c1\u0020\u099c\u09be\u09a8\u09be\u09b2\u09c7\u0020"
            "\u09b8\u09ae\u09be\u09a7\u09be\u09a8\u0020\u0995\u09b0\u09a4\u09c7\u0020\u09b8\u09c1\u09ac\u09bf\u09a7\u09be\u0020\u09b9\u09ac\u09c7\u0964"
        ),
        "banglish": "Apnar report ta peyechi. Problem ti niye aro kichu janale somadhan korte subidha hobe.",
        "en": "We received your report. A few more details would help us resolve it faster.",
    },
}

ISSUE_REF_LABELS = {
    "bn": "\u09b8\u09ae\u09b8\u09cd\u09af\u09be",  # "Somossa" (issue)
    "banglish": "Issue",
    "en": "Issue",
}


def language_key(language: str | None) -> str:
    """Map an extraction language code to a template key.

    ``bn`` -> Bangla, ``en-bn``/``bn-en``/``banglish`` -> Banglish, anything
    else (including ``en`` and unknown values) -> English.
    """
    if not language:
        return "en"
    normalized = language.strip().lower()
    if normalized in {"bn", "bangla", "bengali"}:
        return "bn"
    if "-" in normalized or normalized in {"banglish"}:
        return "banglish"
    return "en"


def _with_issue_ref(template: str, key: str, issue_ref: str | None) -> str:
    if not issue_ref:
        return template
    return f"{template}\n{ISSUE_REF_LABELS[key]}: {issue_ref}"


def acknowledgement_text(language: str | None, issue_ref: str | None = None) -> str:
    """Return the acknowledgement template for a report language."""
    key = language_key(language)
    return _with_issue_ref(ACK_TEMPLATES[key], key, issue_ref)


def resolution_text(language: str | None, issue_ref: str | None = None) -> str:
    """Return the resolution-notification template for a report language."""
    key = language_key(language)
    return _with_issue_ref(RESOLUTION_TEMPLATES[key], key, issue_ref)


def followup_text(language: str | None, missing_information: str | None = None) -> str:
    """Return an automated follow-up question asking for missing details.

    Uses a fixed short template (never an AI call). When the missing
    information mentions location, the location-specific question is used;
    otherwise a generic request for more details.
    """
    key = language_key(language)
    topic = "details"
    if missing_information and "location" in missing_information.strip().lower():
        topic = "location"
    return FOLLOWUP_TEMPLATES[topic][key]