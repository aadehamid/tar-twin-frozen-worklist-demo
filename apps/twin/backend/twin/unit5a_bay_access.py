"""Verify one requested asset from a pinned PPC bay issue. No CAD runtime."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from .unit5a_access import delivered, instant


def require_bay_access(study: dict, history: dict, principal: str, role: str, cutoff: datetime) -> None:
    """Use the grant history from the pinned source and an independent bay receipt."""
    stamp = study["published_at_utc"]
    schedule = delivered(history, principal, role, "schedule", cutoff)
    bay = delivered({**history, "deliveries": study.get("deliveries")}, principal, role, "bay", cutoff)
    if role not in study["allowed_roles"] or stamp not in schedule or stamp not in bay:
        raise PermissionError("The schedule and bay must both have been delivered")


def _verified(path: Path, digest: str) -> bytes:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("PPC bay issue does not match the expected release")
    return raw


def read_bay(
    directory: Path, asset: str, *, expected_sha256: str, source: Path, master: Path,
    principal: str, role: str, cutoff: datetime,
) -> tuple[dict, bytes]:
    """The host authenticates the principal and supplies a trusted, external manifest pin."""
    if asset not in ("bay.svg", "bay.glb"):
        raise ValueError("Unknown bay asset")
    doc = json.loads(_verified(directory / "manifest.json", expected_sha256))
    base = json.loads(_verified(source / "bundle_manifest.json", doc["source_manifest_sha256"]))
    require_bay_access(doc, base["access_history"], principal, role, cutoff)
    _verified(master, doc["master_sha256"])
    schedule_path = "schedule/unit5a-p6-baseline.json"
    entry, = (item for item in base["files"] if item["path"] == schedule_path)
    plan = json.loads(_verified(source / schedule_path, entry["sha256"]))
    review, = (row for row in plan["shift_reviews"] if row["record_id"] == doc["shift_review_id"])
    if (plan["evidence_revision"] != doc["evidence_revision"]
            or plan["baseline_id"] != doc["baseline_id"]
            or review["baseline_id"] != doc["baseline_id"] or review["event_id"] != doc["event_id"]
            or review["published_at_utc"] != doc["published_at_utc"]
            or plan["published_at_utc"] != doc["published_at_utc"]
            or instant(review["effective_at_utc"]) > cutoff
            or role not in plan["allowed_roles"] or role not in review["allowed_roles"]):
        raise PermissionError("The matching shift review is unavailable")
    public = {key: doc[key] for key in (
        "id", "provenance", "purpose", "event_id", "baseline_id", "shift_review_id", "published_at_utc",
        "sheet", "frame", "assets", "route_geometry", "clearance",
    )}
    return public, _verified(directory / asset, doc["sha256"][asset])
