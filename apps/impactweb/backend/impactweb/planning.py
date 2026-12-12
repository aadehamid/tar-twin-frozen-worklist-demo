"""Interactive planning mode helpers: clock steps, fixtures, library injects, and facilitator checks."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from sqlmodel import Session, select

from impactweb.models import Exercise, ExerciseMembership, TurnaroundEvent, UserAccount, WorkRequest

CLOCK_STEPS: tuple[str, ...] = (
    "candidate_list",
    "fit_to_frame",
    "challenge",
    "drb",
    "freeze",
    "t_minus_9",
    "t_minus_6",
    "t_minus_3",
    "t_minus_1",
    "closed",
)

CLOCK_INDEX: dict[str, int] = {step: idx for idx, step in enumerate(CLOCK_STEPS)}
FREEZE_STEP_INDEX: int = CLOCK_INDEX["freeze"]

PRE_FREEZE_EDIT_STEPS: frozenset[str] = frozenset({"candidate_list", "fit_to_frame", "challenge", "drb"})
COMMENT_STEPS: frozenset[str] = frozenset({"challenge", "drb"})
POST_FREEZE_CHANGE_STEPS: frozenset[str] = frozenset({"freeze", "t_minus_9", "t_minus_6", "t_minus_3", "t_minus_1"})

LIBRARY_INJECTS: list[dict[str, Any]] = [
    {
        "inject_id": "INJ-UT-THINNING",
        "title": "UT shows thinning on line 510-P-0412 near E-5101C",
        "description": (
            "On-stream UT thickness scan found localized corrosion on line 510-P-0412 near E-5101C. "
            "Creates a pending mandatory post-freeze change request from the inspection group."
        ),
        "allowed_phases": ["freeze", "t_minus_9", "t_minus_6", "t_minus_3", "t_minus_1"],
        "requires_frozen": True,
        "action_kind": "change_request",
        "source_group": "inspection",
        "driver": "inspection",
        "area": "510-C",
        "equipment_text": "510-P-0412 near E-5101C",
        "category": "Corrosion and thickness inspection",
        "mandatory": True,
        "hours_delta": 260,
        "cost_delta_usd": 61100,
        "schedule_impact_days": 1.0,
        "risk_if_not_done": "Potential loss of containment on hydrotreater feed piping before next turnaround window.",
    },
    {
        "inject_id": "INJ-BUDGET-CUT-10",
        "title": "10% budget cut before DRB",
        "description": "Site leadership lowers the TAR-5A-2028 turnaround budget target by 10% ahead of DRB.",
        "allowed_phases": ["challenge", "drb"],
        "requires_frozen": False,
        "action_kind": "budget_cut",
        "budget_cut_pct": 10,
    },
    {
        "inject_id": "INJ-RESUBMIT-DUP",
        "title": "Source group resubmits duplicate E-5101B work under new wording",
        "description": (
            "Fixed equipment submits a duplicate tube bundle cleaning request for E-5101B phrased as "
            "'middle feed-effluent heat exchanger shell and tube wash'."
        ),
        "allowed_phases": ["candidate_list", "fit_to_frame", "challenge"],
        "requires_frozen": False,
        "action_kind": "work_request",
        "source_group": "fixed_equipment",
        "driver": "reliability",
        "area": "510-C",
        "equipment_text": "middle feed-effluent heat exchanger E5101B",
        "category": "Exchanger bundle work",
        "work_type_label": "BundlePull",
        "ript_score": 16,
        "mandatory": False,
        "estimate_hours_by_craft": {"boilermaker": 140, "pipefitter": 60, "scaffolder": 40},
    },
    {
        "inject_id": "INJ-RETIRED-TAG",
        "title": "Request naming retired tag E-5099",
        "description": "Operations submits a cleaning request that names retired tag E-5099, which must not auto-match.",
        "allowed_phases": ["candidate_list", "fit_to_frame", "challenge"],
        "requires_frozen": False,
        "action_kind": "work_request",
        "source_group": "operations",
        "driver": "operations",
        "area": "510-C",
        "equipment_text": "E-5099 retired product cooler",
        "category": "Exchanger bundle work",
        "work_type_label": "BundlePull",
        "ript_score": 11,
        "mandatory": False,
        "estimate_hours_by_craft": {"boilermaker": 90, "pipefitter": 30},
    },
    {
        "inject_id": "INJ-DEFER-STRIPPER",
        "title": "Operations asks to defer C-5101 stripper tray work",
        "description": (
            "Operations posts a challenge note asking whether C-5101 stripper tray maintenance can be deferred "
            "to reduce critical-path column duration."
        ),
        "allowed_phases": ["challenge", "drb"],
        "requires_frozen": False,
        "action_kind": "comment",
        "target_tag_hint": "C-5101",
        "source_group": "operations",
        "comment_body": (
            "Inject from Operations: request review of deferring C-5101 stripper tray work to shorten column "
            "critical path if integrity inspection confirms acceptable tray margin."
        ),
    },
    {
        "inject_id": "INJ-HOTWORK-CLASH",
        "title": "Hot-work clash prevents shared setup near E-5101B",
        "description": (
            "Two co-located jobs near E-5101B cannot share a setup because one needs hot work while the "
            "adjacent line is open to hydrocarbon. The team must overrule the twin cluster suggestion."
        ),
        "allowed_phases": ["challenge", "drb"],
        "requires_frozen": False,
        "action_kind": "comment",
        "target_tag_hint": "E-5101B",
        "source_group": "operations",
        "comment_body": (
            "Inject safety clash: co-located jobs near E-5101B cannot share a single setup because hot work "
            "conflicts with open hydrocarbon line break; overrule shared-setup bundling here."
        ),
    },
]

LIBRARY_INJECTS_BY_ID: dict[str, dict[str, Any]] = {row["inject_id"]: row for row in LIBRARY_INJECTS}


SSO_DISABLED_PASSWORD_HASH = "!sso-only-disabled"
BOOTSTRAP_FACILITATOR_ID_PREFIX = "usr-fac-"
ACT_AS_ROLES: frozenset[str] = frozenset({"admin_all", "ta_manager", "planner", "source_group", "drb_member", "viewer"})
VALID_SOURCE_GROUPS: frozenset[str] = frozenset(
    {"fixed_equipment", "rotating", "inspection", "operations", "projects", "instrumentation"}
)


def resolve_admin_act_as(
    request: Request | None,
    user: UserAccount,
    *,
    auth_mode: str = "local",
) -> tuple[str | None, str | None]:
    """Return (act_as_role, act_as_source_group) ONLY for verified global admins (TAR Leads).

    Non-admin callers sending X-Act-As-Role or X-Act-As-Source-Group always receive (None, None).
    """
    if request is None or not is_global_facilitator(user, auth_mode=auth_mode):
        return None, None
    raw_role = request.headers.get("X-Act-As-Role", "").strip().lower()
    if raw_role not in ACT_AS_ROLES:
        return None, None
    if raw_role == "source_group":
        raw_sg = request.headers.get("X-Act-As-Source-Group", "").strip().lower()
        return raw_role, (raw_sg if raw_sg in VALID_SOURCE_GROUPS else "fixed_equipment")
    return raw_role, None


def facilitator_email_allowlist() -> set[str]:
    raw = os.environ.get("FACILITATOR_EMAILS", "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_global_facilitator(user: UserAccount, *, auth_mode: str = "local") -> bool:
    email = user.email.strip().lower()
    if auth_mode == "exe":
        return email in facilitator_email_allowlist()
    return bool(user.is_superuser or email in facilitator_email_allowlist())


def is_active_persisted_membership(user: UserAccount, mem: ExerciseMembership, *, auth_mode: str = "local") -> bool:
    """In AUTH_MODE=exe, facilitator privileges are strictly governed by FACILITATOR_EMAILS.

    Per docs/hosting.md, the facilitator console is open only to emails listed in
    FACILITATOR_EMAILS. Persisted facilitator memberships (seeded or manually added) do not
    grant facilitator access in AUTH_MODE=exe once the email is not in FACILITATOR_EMAILS.
    """
    if auth_mode == "exe" and mem.role == "facilitator":
        return user.email.strip().lower() in facilitator_email_allowlist()
    return True


def is_facilitator(
    session: Session,
    user: UserAccount,
    exercise_id: str | None = None,
    *,
    auth_mode: str = "local",
) -> bool:
    if is_global_facilitator(user, auth_mode=auth_mode):
        return True
    if auth_mode == "exe":
        return False
    if exercise_id is not None:
        mem = session.exec(
            select(ExerciseMembership).where(
                ExerciseMembership.exercise_id == exercise_id,
                ExerciseMembership.user_id == user.id,
                ExerciseMembership.role == "facilitator",
            )
        ).first()
        return mem is not None
    # Creating a new exercise or listing users requires global facilitator privilege
    return False


def enforce_planning_phase(ex: Exercise, allowed_steps: set[str] | frozenset[str], action_label: str) -> None:
    if ex.mode != "planning":
        return
    if ex.clock_step not in allowed_steps:
        allowed_list = ", ".join(sorted(allowed_steps, key=lambda s: CLOCK_INDEX.get(s, 99)))
        raise HTTPException(
            status_code=409,
            detail=f"{action_label} is not allowed in phase '{ex.clock_step}' (allowed: {allowed_list})",
        )


def enforce_expected_epoch(request: Request, ex: Exercise) -> None:
    hdr = request.headers.get("X-Exercise-Epoch")
    if hdr is None or not hdr.strip():
        if ex.mode == "planning":
            raise HTTPException(
                status_code=409,
                detail=f"Missing required X-Exercise-Epoch header for planning-mode write (current epoch is {ex.epoch})",
            )
        return
    try:
        expected = int(hdr.strip())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="X-Exercise-Epoch must be an integer") from exc
    if expected != ex.epoch:
        raise HTTPException(
            status_code=409,
            detail=f"Stale exercise epoch {expected}; current epoch is {ex.epoch} after reset",
        )


def load_starting_fixture(scenario_dir: Path, kind: str) -> dict[str, Any]:
    if kind not in {"seeded", "partial", "blank"}:
        raise ValueError(f"Unsupported starting_fixture {kind!r}")
    fix_path = scenario_dir / "fixtures" / f"{kind}.json"
    if fix_path.is_file():
        return json.loads(fix_path.read_text(encoding="utf-8"))
    # Fallback when fixtures directory is not present in minimal test dirs
    wl = json.loads((scenario_dir / "work-requests.json").read_text(encoding="utf-8"))
    wrs = wl["work_requests"]
    count = len(wrs) if kind == "seeded" else (100 if kind == "partial" else 0)
    return {
        "fixture_version": 1,
        "kind": kind,
        "event_id": wl["event_id"],
        "site": wl["site"],
        "unit": wl["unit"],
        "budget_target_usd": wl["budget_target_usd"],
        "expected_request_count": count,
        "request_ids": [r["request_id"] for r in wrs[:count]],
        "uses_planted_answer_key": kind in {"seeded", "partial"},
        "planted_cluster_ids": [],
        "briefing_packs": {},
    }


def issued_calendar(scenario_dir: Path) -> dict:
    """Seed both exercise types from the issued planning calendar. A target is never a freeze."""
    path = scenario_dir.parent / "upstream/unit5a-v2/erp/unit5a-erpnext-projection.json"
    if not path.is_file() and not (scenario_dir.parent / "upstream/unit5a-v2").exists():
        path = Path(__file__).resolve().parents[4] / "data/upstream/unit5a-v2/erp/unit5a-erpnext-projection.json"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != "115885464601acc60048d9bdd964bb4b6b183fb5c5219e56b184ca512f680801":
        raise ValueError("The planning calendar does not match the issued Unit 5A revision")
    issue, = (r for r in json.loads(raw)["review_records"] if r["kind"] == "calendar")
    start = datetime.fromisoformat(issue["window_start_utc"])
    end = datetime.fromisoformat(issue["window_end_utc"])
    return {"planned_start": start.date().isoformat(), "duration_days": (end - start).days,
            "freeze_date": issue["freeze_target_utc"][:10]}


def seed_exercise_from_fixture(
    session: Session,
    scenario_dir: Path,
    exercise_id: str,
    starting_fixture: str,
) -> int:
    fixture = load_starting_fixture(scenario_dir, starting_fixture)
    wl = json.loads((scenario_dir / "work-requests.json").read_text(encoding="utf-8"))
    existing_ev = session.get(TurnaroundEvent, (wl["event_id"], exercise_id))
    if existing_ev is not None:
        for field, value in issued_calendar(scenario_dir).items():
            setattr(existing_ev, field, value)
        existing_ev.budget_target_usd = int(fixture.get("budget_target_usd", wl["budget_target_usd"]))
        session.add(existing_ev)
    else:
        session.add(
            TurnaroundEvent(
                id=wl["event_id"],
                exercise_id=exercise_id,
                site=wl["site"],
                unit=wl["unit"],
                name="Unit 5A Diesel Hydrotreater Turnaround 2028",
                **issued_calendar(scenario_dir),
                budget_target_usd=int(fixture.get("budget_target_usd", wl["budget_target_usd"])),
            )
        )

    want_ids = set(fixture.get("request_ids", []))
    by_id = {r["request_id"]: r for r in wl["work_requests"]}
    inserted = 0
    for rid in fixture.get("request_ids", []):
        wr = by_id.get(rid)
        if wr is None or rid not in want_ids:
            continue
        if session.get(WorkRequest, (wr["request_id"], exercise_id)) is not None:
            continue
        session.add(
            WorkRequest(
                id=wr["request_id"],
                exercise_id=exercise_id,
                event_id=wr["event_id"],
                title=wr["title"],
                description=wr["description"],
                equipment_text=wr["equipment_text"],
                category=wr["category"],
                work_type_label=wr["work_type_label"],
                driver=wr["driver"],
                source_group=wr["source_group"],
                area=wr["area"],
                ript_score=wr["ript_score"],
                mandatory=wr["mandatory"],
                requires_downtime=bool(wr.get("requires_downtime", True)),
                damage_mechanism=wr.get("damage_mechanism", "API 571 General corrosion / mechanical wear"),
                rbi_tier=wr.get("rbi_tier", "Medium"),
                nii_candidate=bool(wr.get("nii_candidate", False)),
                critical_path=bool(wr.get("critical_path", False)),
                ifc_gate_status=wr.get("ifc_gate_status", "not_applicable"),
                lookback_temp_repair_id=wr.get("lookback_temp_repair_id"),
                prior_tar_2025_hours=wr.get("prior_tar_2025_hours"),
                estimate_hours=wr["estimate_hours"],
                estimate_hours_by_craft_json=json.dumps(wr["estimate_hours_by_craft"]),
                estimate_cost_usd=wr["estimate_cost_usd"],
                status="candidate",
                version=1,
            )
        )
        inserted += 1
    return inserted
