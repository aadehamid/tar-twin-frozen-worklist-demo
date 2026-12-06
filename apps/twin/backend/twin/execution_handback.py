"""Slice C2: Shadow-Scope Detector and ControlOfWorkClient + durable HandbackRecord PSSR ledger."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from twin.contracts import UpstreamV2BundleLoader
from twin.job_packs_erp import RevisionConflictError
from twin.telemetry_iow import VALID_MONTH_LABELS, _parse_aware_utc


class HandbackUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mechanical_completion_verified: bool
    punchlist_category_a_closed: bool
    blinds_removed_verified: bool
    moc_closures_verified: bool
    sign_operations_acceptance: bool = False
    operations_authority_name: str | None = Field(default=None, max_length=120)
    notes: str = Field(default="", max_length=500)
    expected_epoch: int | None = Field(default=None, ge=1)


def detect_shadow_scope(
    *,
    data_dir: Path,
    as_of_month: str = "T-0",
    frozen_scope_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Scan ERPNext shadow work orders & permits targeting Unit 5A tags missing from the frozen IMPACT Web list."""
    if as_of_month not in VALID_MONTH_LABELS:
        raise ValueError(f"Invalid as_of_month {as_of_month!r}")

    loader = UpstreamV2BundleLoader(Path(data_dir) / "upstream" / "unit5a-v2")
    timeline = loader.ot["timeline_months"]
    cutoff_ts = timeline[VALID_MONTH_LABELS.index(as_of_month)]["timestamp_utc"]
    cutoff_dt = _parse_aware_utc(cutoff_ts)
    if cutoff_dt is None:
        raise ValueError(f"Corrupt cutoff timestamp {cutoff_ts!r}")

    frozen_req_ids = {
        str(it.get("request_id") or it.get("id") or "")
        for it in (frozen_scope_items or [])
        if it.get("status") not in {"deleted", "rejected", "screened_out"}
    }

    shadow_wos: list[dict[str, Any]] = []
    for wo in loader.erp.get("shadow_work_orders", []):
        pub_dt = _parse_aware_utc(wo.get("published_at_utc"))
        if pub_dt is None or pub_dt > cutoff_dt:
            continue
        linked_iw = wo.get("impactweb_request_id")
        if linked_iw and str(linked_iw) in frozen_req_ids:
            continue
        shadow_wos.append(
            {
                "erp_wo_id": wo["erp_wo_id"],
                "equipment_tag": wo["equipment_tag"],
                "origin_channel": wo["origin_channel"],
                "title": wo["title"],
                "planned_window": wo["planned_window"],
                "estimated_hours": float(wo["estimated_hours"]),
                "estimated_cost_usd": float(wo["estimated_cost_usd"]),
                "material_reserved_code": wo.get("material_reserved_code"),
                "published_at_utc": wo["published_at_utc"],
                "routing_roles": ["TAR Manager", "Materials & Logistics Lead"],
                "detection_reason": (
                    "ERPNext work order or material reservation staged against the May 2028 Unit 5A outage "
                    "window with no matching request on the frozen IMPACT Web worklist."
                ),
            }
        )

    return {
        "unit_id": "5A",
        "as_of_month": as_of_month,
        "as_of_timestamp_utc": cutoff_ts,
        "advisory_note": (
            "Shadow-scope alerts identify unregistered ERPNext work orders or reservations targeting Unit 5A; "
            "TAR Manager must route valid items through formal DRB late-add governance or cancel duplicate reservations."
        ),
        "summary": {
            "shadow_wo_count": len(shadow_wos),
            "total_shadow_hours": round(sum(w["estimated_hours"] for w in shadow_wos), 1),
            "total_shadow_cost_usd": round(sum(w["estimated_cost_usd"] for w in shadow_wos), 2),
        },
        "shadow_work_orders": shadow_wos,
    }


class ControlOfWorkClient:
    """Durable, epoch-isolated PSSR & operations startup handback ledger per Unit 5A isolation envelope."""

    def __init__(
        self,
        *,
        data_dir: Path,
        plant_store: Any,
        state_db_path: Path | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.plant_store = plant_store
        self._state_db_path = Path(state_db_path) if state_db_path else None
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")
        self._lock = threading.Lock()
        self._records_by_key: dict[tuple[str, int], dict[str, dict[str, Any]]] = {}
        if self._state_db_path is not None:
            self._init_db()

    def _init_db(self) -> None:
        assert self._state_db_path is not None
        self._state_db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self._state_db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wave_c_handback (
                    exercise_id TEXT NOT NULL,
                    exercise_epoch INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (exercise_id, exercise_epoch)
                )
                """
            )
            conn.commit()

    def _ensure_records(self, exercise_id: str, exercise_epoch: int) -> dict[str, dict[str, Any]]:
        key = (exercise_id, exercise_epoch)
        if key in self._records_by_key:
            return self._records_by_key[key]
        if self._state_db_path is not None:
            with sqlite3.connect(self._state_db_path) as conn:
                row = conn.execute(
                    "SELECT payload_json FROM wave_c_handback WHERE exercise_id = ? AND exercise_epoch = ?",
                    (exercise_id, exercise_epoch),
                ).fetchone()
            if row is not None:
                loaded = json.loads(row[0])
                self._records_by_key[key] = loaded
                return loaded

        auths = {a["role"]: a["display_name"] for a in self._v2_loader.people.get("authorities", [])}
        ops_auth = auths.get("Area Operations Authority", "Area Operations Authority")
        envelopes = self.plant_store.list_envelopes()
        recs: dict[str, dict[str, Any]] = {}
        for env in sorted(envelopes, key=lambda e: str(e.get("id", ""))):
            env_id = str(env["id"])
            recs[env_id] = {
                "envelope_id": env_id,
                "envelope_name": str(env.get("name", env_id)),
                "equipment_tags": sorted(env.get("equipment_tags", [])),
                "boundary_valve_count": len(env.get("boundary_valves", [])),
                "mechanical_completion_verified": False,
                "punchlist_category_a_closed": False,
                "blinds_removed_verified": False,
                "moc_closures_verified": False,
                "pssr_status": "evidence_incomplete",
                "pssr_label": "PSSR evidence incomplete: awaiting mechanical completion, punchlist, blind removal, and MOC closure.",
                "designated_operations_authority": ops_auth,
                "operations_acceptance_signed_by": None,
                "operations_acceptance_signed_at_utc": None,
                "last_updated_by": None,
                "notes": "",
            }
        self._records_by_key[key] = recs
        self._save_records(exercise_id, exercise_epoch, recs)
        return recs

    def _save_records(self, exercise_id: str, exercise_epoch: int, recs: dict[str, dict[str, Any]]) -> None:
        if self._state_db_path is None:
            return
        blob = json.dumps(recs, sort_keys=True)
        with sqlite3.connect(self._state_db_path) as conn:
            conn.execute(
                """
                INSERT INTO wave_c_handback (exercise_id, exercise_epoch, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT(exercise_id, exercise_epoch) DO UPDATE SET payload_json = excluded.payload_json
                """,
                (exercise_id, exercise_epoch, blob),
            )
            conn.commit()

    def list_handback_records(self, *, exercise_id: str = "EX-DEMO", exercise_epoch: int = 1) -> dict[str, Any]:
        with self._lock:
            recs = copy.deepcopy(self._ensure_records(exercise_id, exercise_epoch))
        ordered = [recs[k] for k in sorted(recs.keys())]
        return {
            "unit_id": "5A",
            "exercise_id": exercise_id,
            "exercise_epoch": exercise_epoch,
            "safety_boundary_note": (
                "Handback tracks PSSR evidence assembly only. Startup acceptance requires explicit named "
                "Area Operations Authority authorization under site Control-of-Work procedures."
            ),
            "summary": {
                "envelope_count": len(ordered),
                "evidence_assembled_count": sum(
                    1 for r in ordered if r["pssr_status"] in {"pssr_evidence_assembled", "operations_handback_accepted"}
                ),
                "operations_accepted_count": sum(
                    1 for r in ordered if r["pssr_status"] == "operations_handback_accepted"
                ),
            },
            "records": ordered,
        }

    def update_handback_record(
        self,
        *,
        envelope_id: str,
        payload: HandbackUpdatePayload,
        actor_name: str,
        actor_user_id: str,
        actor_role: str,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
    ) -> dict[str, Any]:
        if payload.expected_epoch is not None and payload.expected_epoch != exercise_epoch:
            raise RevisionConflictError(
                f"Stale exercise epoch {payload.expected_epoch}; active epoch is {exercise_epoch}"
            )
        all_four_complete = (
            payload.mechanical_completion_verified
            and payload.punchlist_category_a_closed
            and payload.blinds_removed_verified
            and payload.moc_closures_verified
        )
        if payload.sign_operations_acceptance and not all_four_complete:
            raise RevisionConflictError(
                "Cannot record Area Operations Authority handback acceptance until mechanical completion, "
                "Category-A punchlist closure, blind removal, and MOC closure are all verified."
            )
        if payload.sign_operations_acceptance and not (payload.operations_authority_name or "").strip():
            raise ValueError("operations_authority_name is required when recording operations handback acceptance")

        with self._lock:
            recs = self._ensure_records(exercise_id, exercise_epoch)
            if envelope_id not in recs:
                raise KeyError(f"Unknown Unit 5A isolation envelope: {envelope_id}")
            candidate = copy.deepcopy(recs)
            rec = candidate[envelope_id]
            rec["mechanical_completion_verified"] = payload.mechanical_completion_verified
            rec["punchlist_category_a_closed"] = payload.punchlist_category_a_closed
            rec["blinds_removed_verified"] = payload.blinds_removed_verified
            rec["moc_closures_verified"] = payload.moc_closures_verified
            rec["notes"] = payload.notes
            rec["last_updated_by"] = f"{actor_name} ({actor_role})"
            rec["actor_user_id"] = actor_user_id

            if not all_four_complete:
                rec["pssr_status"] = "evidence_incomplete"
                rec["pssr_label"] = (
                    "PSSR evidence incomplete: complete all four physical and engineering checks before "
                    "Area Operations Authority review."
                )
                rec["operations_acceptance_signed_by"] = None
                rec["operations_acceptance_signed_at_utc"] = None
            elif payload.sign_operations_acceptance:
                rec["pssr_status"] = "operations_handback_accepted"
                rec["pssr_label"] = (
                    f"PSSR evidence assembled and operations handback recorded by "
                    f"{payload.operations_authority_name.strip()} (Area Operations Authority)."
                )
                rec["operations_acceptance_signed_by"] = payload.operations_authority_name.strip()
                rec["operations_acceptance_signed_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            else:
                rec["pssr_status"] = "pssr_evidence_assembled"
                rec["pssr_label"] = (
                    "PSSR evidence assembled; awaiting named Area Operations Authority startup acceptance."
                )
                rec["operations_acceptance_signed_by"] = None
                rec["operations_acceptance_signed_at_utc"] = None

            self._save_records(exercise_id, exercise_epoch, candidate)
            self._records_by_key[(exercise_id, exercise_epoch)] = candidate
            return copy.deepcopy(rec)
