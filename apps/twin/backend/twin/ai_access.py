"""Pure access decision table for live external AI endpoints."""

from __future__ import annotations

from typing import Literal

LiveAiAccess = Literal["available", "sign_in", "off"]


def live_ai_access(
    *,
    configured: bool,
    exercise_allows_ai: bool,
    open_access: bool,
    is_admin: bool,
) -> LiveAiAccess:
    """Decide whether a caller may trigger live external AI calls.

    Returns "off" when live AI is unconfigured or disabled for the exercise,
    "sign_in" for non-admin guests in open-demo mode, and "available" for
    admins in open-demo mode or any signed-in member in private exercises.
    """
    if not configured or not exercise_allows_ai:
        return "off"
    if open_access and not is_admin:
        return "sign_in"
    return "available"
