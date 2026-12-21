"""CrossHair contracts for pure Question Log mode, route, and redaction helpers.

Expected vocabularies and placeholder strings are stated independently of
twin.question_log so seeded mutations cannot pass by drifting with production.
"""

from twin.question_log import (
    classify_planning_mode,
    normalize_mode,
    normalize_route,
    redact_metadata_field,
    redact_question_and_reason,
)

_EXPECTED_MODES = frozenset({"live", "cached", "local", "fallback", "clarified", "refused"})
_EXPECTED_ROUTES = frozenset({"table", "cypher", "tool", "topic", "graph_query"})
_EXPECTED_BLOCKED_PLACEHOLDER = "[blocked: non-synthetic input]"
_EXPECTED_BLOCKED_REASON = "non-synthetic input"


def check_normalize_mode(mode: str) -> str:
    """Mode normalization always emits an allowed mode and never emits 'declined'.

    pre: mode in ('live', 'cached', 'local', 'fallback', 'clarified', 'refused', 'declined', 'DECLINED', ' clarified ', 'blocked', 'rejected', 'error', 'unsupported', 'denied', 'clarify', 'external_ai', 'local_deterministic', 'other', '')
    post: __return__ in _EXPECTED_MODES
    post: __return__ != 'declined'
    post: (mode.strip().lower() != 'declined') or (__return__ == 'refused')
    """
    return normalize_mode(mode)


def check_normalize_route(route: str) -> str:
    """Route normalization always emits an allowed route.

    pre: route in ('table', 'cypher', 'tool', 'topic', 'graph_query', ' TABLE ', 'other', '')
    post: __return__ in _EXPECTED_ROUTES
    """
    return normalize_route(route)


def check_classify_planning_mode(
    explanation: str,
    decision: str,
    has_facts: bool,
    has_tables: bool,
    has_clarifications: bool,
) -> str:
    """Empty answers without clarifications are always classified as refused.

    pre: explanation in ('', 'live', 'cached', 'local', 'fallback', 'clarified', 'refused', 'other') and decision in ('', 'live', 'cached', 'local', 'fallback', 'refused', 'other')
    post: __return__ in _EXPECTED_MODES
    post: __return__ != 'declined'
    post: (has_facts or has_tables or has_clarifications) or (__return__ == 'refused')
    post: (explanation != 'refused') or (__return__ == 'refused')
    post: (not has_clarifications or explanation == 'refused') or (__return__ == 'clarified')
    """
    return classify_planning_mode(
        explanation=explanation or None,
        decision=decision or None,
        has_facts=has_facts,
        has_tables=has_tables,
        has_clarifications=has_clarifications,
    )


def check_redact_metadata_field(value: str, is_synthetic: bool, default: str) -> str | None:
    """Non-empty unsafe metadata strings always collapse to the blocked placeholder.

    pre: value in ('', ' ', '\t\n', 'a', ' a ', 'EX-DEMO', 'ExxonMobil') and default in ('', 'EX-DEMO', 'plot')
    post: is_synthetic or (not value.strip()) or (__return__ == _EXPECTED_BLOCKED_PLACEHOLDER)
    post: (not is_synthetic) or (not value.strip()) or (__return__ == value.strip())
    post: bool(value.strip()) or (__return__ == default)
    """
    return redact_metadata_field(value, is_synthetic=is_synthetic, default=default)


def check_redact_question_and_reason(
    question_text: str,
    rejected_reason: str,
    question_is_synthetic: bool,
    reason_is_synthetic: bool,
) -> tuple[str, str | None]:
    """Blocked inputs always redact both question text and rejection reason.

    pre: len(question_text) <= 24 and len(rejected_reason) <= 24
    post: question_is_synthetic or (__return__[0] == _EXPECTED_BLOCKED_PLACEHOLDER and __return__[1] == _EXPECTED_BLOCKED_REASON)
    post: (not question_is_synthetic) or reason_is_synthetic or (__return__[1] == _EXPECTED_BLOCKED_REASON)
    post: (not question_is_synthetic) or (__return__[0] == question_text)
    """
    return redact_question_and_reason(
        question_text,
        rejected_reason,
        question_is_synthetic=question_is_synthetic,
        reason_is_synthetic=reason_is_synthetic,
    )
