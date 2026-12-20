"""Verify PPC's planning network, the exact source files and three publication receipts."""

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from .unit5a_access import delivered
from .unit5a_cpm import _reproduce, capacity_gaps, projection, trial_input_digest, trial_inputs

SOURCE_SHA256 = "d70af85c778bf8abba2f51b7c24142bec1425535a77472338b44dcda52d8ae51"
ISSUED_SHA256 = "aa78c2508db1545fe00763a0f69abe2e3cfee2bcbf0ae0126e993930b11fbd0f"


def require_network_access(doc: dict, history: dict, principal: str, role: str, cutoff: datetime) -> None:
    issues = {**history, "deliveries": doc.get("deliveries")}
    if (role not in doc["allowed_roles"]
            or doc["published_at_utc"] not in delivered(issues, principal, role, "network", cutoff)
            or doc["schedule_at_utc"] not in delivered(history, principal, role, "schedule", cutoff)
            or doc["people_at_utc"] not in delivered(history, principal, role, "people", cutoff)):
        raise PermissionError("Network, schedule and people receipts are required")


def _require(valid, reason):
    if not valid:
        raise ValueError(f"Invalid Unit 5A network: {reason}")


def check_plan(doc: dict, plan: dict, people: dict) -> list[dict]:
    """Prove both schedules, including shift parity, assignments and inherited constraints."""
    _require(doc["id"] == "U5A-NET-01" and doc["trial_input_sha256"] == trial_input_digest(plan)
             and doc["source_manifest_sha256"] == SOURCE_SHA256 and doc["baseline_id"] == plan["baseline_id"]
             and doc["event_id"] == plan["event_id"]
             and doc["evidence_revision"] == plan["evidence_revision"]
             and doc["published_at_utc"] == doc["schedule_at_utc"] == plan["published_at_utc"]
             and doc["people_at_utc"] == people["published_at_utc"] <= plan["published_at_utc"], "source issue")
    _require(doc["owner_role"] == "Lead Scheduler" and any(r["role"] == "Lead Scheduler" for r in people["authorities"])
             and doc["release_authority"] is None, "planning authority")
    _require(doc["start_activity"] == "ACT-5A-010" and doc["handback_activity"] == "ACT-5A-260"
             and doc["classification"] == "SCENARIO_ASSUMPTION" and doc["provenance"] == "SYNTHETIC",
             "purpose and endpoints")
    _require(doc["calendar_steps"] == {c["calendar_id"]: 2 // c["shifts_per_day"] for c in plan["calendars"]},
             "calendars")
    review, = plan["shift_reviews"]
    resources = {r["object_id"]: r for r in plan["logistics_objects"]}
    rows = {a["activity_id"]: a for a in plan["activities"]}
    _require(set(rows) == {t["activity_id"] for t in doc["tasks"]}, "activity coverage")
    permits = {p["permit_id"]: p for p in plan["permits"]}
    _require(permits.keys() == doc["permit_checks"].keys(), "permit list")
    for key, checks in doc["permit_checks"].items():
        permit = permits[key]
        origin = permit["activity_id"]
        _require(origin in checks and set(checks) <= rows.keys() and len(checks) == len(set(checks)),
                 "permit activities")
        if permit["permit_type"] == "loto_isolation":
            tags = set(rows[origin]["equipment_tags"])
            expected = {k for k, row in rows.items() if tags.intersection(row["equipment_tags"])
                        and row["current_start_shift"] >= permit["start_shift"]
                        and row["current_finish_shift"] <= permit["end_shift"]}
            _require(set(checks) == expected, "isolation review through blind removal")
        else:
            _require(checks == [origin], "permit activity")
    crews = set()
    for task in doc["tasks"]:
        row = rows[task["activity_id"]]
        _require(type(task["not_before_shift"]) is int and task["not_before_shift"] >= 1
                 and (task["not_before_shift"] == 1 or task.get("constraint")), "start constraint")
        _require(task["calendar_id"] == (review["activity_calendar_id"] if row["activity_id"] == review["activity_id"]
                                         else plan["calendar_id"]), "activity calendar")
        _require(all(r in resources and row["area"] in resources[r]["affected_areas"] for r in task["resources"]),
                 "resource area")
        totals = {"day": 0, "night": 0}
        for a in task["assignments"]:
            _require(a["crew_id"] not in crews and a["rotation"] in totals and type(a["people"]) is int
                     and a["people"] > 0 and a["trade"] == row["primary_craft"]
                     and a["trade"] in people["craft_daily_caps"], "crew identity, role or size")
            crews.add(a["crew_id"])
            totals[a["rotation"]] += a["people"]
        n = row["headcount_per_shift"]
        _require(totals == {"day": 0 if task["calendar_id"] == review["activity_calendar_id"] else n, "night": n}, "shift coverage")
        rule = task.get("reduced_coverage")
        if rule:
            _require(rule["crews_per_shift"] * rule["people_per_crew"] == n
                     and all(a["people"] == rule["people_per_crew"] for a in task["assignments"]),
                     "productivity basis")

    for link in doc["links"]:
        threshold = link.get("required_person_shifts")
        if threshold is not None:
            _require(link["kind"] == "SS" and type(threshold) is int and threshold > 0, "partial handoff")
    _require(doc["daily_limits"] == people["craft_daily_caps"], "trade limits")
    current = _reproduce(doc, plan, "current")
    initial = _reproduce(doc, plan, "baseline")
    for windows in (initial, current):
        _require(list(windows[review["activity_id"]].load) == review["active_shifts"], "night schedule")
        for task in doc["tasks"]:
            slot = windows[task["activity_id"]]
            for resource in task["resources"]:
                r = resources[resource]
                _require(r["active_start_shift"] <= slot.first <= slot.last <= r["active_end_shift"], "resource dates")
    return capacity_gaps(current, plan["activities"], people["craft_daily_caps"], plan["total_shifts"])


def validate(doc: dict, plan: dict, people: dict) -> None:
    _require(doc["coverage_gaps"] == check_plan(doc, plan, people), "unfilled person-shifts")




def _verified(path: Path, pin: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing PPC issue or unexpected file type")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError("Unexpected PPC planning issue")
    return raw


def read_offline_network(path: Path, *, expected_sha256: str, source: Path, role: str, cutoff: datetime) -> dict:
    """Local replay only. The host fixes the role, and the sealed manifest selects the replay principal."""
    return _read_verified(path, expected_sha256=expected_sha256, source=source, role=role, cutoff=cutoff)


def read_offline_trial(path: Path, *, source: Path, cutoff: datetime) -> tuple[dict, dict]:
    """Use the sealed offline Planner identity. Never use this route for a server session."""
    return _read_inputs(path, expected_sha256=ISSUED_SHA256, source=source, role="Planner", cutoff=cutoff)


def _read_verified(path: Path, *, expected_sha256: str, source: Path, role: str,
                   cutoff: datetime, session: tuple[str, dict] | None = None) -> dict:
    network, _ = _read_inputs(path, expected_sha256=expected_sha256, source=source,
                              role=role, cutoff=cutoff, session=session)
    return network


def _read_inputs(path: Path, *, expected_sha256: str, source: Path, role: str,
                 cutoff: datetime, session: tuple[str, dict] | None = None) -> tuple[dict, dict]:
    """Require the consumer pin and the publisher's independent release catalog.

    The portable reader checks all four files against a fixed manifest. This
    authenticates the exact grant and receipt history without importing any
    producer fixtures, private markers or solver dependencies into a consumer.
    """
    if expected_sha256 != ISSUED_SHA256 or source.is_symlink():
        raise ValueError("The consumer must select an issued PPC network")
    doc = json.loads(_verified(path, expected_sha256))
    manifest = json.loads(_verified(source / "bundle_manifest.json", SOURCE_SHA256))
    history = manifest["access_history"]
    if session is None:
        principal = history["offline_principals"].get(role)
        if not principal:
            raise PermissionError("No such offline replay role")
    else:
        principal, history = session
    require_network_access(doc, history, principal, role, cutoff)
    pins = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    inventory = {f.relative_to(source).as_posix() for f in source.rglob("*") if f.is_symlink() or not f.is_dir()}
    if inventory != {*pins, "bundle_manifest.json"}:
        raise ValueError("The sealed source must contain exactly the issued files")
    # Hash every slice. Parse only the two for which the caller has receipts.
    schedule = "schedule/unit5a-p6-baseline.json"
    people = "people/unit5a-epg-roles.json"
    docs = {}
    for name, pin in pins.items():
        raw = _verified(source / name, pin)
        if name in (schedule, people):
            docs[name] = json.loads(raw)
    plan, trades = docs[schedule], docs[people]
    if (role not in trades["allowed_roles"] or role not in plan["allowed_roles"]
            or any(role not in row["allowed_roles"] for k in
                   ("activities", "permits", "logistics_objects", "shift_reviews") for row in plan[k])):
        raise PermissionError("The complete matching plan is unavailable")
    validate(doc, plan, trades)
    return projection(doc), trial_inputs(plan)
