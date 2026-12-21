"""CrossHair contracts verifying live_ai_access exhaustively across all 16 boolean inputs."""

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1] / "apps" / "twin" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from twin.ai_access import live_ai_access  # noqa: E402


def check_live_ai_access(
    configured: bool,
    exercise_allows_ai: bool,
    open_access: bool,
    is_admin: bool,
) -> str:
    """Verify the full 16-row decision table for live AI access.

    post: (not configured or not exercise_allows_ai) == (__return__ == "off")
    post: (configured and exercise_allows_ai and open_access and not is_admin) == (__return__ == "sign_in")
    post: (configured and exercise_allows_ai and (not open_access or is_admin)) == (__return__ == "available")
    post: __return__ in ("available", "sign_in", "off")
    """
    return live_ai_access(
        configured=configured,
        exercise_allows_ai=exercise_allows_ai,
        open_access=open_access,
        is_admin=is_admin,
    )
