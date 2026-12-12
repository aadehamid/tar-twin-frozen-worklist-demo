"""Seed IMPACT Web and CMMS/TLM tables from data/scenario/."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from sqlalchemy import func
from sqlmodel import Session, select

from impactweb.auth import hash_password
from impactweb.models import (
    CmmsEquipment,
    CmmsFunctionalLocation,
    Exercise,
    ExerciseMembership,
    TurnaroundEvent,
    UserAccount,
    WorkRequest,
)
from impactweb.planning import (
    BOOTSTRAP_FACILITATOR_ID_PREFIX,
    SSO_DISABLED_PASSWORD_HASH,
    facilitator_email_allowlist,
    issued_calendar,
)

DEMO_PASSWORD = "demo-pass-2028"

DEMO_USERS: list[tuple[str, str, str, str, str | None]] = [
    # (user_id, email, full_name, role, source_group)
    ("usr-facilitator", "facilitator@demo.local", "A. Facilitator", "facilitator", None),
    ("usr-ta-manager", "ta.manager@demo.local", "M. Turnaround", "ta_manager", None),
    ("usr-planner", "j.planner@demo.local", "J. Planner", "planner", None),
    ("usr-fixed", "fixed.lead@demo.local", "R. Fixed-Equip", "source_group", "fixed_equipment"),
    ("usr-rotating", "rotating.lead@demo.local", "S. Rotating", "source_group", "rotating"),
    ("usr-inspection", "inspection.lead@demo.local", "K. Inspection", "source_group", "inspection"),
    ("usr-operations", "operations.lead@demo.local", "D. Operations", "source_group", "operations"),
    ("usr-projects", "projects.lead@demo.local", "L. Projects", "source_group", "projects"),
    ("usr-instrumentation", "inst.lead@demo.local", "T. Instrumentation", "source_group", "instrumentation"),
    ("usr-drb", "drb.member@demo.local", "P. Review-Board", "drb_member", None),
    ("usr-viewer", "viewer@demo.local", "V. Observer", "viewer", None),
]


from impactweb.upstream_paths import resolve_equipment_master_path


def _load_scenario_config(scenario_dir: Path) -> dict:
    cfg_path = scenario_dir / "scenario-config.json"
    if cfg_path.is_file():
        return json.loads(cfg_path.read_text(encoding="utf-8"))
    return {
        "unit_id": "5A",
        "unit": "Unit 5A Diesel Hydrotreater",
        "event_id": "TAR-5A-2028",
        "event_name": "Unit 5A Diesel Hydrotreater Turnaround 2028",
        "functional_location_prefix": "REFA-U5A",
        "site": "Pearland Refinery A (SITE-REF-A, synthetic)",
    }


def seed_cmms(session: Session, scenario_dir: Path) -> None:
    if session.exec(select(CmmsEquipment)).first() is not None:
        return
    cfg = _load_scenario_config(scenario_dir)
    floc_prefix = cfg.get("functional_location_prefix", "REFA-U5A")
    unit_id = str(cfg.get("unit_id", "5A"))
    unit_name = cfg.get("unit", "Unit 5A Diesel Hydrotreater")
    master = json.loads(resolve_equipment_master_path(scenario_dir).read_text(encoding="utf-8"))
    plot = json.loads((scenario_dir / "plot-plan.json").read_text(encoding="utf-8"))

    session.add(CmmsFunctionalLocation(code=floc_prefix, description=unit_name, parent=None))
    for area in plot["areas"]:
        session.add(
            CmmsFunctionalLocation(
                code=f"{floc_prefix}-{area['code']}",
                description=f"Area {area['code']} {area['name']}",
                parent=floc_prefix,
            )
        )

    for eq in master["major_equipment"]:
        session.add(
            CmmsEquipment(
                tag=eq["tag"],
                description=eq["description"],
                equipment_class=eq["equipment_class"],
                shacl_class=eq["shacl_class"],
                functional_location=eq["functional_location"],
                area=eq["area"],
                sheet=eq["sheet"],
                unit=unit_id,
                status="active",
                operating_pressure_barg=eq["operating_pressure_barg"],
                design_pressure_barg=eq["design_pressure_barg"],
                operating_temp_c=eq["operating_temp_c"],
                design_temp_c=eq["design_temp_c"],
            )
        )
    for psv in master["psvs"]:
        session.add(
            CmmsEquipment(
                tag=psv["tag"],
                description=psv["description"],
                equipment_class="psv",
                shacl_class="ReliefValve",
                functional_location=psv["functional_location"],
                area=psv["area"],
                sheet=psv["sheet"],
                parent_tag=psv["protects_tag"],
                unit=unit_id,
                status="active",
            )
        )
    for v in master["valves"]:
        session.add(
            CmmsEquipment(
                tag=v["tag"],
                description=v["description"],
                equipment_class="valve",
                shacl_class="BlockValve" if v["role"] == "block" else "Valve",
                functional_location=v["functional_location"],
                area=v["area"],
                sheet=v["sheet"],
                parent_tag=v["parent_equipment"],
                unit=unit_id,
                status="active",
            )
        )
    for inst in master["instruments"]:
        session.add(
            CmmsEquipment(
                tag=inst["tag"],
                description=inst["description"],
                equipment_class="instrument",
                shacl_class="Instrument",
                functional_location=inst["functional_location"],
                area=inst["area"],
                sheet=inst["sheet"],
                parent_tag=inst["measures_tag"],
                unit=unit_id,
                status="active",
            )
        )
    for seg in master["piping_segments"]:
        session.add(
            CmmsEquipment(
                tag=seg["line_number"],
                description=seg["description"],
                equipment_class="piping",
                shacl_class="PipingSegment",
                functional_location=f"{floc_prefix}-{seg['area']}-{seg['line_number']}",
                area=seg["area"],
                sheet=seg["sheet"],
                parent_tag=seg["parent_equipment"],
                unit=unit_id,
                status="active",
            )
        )
    for inact in master["inactive_or_external_tags"]:
        eq_cls = (
            "exchanger" if inact["tag"].startswith("E-")
            else ("compressor" if inact["tag"].startswith("K-")
                  else ("pump" if inact["tag"].startswith("P-") else "psv"))
        )
        session.add(
            CmmsEquipment(
                tag=inact["tag"],
                description=inact["description"],
                equipment_class=eq_cls,
                shacl_class="Asset",
                functional_location=f"REFA-U{inact['unit']}-{inact['tag']}",
                area=f"{inact['unit']}-X",
                sheet="",
                unit=inact["unit"],
                status=inact["status"],
            )
        )
    session.commit()


def seed_users(session: Session) -> None:
    pw_hash = hash_password(DEMO_PASSWORD)
    fac_override = os.environ.get("FACILITATOR_PASSWORD", "").strip()
    fac_hash = hash_password(fac_override) if fac_override else pw_hash
    for uid, email, name, role, _sg in DEMO_USERS:
        existing = session.get(UserAccount, uid)
        if existing is None:
            session.add(
                UserAccount(
                    id=uid,
                    email=email,
                    full_name=name,
                    password_hash=(fac_hash if uid == "usr-facilitator" else pw_hash),
                    is_superuser=(role == "facilitator"),
                )
            )
        elif uid == "usr-facilitator" and fac_override:
            existing.password_hash = fac_hash
            session.add(existing)
    session.commit()


def seed_exercise_work_requests(
    session: Session,
    scenario_dir: Path,
    exercise_id: str,
    starting_fixture: str = "seeded",
) -> None:
    cfg = _load_scenario_config(scenario_dir)
    wl = json.loads((scenario_dir / "work-requests.json").read_text(encoding="utf-8"))
    event = TurnaroundEvent(
        id=wl["event_id"],
        exercise_id=exercise_id,
        site=wl["site"],
        unit=wl["unit"],
        name=cfg.get("event_name", "Unit 5A Diesel Hydrotreater Turnaround 2028"),
        **issued_calendar(scenario_dir),
        budget_target_usd=wl["budget_target_usd"],
    )
    existing = session.get(TurnaroundEvent, (event.id, exercise_id))
    if existing is None:
        session.add(event)
    elif (exercise_id == "EX-DEMO" and existing.planned_start == "2028-10-01"
          and existing.freeze_date == "2027-10-01"):
        existing.planned_start, existing.freeze_date = event.planned_start, event.freeze_date
        existing.duration_days = event.duration_days
        session.add(existing)

    rows = wl["work_requests"]
    if starting_fixture == "partial":
        rows = rows[:100]
    elif starting_fixture == "blank":
        rows = []

    for wr in rows:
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
    session.commit()


def seed_facilitator_emails(session: Session, *, auth_mode: str = "local") -> None:
    """Ensure every email in FACILITATOR_EMAILS has a UserAccount for SSO login.

    Facilitator privileges for FACILITATOR_EMAILS are derived dynamically from the allowlist
    rather than persisted ExerciseMembership rows, so removing any email (new or pre-existing)
    from FACILITATOR_EMAILS revokes global and EX-DEMO facilitator access immediately.
    Bootstrapped accounts use a disabled password hash (never usable for local password login)
    and keep is_superuser=False.
    """
    allowlist = sorted(facilitator_email_allowlist())
    changed = False

    for email in allowlist:
        user = session.exec(select(UserAccount).where(func.lower(UserAccount.email) == email)).first()
        if user is None:
            uid = f"{BOOTSTRAP_FACILITATOR_ID_PREFIX}{hashlib.sha256(email.encode('utf-8')).hexdigest()[:10]}"
            user = UserAccount(
                id=uid,
                email=email,
                full_name=email.split("@")[0] or email,
                password_hash=SSO_DISABLED_PASSWORD_HASH,
                is_superuser=False,
            )
            session.add(user)
            changed = True

    # In AUTH_MODE=exe, remove any seeded demo superuser EX-DEMO grant so usr-facilitator
    # cannot bypass FACILITATOR_EMAILS via persisted membership rows.
    if auth_mode == "exe":
        demo_fac_mem = session.exec(
            select(ExerciseMembership).where(
                ExerciseMembership.exercise_id == "EX-DEMO",
                ExerciseMembership.user_id == "usr-facilitator",
                ExerciseMembership.role == "facilitator",
            )
        ).first()
        if demo_fac_mem is not None:
            session.delete(demo_fac_mem)
            changed = True

    if changed:
        session.commit()


def seed_demo_exercise(session: Session, scenario_dir: Path, *, auth_mode: str = "local") -> None:
    cfg = _load_scenario_config(scenario_dir)
    seed_cmms(session, scenario_dir)
    seed_users(session)
    if session.get(Exercise, "EX-DEMO") is None:
        session.add(
            Exercise(
                id="EX-DEMO",
                name=f"{cfg.get('event_id', 'TAR-5A-2028')} Scripted Demo",
                mode="demo",
                starting_fixture="seeded",
                clock_step="candidate_list",
                twin_write_through=True,
                allow_external_ai=True,
                epoch=1,
            )
        )
        session.commit()
    existing_mems = {
        m.user_id
        for m in session.exec(select(ExerciseMembership).where(ExerciseMembership.exercise_id == "EX-DEMO")).all()
    }
    for uid, _email, _name, role, sg in DEMO_USERS:
        if auth_mode == "exe" and uid == "usr-facilitator":
            continue
        if uid not in existing_mems:
            session.add(ExerciseMembership(exercise_id="EX-DEMO", user_id=uid, role=role, source_group=sg))
    session.commit()
    seed_facilitator_emails(session, auth_mode=auth_mode)
    seed_exercise_work_requests(session, scenario_dir, "EX-DEMO", starting_fixture="seeded")
