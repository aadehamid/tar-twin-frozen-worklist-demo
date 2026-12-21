"""CrossHair contracts for pure Question Log mode, route, and redaction helpers.

Expected vocabularies and placeholder strings are stated independently of
twin.question_log so seeded mutations cannot pass by drifting with production.
Finite input domains use module-level tuples indexed by bounded integers so
CrossHair explores every case rather than aborting while guessing strings.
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

_MODE_INPUTS = (
    "live",
    "cached",
    "local",
    "fallback",
    "clarified",
    "refused",
    "declined",
    "DECLINED",
    " clarified ",
    "blocked",
    "rejected",
    "error",
    "unsupported",
    "denied",
    "clarify",
    "external_ai",
    "local_deterministic",
    "other",
    "",
)
_ROUTE_INPUTS = ("table", "cypher", "tool", "topic", "graph_query", " TABLE ", "other", "")
_PLANNING_TOKENS = ("", "live", "cached", "local", "fallback", "clarified", "refused", "other")
_METADATA_VALUES = ("", " ", "\t\n", "a", " a ", "EX-DEMO", "ExxonMobil")
_METADATA_DEFAULTS = ("", "EX-DEMO", "plot")


def check_normalize_mode(mode_idx: int) -> str:
    """Mode normalization always emits an allowed mode and never emits 'declined'.

    pre: 0 <= mode_idx < len(_MODE_INPUTS)
    post: __return__ in _EXPECTED_MODES
    post: __return__ != 'declined'
    post: (_MODE_INPUTS[mode_idx].strip().lower() != 'declined') or (__return__ == 'refused')
    """
    return normalize_mode(_MODE_INPUTS[mode_idx])


def check_normalize_route(route_idx: int) -> str:
    """Route normalization always emits an allowed route.

    pre: 0 <= route_idx < len(_ROUTE_INPUTS)
    post: __return__ in _EXPECTED_ROUTES
    """
    return normalize_route(_ROUTE_INPUTS[route_idx])


def check_classify_planning_mode(
    explanation_idx: int,
    decision_idx: int,
    has_facts: bool,
    has_tables: bool,
    has_clarifications: bool,
) -> str:
    """Empty answers without clarifications are always classified as refused.

    pre: 0 <= explanation_idx < len(_PLANNING_TOKENS) and 0 <= decision_idx < len(_PLANNING_TOKENS)
    post: __return__ in _EXPECTED_MODES
    post: __return__ != 'declined'
    post: (has_facts or has_tables or has_clarifications) or (__return__ == 'refused')
    post: (_PLANNING_TOKENS[explanation_idx] != 'refused') or (__return__ == 'refused')
    post: (not has_clarifications or _PLANNING_TOKENS[explanation_idx] == 'refused') or (__return__ == 'clarified')
    """
    return classify_planning_mode(
        explanation=_PLANNING_TOKENS[explanation_idx] or None,
        decision=_PLANNING_TOKENS[decision_idx] or None,
        has_facts=has_facts,
        has_tables=has_tables,
        has_clarifications=has_clarifications,
    )


def check_redact_metadata_field(value_idx: int, is_synthetic: bool, default_idx: int) -> str | None:
    """Non-empty unsafe metadata strings always collapse to the blocked placeholder.

    pre: 0 <= value_idx < len(_METADATA_VALUES) and 0 <= default_idx < len(_METADATA_DEFAULTS)
    post: is_synthetic or (not _METADATA_VALUES[value_idx].strip()) or (__return__ == _EXPECTED_BLOCKED_PLACEHOLDER)
    post: (not is_synthetic) or (not _METADATA_VALUES[value_idx].strip()) or (__return__ == _METADATA_VALUES[value_idx].strip())
    post: bool(_METADATA_VALUES[value_idx].strip()) or (__return__ == _METADATA_DEFAULTS[default_idx])
    """
    return redact_metadata_field(
        _METADATA_VALUES[value_idx],
        is_synthetic=is_synthetic,
        default=_METADATA_DEFAULTS[default_idx],
    )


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
