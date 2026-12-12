"""Keep the Twin and IMPACT Web on one synthetic text policy."""
from __future__ import annotations

import sys
from pathlib import Path
from unicodedata import normalize

REPO_ROOT = Path(__file__).resolve().parents[4]


class UnsafeModelInput(Exception):
    """The question failed validation or the filter was unavailable."""


def load_synthetic_filter(repo_root: Path = REPO_ROOT):
    """Share the stdlib-only policy with the offline bundle verifier and Twin image."""
    backend = repo_root / "apps" / "impactweb" / "backend"
    expected = (backend / "impactweb/filter.py").resolve(strict=True)
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from impactweb import filter as policy

    if Path(policy.__file__).resolve() != expected:
        raise ImportError("Expected the repository's IMPACT Web synthetic text filter")
    return policy.assert_synthetic_text


def can_send_to_model(*texts: str) -> bool:
    """Any filter failure must stop transmission without exposing the rejected input."""
    try:
        check = load_synthetic_filter()
        check(*texts, *(normalize("NFKC", text) for text in texts))
    except Exception:  # noqa: BLE001 - Includes missing or unreadable policy files.
        return False
    return True


def require_synthetic_input(*texts: str) -> None:
    if not can_send_to_model(*texts):
        raise UnsafeModelInput
