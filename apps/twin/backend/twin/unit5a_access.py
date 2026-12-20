"""PPC Unit 5A replay policy. The same module runs in the offline consumer.

One issuer, context and immutable release per manifest. A publication is a
role's complete set of rows in a dataset at one publication instant. A
delivery applies only to that batch. No row can imply its own delivery.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

REVISION = "U5A-REVIEW-01"
ERP_SECTIONS = ("substitutions", "shadow_work_orders", "historical_actuals_2025", "review_records")
SCHEDULE_SECTIONS = ("activities", "logistics_objects", "permits", "shift_reviews")
CONTEXT = {
    "release": REVISION, "scope": "SITE-REF-A/5A", "channel": "unit5a-observable",
    "branch": "baseline", "purpose": "turnaround-planning", "label": "synthetic-unit5a",
}

_STRICT_UTC_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:[.,][0-9]{1,6})?)?"
    r"(?:Z|[+-][0-9]{2}:?[0-5][0-9])"
)


def instant(raw: str) -> datetime:
    """Parse a timezone-aware ISO-8601 timestamp with at most microsecond precision (stdlib-only for offline use)."""
    if not isinstance(raw, str) or not _STRICT_UTC_RE.fullmatch(raw.strip()):
        raise ValueError("Expected a timezone-aware timestamp with at most six fractional digits")
    try:
        return datetime.fromisoformat(raw.strip().replace("Z", "+00:00")).astimezone(timezone.utc)
    except OverflowError as exc:
        raise ValueError("Timestamp outside UTC range") from exc


def _authorized(history: Any, role: str, cutoff: datetime) -> bool:
    if not isinstance(history, list):
        return False
    allowed = False
    for grant in history:
        if not isinstance(grant, dict) or grant.keys() != {
            "role", "recorded_at_utc", "start_utc", "end_utc", "effect",
        }:
            return False
        if grant["role"] != role or instant(grant["recorded_at_utc"]) > cutoff:
            continue
        end = grant["end_utc"]
        if instant(grant["start_utc"]) > cutoff or (end is not None and cutoff >= instant(end)):
            continue
        if grant["effect"] != "allow":
            return False
        allowed = True
    return allowed


def receipt_id(dataset: str, published: str, role: str) -> str:
    return f'{CONTEXT["release"]}/{dataset}/{published}/{role}'


def delivered(history: dict, principal: str, role: str, dataset: str, cutoff: datetime) -> frozenset[str]:
    """Return exact eligible publication keys. Missing authority fails the whole query."""
    try:
        valid = history.get("context") == CONTEXT and _authorized(
            history["grants"].get(principal), role, cutoff,
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        valid = False
    deliveries = history.get("deliveries") if valid else None
    batches = deliveries.get(dataset) if isinstance(deliveries, dict) else None
    if not isinstance(batches, dict):
        raise PermissionError("Unit 5A access unavailable")
    issued = set()
    for published, batch in batches.items():
        try:
            receipt = batch["receipts"][role]
            if (receipt["receipt_id"] == receipt_id(dataset, published, role)
                    and instant(batch["source_recorded_at_utc"]) <= instant(published)
                    <= instant(receipt["available_at_utc"]) <= cutoff):
                issued.add(published)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return frozenset(issued)
