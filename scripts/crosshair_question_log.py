"""CrossHair contracts for pure Question Log escaping, mode, and redaction helpers."""

from twin.question_log import (
    ALLOWED_MODES,
    ALLOWED_ROUTES,
    BLOCKED_PLACEHOLDER,
    BLOCKED_REASON,
    escape_cypher_string,
    normalize_mode,
    normalize_route,
    redact_question_and_reason,
)

_ESCAPE_ALPHABET = (chr(0), chr(10), chr(13), chr(9), "'", '"', "\\", "a")


def _quotes_are_escaped(text: str) -> bool:
    """Return True iff every single quote is preceded by an odd number of backslashes."""
    backslashes = 0
    for ch in text:
        if ch == "\\":
            backslashes += 1
        elif ch == "'":
            if backslashes % 2 != 1:
                return False
            backslashes = 0
        else:
            backslashes = 0
    return backslashes % 2 == 0


def check_escape_cypher_string(value: str) -> str:
    """Escaped Cypher literal body never holds raw control chars or unescaped quotes.

    pre: len(value) <= 2 and all(ch in _ESCAPE_ALPHABET for ch in value)
    post: chr(0) not in __return__
    post: chr(10) not in __return__
    post: chr(13) not in __return__
    post: chr(9) not in __return__
    post: _quotes_are_escaped(__return__)
    """
    return escape_cypher_string(value)


def check_normalize_mode(mode: str) -> str:
    """Mode normalization always emits an allowed mode and never emits 'declined'.

    pre: mode in ('live', 'cached', 'local', 'fallback', 'clarified', 'refused', 'declined', 'DECLINED', ' clarified ', 'blocked', 'rejected', 'error', 'unsupported', 'denied', 'clarify', 'external_ai', 'local_deterministic', 'other', '')
    post: __return__ in ALLOWED_MODES
    post: __return__ != 'declined'
    post: (mode.strip().lower() != 'declined') or (__return__ == 'refused')
    """
    return normalize_mode(mode)


def check_normalize_route(route: str) -> str:
    """Route normalization always emits an allowed route.

    pre: route in ('table', 'cypher', 'tool', 'topic', 'graph_query', ' TABLE ', 'other', '')
    post: __return__ in ALLOWED_ROUTES
    """
    return normalize_route(route)


def check_redact_question_and_reason(
    question_text: str,
    rejected_reason: str,
    question_is_synthetic: bool,
    reason_is_synthetic: bool,
) -> tuple[str, str | None]:
    """Blocked inputs always redact both question text and rejection reason.

    pre: len(question_text) <= 24 and len(rejected_reason) <= 24
    post: question_is_synthetic or (__return__[0] == BLOCKED_PLACEHOLDER and __return__[1] == BLOCKED_REASON)
    post: (not question_is_synthetic) or reason_is_synthetic or (__return__[1] == BLOCKED_REASON)
    post: (not question_is_synthetic) or (__return__[0] == question_text)
    """
    return redact_question_and_reason(
        question_text,
        rejected_reason,
        question_is_synthetic=question_is_synthetic,
        reason_is_synthetic=reason_is_synthetic,
    )
