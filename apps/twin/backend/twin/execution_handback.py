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

from twin.observable import ObservableClient
from twin.job_packs_erp import RevisionConflictError
from twin.observable import VALID_MONTH_LABELS

_APPROVED_FROZEN_STATUSES: frozenset[str] = frozenset({"approved", "frozen", "included"})


class HandbackEvidencePayload(BaseModel):
    """Evidence assembly update (cannot self-sign or overwrite an already-accepted Operations handback)."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    expected_epoch: int = Field(ge=1)
    mechanical_completion_verified: bool
    mechanical_completion_ref: str = Field(default="", max_length=120)
    punchlist_category_a_closed: bool
    punchlist_ref: str = Field(default="", max_length=120)
    blinds_removed_verified: bool
    blind_log_ref: str = Field(default="", max_length=120)
    moc_closures_verified: bool
    moc_closure_ref: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=500)


class HandbackAcceptPayload(BaseModel):
    """Operations handback acceptance (authority-role only; signer identity derived server-side)."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    expected_epoch: int = Field(ge=1)
    acceptance_note: str = Field(default="", max_length=500)


class HandbackRevokePayload(BaseModel):
    """Explicit auditable revocation of an accepted handback prior to re-opening evidence."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    expected_epoch: int = Field(ge=1)
    revocation_reason: str = Field(min_length=5, max_length=500)


def detect_shadow_scope(
    *,
    data_dir: Path,
    source: ObservableClient | None = None,
    as_of_month: str = "T-0",
    frozen_scope_items: list[dict[str, Any]] | None = None,
    authoritative_approved_ids: set[str] | None = None,
    reconcile_live_worklist: bool = True,
) -> dict[str, Any]:
    """Scan ERPNext shadow work orders targeting Unit 5A tags missing from authoritative frozen IMPACT Web scope."""
    if as_of_month not in VALID_MONTH_LABELS:
        raise ValueError(f"Invalid as_of_month {as_of_month!r}")

    source = source or ObservableClient(data_dir=data_dir)
    cutoff_ts, _ = source.cutoff(as_of_month)

    # Strictly reconcile ONLY against authoritative freeze membership / approved late changes when at T-0.
    # NEVER suppress alerts using pre-DRB `accepted`/`candidate`/`deferred` rows or today's worklist at historical cutoffs!
    approved_req_ids: set[str] = set()
    approved_erp_wo_ids: set[str] = set()
    status_by_req_id: dict[str, str] = {}
    if reconcile_live_worklist:
        if authoritative_approved_ids is not None:
            approved_req_ids.update(str(x) for x in authoritative_approved_ids if x)
        for it in (frozen_scope_items or []):
            rid = str(it.get("request_id") or it.get("id") or "")
            st_low = str(it.get("status", "")).lower()
            if rid:
                status_by_req_id[rid] = str(it.get("status", ""))
            is_authoritative = (
                (authoritative_approved_ids is not None and rid in authoritative_approved_ids)
                or (authoritative_approved_ids is None and st_low in _APPROVED_FROZEN_STATUSES)
            )
            if is_authoritative:
                if rid:
                    approved_req_ids.add(rid)
                if it.get("erp_wo_id"):
                    approved_erp_wo_ids.add(str(it["erp_wo_id"]))

    shadow_wos: list[dict[str, Any]] = []
    for wo in source.sections("erp", as_of_month)["shadow_work_orders"]:
        linked_iw = wo.get("impactweb_request_id")
        if reconcile_live_worklist and (
            (linked_iw and str(linked_iw) in approved_req_ids)
            or str(wo.get("erp_wo_id", "")) in approved_erp_wo_ids
        ):
            continue
        linked_status = status_by_req_id.get(str(linked_iw)) if (reconcile_live_worklist and linked_iw) else None
        if not reconcile_live_worklist:
            reason = (
                f"Historical cutoff ({as_of_month}): live IMPACT Web freeze state is withheld to preserve "
                "INFO-001 cutoff invariance; ERPNext work order is surfaced without current-day reconciliation."
            )
        elif linked_status:
            reason = f"Linked IMPACT Web request {linked_iw} is in non-frozen status {linked_status!r} (not in authoritative frozen baseline)."
        else:
            reason = (
                "ERPNext work order or material reservation staged against the May 2028 Unit 5A outage "
                "window with no matching request on the authoritative frozen IMPACT Web worklist."
            )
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
                "impactweb_request_id": linked_iw,
                "linked_request_status": linked_status,
                "published_at_utc": wo["published_at_utc"],
                "routing_roles": ["TAR Manager", "Materials & Logistics Lead"],
                "detection_reason": reason,
            }
        )

    return {
        "unit_id": "5A",
        "as_of_month": as_of_month,
        "as_of_timestamp_utc": cutoff_ts,
        "reconciliation_basis": (
            "authoritative_frozen_worklist"
            if reconcile_live_worklist
            else "historical_cutoff_unreconciled_against_live_worklist"
        ),
        "advisory_note": (
            "Shadow-scope alerts identify ERPNext work orders or reservations targeting Unit 5A without an "
            "approved/frozen IMPACT Web request; TAR Manager must route valid items through DRB late-add governance."
        ),
        "summary": {
            "shadow_wo_count": len(shadow_wos),
            "total_shadow_hours": round(sum(w["estimated_hours"] for w in shadow_wos), 1),
            "total_shadow_cost_usd": round(sum(w["estimated_cost_usd"] for w in shadow_wos), 2),
        },
        "shadow_work_orders": shadow_wos,
    }


class ControlOfWorkClient:
    """Durable, epoch- and revision-guarded PSSR & operations startup handback ledger per Unit 5A isolation envelope."""

    def __init__(
        self,
        *,
        data_dir: Path,
        plant_store: Any,
        source: ObservableClient | None = None,
        state_db_path: Path | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.plant_store = plant_store
        self._state_db_path = Path(state_db_path) if state_db_path else None
        self._source = source or ObservableClient(data_dir=data_dir)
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

    def preview_handback(self, exercise_id: str, exercise_epoch: int) -> list[dict]:
        """Reading a question must not initialize or commit an Operations ledger."""
        with self._lock:
            records = self._ensure_records(exercise_id, exercise_epoch, preview=True)
            return [{k: r[k] for k in ("envelope_id", "equipment_tags", "revision", "pssr_status",
                                       "mechanical_completion_verified", "punchlist_category_a_closed",
                                       "blinds_removed_verified", "moc_closures_verified")} for r in records.values()]

    def _ensure_records(self, exercise_id: str, exercise_epoch: int, *, preview: bool = False) -> dict[str, dict[str, Any]]:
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
                if not preview:
                    self._records_by_key[key] = loaded
                return loaded

        auths = {a["role"]: a["display_name"] for a in self._source.people("T-0").get("authorities", [])}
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
                "revision": 1,
                "mechanical_completion_verified": False,
                "mechanical_completion_ref": "",
                "punchlist_category_a_closed": False,
                "punchlist_ref": "",
                "blinds_removed_verified": False,
                "blind_log_ref": "",
                "moc_closures_verified": False,
                "moc_closure_ref": "",
                "pssr_status": "evidence_incomplete",
                "pssr_label": "PSSR evidence incomplete: awaiting mechanical completion, punchlist, blind removal, and MOC closure.",
                "designated_operations_authority": ops_auth,
                "operations_acceptance_signed_by": None,
                "operations_acceptance_signer_user_id": None,
                "operations_acceptance_signer_role": None,
                "operations_acceptance_signed_at_utc": None,
                "last_updated_by": None,
                "notes": "",
                "audit_transitions": [],
            }
        if not preview:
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
                "Handback separates PSSR evidence submission from authenticated Area Operations Authority startup "
                "acceptance. Every state change requires matching revision and exercise epoch."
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

    def update_evidence(
        self,
        *,
        envelope_id: str,
        payload: HandbackEvidencePayload,
        actor_name: str,
        actor_user_id: str,
        actor_role: str,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
    ) -> dict[str, Any]:
        if payload.expected_epoch != exercise_epoch:
            raise RevisionConflictError(
                f"Stale exercise epoch {payload.expected_epoch}; active epoch is {exercise_epoch}"
            )
        # Require non-empty evidence references (min 3 chars) for every check marked verified
        required_refs = [
            (payload.mechanical_completion_verified, payload.mechanical_completion_ref, "mechanical_completion_ref"),
            (payload.punchlist_category_a_closed, payload.punchlist_ref, "punchlist_ref"),
            (payload.blinds_removed_verified, payload.blind_log_ref, "blind_log_ref"),
            (payload.moc_closures_verified, payload.moc_closure_ref, "moc_closure_ref"),
        ]
        missing_refs = [name for flag, val, name in required_refs if flag and len(val.strip()) < 3]
        if missing_refs:
            raise ValueError(
                f"Evidence reference ID (min 3 chars) required for verified PSSR checks: {', '.join(missing_refs)}"
            )
        all_four_complete = (
            payload.mechanical_completion_verified
            and payload.punchlist_category_a_closed
            and payload.blinds_removed_verified
            and payload.moc_closures_verified
        )
        with self._lock:
            recs = self._ensure_records(exercise_id, exercise_epoch)
            if envelope_id not in recs:
                raise KeyError(f"Unknown Unit 5A isolation envelope: {envelope_id}")
            candidate = copy.deepcopy(recs)
            rec = candidate[envelope_id]
            if int(rec["revision"]) != int(payload.expected_revision):
                raise RevisionConflictError(
                    f"Stale handback revision {payload.expected_revision}; active revision is {rec['revision']}"
                )
            if rec["pssr_status"] == "operations_handback_accepted":
                raise RevisionConflictError(
                    f"Envelope {envelope_id} already has a durable Operations handback signature; "
                    "explicitly revoke acceptance via an authority role before modifying PSSR evidence."
                )

            rec["mechanical_completion_verified"] = payload.mechanical_completion_verified
            rec["mechanical_completion_ref"] = payload.mechanical_completion_ref
            rec["punchlist_category_a_closed"] = payload.punchlist_category_a_closed
            rec["punchlist_ref"] = payload.punchlist_ref
            rec["blinds_removed_verified"] = payload.blinds_removed_verified
            rec["blind_log_ref"] = payload.blind_log_ref
            rec["moc_closures_verified"] = payload.moc_closures_verified
            rec["moc_closure_ref"] = payload.moc_closure_ref
            rec["notes"] = payload.notes
            rec["revision"] = int(rec["revision"]) + 1
            rec["last_updated_by"] = f"{actor_name} ({actor_role})"

            if all_four_complete:
                rec["pssr_status"] = "pssr_evidence_assembled"
                rec["pssr_label"] = (
                    "PSSR evidence assembled; awaiting authenticated Area Operations Authority startup acceptance."
                )
            else:
                rec["pssr_status"] = "evidence_incomplete"
                rec["pssr_label"] = (
                    "PSSR evidence incomplete: complete all four physical and engineering checks before "
                    "Area Operations Authority review."
                )

            rec["audit_transitions"].append(
                {
                    "transition": "evidence_updated",
                    "revision": rec["revision"],
                    "pssr_status": rec["pssr_status"],
                    "actor_user_id": actor_user_id,
                    "actor_name": actor_name,
                    "actor_role": actor_role,
                    "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
            self._save_records(exercise_id, exercise_epoch, candidate)
            self._records_by_key[(exercise_id, exercise_epoch)] = candidate
            return copy.deepcopy(rec)

    def export_exercise_state(self, exercise_id: str) -> dict[str, Any]:
        """Export all persisted epoch handback records for `exercise_id` for paired backup."""
        with self._lock:
            out: dict[str, Any] = {}
            if self._state_db_path is not None:
                with sqlite3.connect(self._state_db_path) as conn:
                    rows = conn.execute(
                        "SELECT exercise_epoch, payload_json FROM wave_c_handback WHERE exercise_id = ? ORDER BY exercise_epoch",
                        (exercise_id,),
                    ).fetchall()
                for ep, blob in rows:
                    out[str(ep)] = json.loads(blob)
            for (ex_id, ep), recs in self._records_by_key.items():
                if ex_id == exercise_id:
                    out[str(ep)] = copy.deepcopy(recs)
            return out

    def import_exercise_state(self, exercise_id: str, epochs_map: dict[str, Any]) -> None:
        """Atomically replace persisted handback records for `exercise_id` (supports fresh restore & in-place rollback)."""
        with self._lock:
            stale_keys = [k for k in self._records_by_key if k[0] == exercise_id]
            for k in stale_keys:
                self._records_by_key.pop(k, None)
            if self._state_db_path is not None:
                with sqlite3.connect(self._state_db_path) as conn:
                    conn.execute("DELETE FROM wave_c_handback WHERE exercise_id = ?", (exercise_id,))
                    for ep_str, recs in (epochs_map or {}).items():
                        ep_int = int(ep_str)
                        conn.execute(
                            "INSERT INTO wave_c_handback (exercise_id, exercise_epoch, payload_json) VALUES (?, ?, ?)",
                            (exercise_id, ep_int, json.dumps(recs, sort_keys=True)),
                        )
                        self._records_by_key[(exercise_id, ep_int)] = copy.deepcopy(recs)
                    conn.commit()
            else:
                for ep_str, recs in (epochs_map or {}).items():
                    self._records_by_key[(exercise_id, int(ep_str))] = copy.deepcopy(recs)

    def accept_handback(
        self,
        *,
        envelope_id: str,
        payload: HandbackAcceptPayload,
        actor_name: str,
        actor_user_id: str,
        actor_role: str,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
    ) -> dict[str, Any]:
        """Record authenticated Operations handback acceptance (authority role required; signer derived server-side)."""
        if payload.expected_epoch != exercise_epoch:
            raise RevisionConflictError(
                f"Stale exercise epoch {payload.expected_epoch}; active epoch is {exercise_epoch}"
            )
        with self._lock:
            recs = self._ensure_records(exercise_id, exercise_epoch)
            if envelope_id not in recs:
                raise KeyError(f"Unknown Unit 5A isolation envelope: {envelope_id}")
            candidate = copy.deepcopy(recs)
            rec = candidate[envelope_id]
            if int(rec["revision"]) != int(payload.expected_revision):
                raise RevisionConflictError(
                    f"Stale handback revision {payload.expected_revision}; active revision is {rec['revision']}"
                )
            if rec["pssr_status"] != "pssr_evidence_assembled":
                raise RevisionConflictError(
                    f"Cannot accept handback for {envelope_id} from status {rec['pssr_status']!r}; "
                    "all four PSSR evidence items must be assembled first."
                )

            now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            rec["revision"] = int(rec["revision"]) + 1
            rec["pssr_status"] = "operations_handback_accepted"
            rec["pssr_label"] = (
                f"PSSR evidence assembled and operations handback accepted by {actor_name} ({actor_role})."
            )
            rec["operations_acceptance_signed_by"] = actor_name
            rec["operations_acceptance_signer_user_id"] = actor_user_id
            rec["operations_acceptance_signer_role"] = actor_role
            rec["operations_acceptance_evidence_revision"] = int(payload.expected_revision)
            rec["operations_acceptance_signed_at_utc"] = now_utc
            rec["last_updated_by"] = f"{actor_name} ({actor_role})"
            rec["audit_transitions"].append(
                {
                    "transition": "operations_handback_accepted",
                    "revision": rec["revision"],
                    "pssr_status": rec["pssr_status"],
                    "actor_user_id": actor_user_id,
                    "actor_name": actor_name,
                    "actor_role": actor_role,
                    "note": payload.acceptance_note,
                    "at_utc": now_utc,
                }
            )
            self._save_records(exercise_id, exercise_epoch, candidate)
            self._records_by_key[(exercise_id, exercise_epoch)] = candidate
            return copy.deepcopy(rec)

    def export_exercise_state(self, exercise_id: str) -> dict[str, Any]:
        """Export all persisted epoch handback records for `exercise_id` for paired backup."""
        with self._lock:
            out: dict[str, Any] = {}
            if self._state_db_path is not None:
                with sqlite3.connect(self._state_db_path) as conn:
                    rows = conn.execute(
                        "SELECT exercise_epoch, payload_json FROM wave_c_handback WHERE exercise_id = ? ORDER BY exercise_epoch",
                        (exercise_id,),
                    ).fetchall()
                for ep, blob in rows:
                    out[str(ep)] = json.loads(blob)
            for (ex_id, ep), recs in self._records_by_key.items():
                if ex_id == exercise_id:
                    out[str(ep)] = copy.deepcopy(recs)
            return out

    def import_exercise_state(self, exercise_id: str, epochs_map: dict[str, Any]) -> None:
        """Atomically replace persisted handback records for `exercise_id` (supports fresh restore & in-place rollback)."""
        with self._lock:
            stale_keys = [k for k in self._records_by_key if k[0] == exercise_id]
            for k in stale_keys:
                self._records_by_key.pop(k, None)
            if self._state_db_path is not None:
                with sqlite3.connect(self._state_db_path) as conn:
                    conn.execute("DELETE FROM wave_c_handback WHERE exercise_id = ?", (exercise_id,))
                    for ep_str, recs in (epochs_map or {}).items():
                        ep_int = int(ep_str)
                        conn.execute(
                            "INSERT INTO wave_c_handback (exercise_id, exercise_epoch, payload_json) VALUES (?, ?, ?)",
                            (exercise_id, ep_int, json.dumps(recs, sort_keys=True)),
                        )
                        self._records_by_key[(exercise_id, ep_int)] = copy.deepcopy(recs)
                    conn.commit()
            else:
                for ep_str, recs in (epochs_map or {}).items():
                    self._records_by_key[(exercise_id, int(ep_str))] = copy.deepcopy(recs)

    def revoke_handback(
        self,
        *,
        envelope_id: str,
        payload: HandbackRevokePayload,
        actor_name: str,
        actor_user_id: str,
        actor_role: str,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
    ) -> dict[str, Any]:
        """Explicitly revoke an accepted Operations handback so PSSR evidence can be re-opened cleanly."""
        if payload.expected_epoch != exercise_epoch:
            raise RevisionConflictError(
                f"Stale exercise epoch {payload.expected_epoch}; active epoch is {exercise_epoch}"
            )
        with self._lock:
            recs = self._ensure_records(exercise_id, exercise_epoch)
            if envelope_id not in recs:
                raise KeyError(f"Unknown Unit 5A isolation envelope: {envelope_id}")
            candidate = copy.deepcopy(recs)
            rec = candidate[envelope_id]
            if int(rec["revision"]) != int(payload.expected_revision):
                raise RevisionConflictError(
                    f"Stale handback revision {payload.expected_revision}; active revision is {rec['revision']}"
                )
            if rec["pssr_status"] != "operations_handback_accepted":
                raise RevisionConflictError(
                    f"Cannot revoke handback for {envelope_id}; current status is {rec['pssr_status']!r}"
                )

            now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            rec["revision"] = int(rec["revision"]) + 1
            rec["pssr_status"] = "pssr_evidence_assembled"
            rec["pssr_label"] = (
                f"Operations handback revoked by {actor_name} ({actor_role}); awaiting fresh acceptance."
            )
            rec["operations_acceptance_signed_by"] = None
            rec["operations_acceptance_signer_user_id"] = None
            rec["operations_acceptance_signer_role"] = None
            rec["operations_acceptance_signed_at_utc"] = None
            rec["last_updated_by"] = f"{actor_name} ({actor_role})"
            rec["audit_transitions"].append(
                {
                    "transition": "operations_handback_revoked",
                    "revision": rec["revision"],
                    "pssr_status": rec["pssr_status"],
                    "actor_user_id": actor_user_id,
                    "actor_name": actor_name,
                    "actor_role": actor_role,
                    "reason": payload.revocation_reason,
                    "at_utc": now_utc,
                }
            )
            self._save_records(exercise_id, exercise_epoch, candidate)
            self._records_by_key[(exercise_id, exercise_epoch)] = candidate
            return copy.deepcopy(rec)

    def export_exercise_state(self, exercise_id: str) -> dict[str, Any]:
        """Export all persisted epoch handback records for `exercise_id` for paired backup."""
        with self._lock:
            out: dict[str, Any] = {}
            if self._state_db_path is not None:
                with sqlite3.connect(self._state_db_path) as conn:
                    rows = conn.execute(
                        "SELECT exercise_epoch, payload_json FROM wave_c_handback WHERE exercise_id = ? ORDER BY exercise_epoch",
                        (exercise_id,),
                    ).fetchall()
                for ep, blob in rows:
                    out[str(ep)] = json.loads(blob)
            for (ex_id, ep), recs in self._records_by_key.items():
                if ex_id == exercise_id:
                    out[str(ep)] = copy.deepcopy(recs)
            return out

    def import_exercise_state(self, exercise_id: str, epochs_map: dict[str, Any]) -> None:
        """Atomically replace persisted handback records for `exercise_id` (supports fresh restore & in-place rollback)."""
        with self._lock:
            stale_keys = [k for k in self._records_by_key if k[0] == exercise_id]
            for k in stale_keys:
                self._records_by_key.pop(k, None)
            if self._state_db_path is not None:
                with sqlite3.connect(self._state_db_path) as conn:
                    conn.execute("DELETE FROM wave_c_handback WHERE exercise_id = ?", (exercise_id,))
                    for ep_str, recs in (epochs_map or {}).items():
                        ep_int = int(ep_str)
                        conn.execute(
                            "INSERT INTO wave_c_handback (exercise_id, exercise_epoch, payload_json) VALUES (?, ?, ?)",
                            (exercise_id, ep_int, json.dumps(recs, sort_keys=True)),
                        )
                        self._records_by_key[(exercise_id, ep_int)] = copy.deepcopy(recs)
                    conn.commit()
            else:
                for ep_str, recs in (epochs_map or {}).items():
                    self._records_by_key[(exercise_id, int(ep_str))] = copy.deepcopy(recs)
