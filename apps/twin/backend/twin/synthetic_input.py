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


def require_synthetic_input(*texts: str) -> None:
    """Check typed fields before a model lookup. Do not return rejected text or filter errors."""
    try:
        check = load_synthetic_filter()
        # The canonical equipment tag patterns use uppercase, while people can type either case.
        check(*texts, *(normalize("NFKC", text).upper() for text in texts))
    except Exception:  # noqa: BLE001 - Any filter failure must block transmission without echoing input.
        raise UnsafeModelInput from None
