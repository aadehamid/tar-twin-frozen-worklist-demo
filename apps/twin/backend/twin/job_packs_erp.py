"""Slice B1: Versioned WorkPackageRevision, ERPNext/v2 ErpClient, Cold Eyes gates, and EPG contractor review lane."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from twin.asset_context import list_temporary_repairs
from twin.contracts import ConnectorEnvelope, DataMode, UpstreamV2BundleLoader
from twin.telemetry_iow import VALID_MONTH_LABELS, _parse_aware_utc

TAR_START_UTC_STR = "2028-05-01T06:00:00Z"
TAR_START_DT = datetime(2028, 5, 1, 6, 0, 0, tzinfo=timezone.utc)

ContractorAction = Literal["comment", "acknowledge_revision", "flag_field_constraint"]

_EQUIPMENT_STANDARDS: dict[str, list[str]] = {
    "reactor": ["API 510", "API RP 941 (HTHA)", "ASME PCC-1", "OSHA 29 CFR 1910.119(l)"],
    "exchanger": ["API 510", "TEMA Class R", "ASME PCC-1", "API RP 584"],
    "heater": ["API 560", "API 573", "ASME B31.3", "API RP 584"],
    "column": ["API 510", "API 579-1", "ASME PCC-1", "OSHA 29 CFR 1910.119(l)"],
    "compressor": ["API 617", "API 682", "ASME PCC-1"],
    "vessel": ["API 510", "API 580", "HOIS-RP-103"],
    "pump": ["API 610", "API 682"],
}


class ScopeEditPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edited_by: str = Field(min_length=2, max_length=120)
    change_summary: str = Field(min_length=3, max_length=500)


class CreateRevisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issued_by: str = Field(min_length=2, max_length=120)
    revision_note: str = Field(min_length=3, max_length=500)
    redline_summary: str | None = Field(default=None, max_length=500)


class ContractorReviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contractor_id: str = Field(min_length=3, max_length=40)
    action: ContractorAction
    note: str = Field(min_length=3, max_length=1000)


class ErpClient:
    """Dual-mode ERP client reading authenticated PPC observable `evidence/erp` API or verified `unit5a-v2/erp/`."""

    def __init__(
        self,
        *,
        data_dir: Path,
        live_ppc_url: str | None = None,
        ppc_session_token: str | None = None,
        ppc_role: str = "Planner",
        observable_reader: Any | None = None,
        http_timeout: float = 2.0,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.live_ppc_url = live_ppc_url.rstrip("/") if live_ppc_url else None
        self.ppc_session_token = (ppc_session_token or "").strip() or None
        self.ppc_role = (ppc_role or "Planner").strip()
        self._observable_reader = observable_reader
        self._http_timeout = http_timeout
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")

    def _try_fetch_live_erp(self, cutoff_ts: str) -> tuple[list[dict[str, Any]] | None, str | None, str | None]:
        """Attempt an authenticated scoped PPC observable read (`schema=evidence, unit_id=5A, dataset=erp`)."""
        if self._observable_reader is not None:
            if not self.ppc_session_token:
                return None, None, "Missing PPC_SESSION_TOKEN for ERP observable reader; fell back to unit5a-v2."
            try:
                raw = self._observable_reader.query(
                    session_token=self.ppc_session_token,
                    requested_role=self.ppc_role,
                    schema="evidence",
                    unit_id="5A",
                    dataset="erp",
                    as_of_utc=cutoff_ts,
                )
                if not isinstance(raw, list) or not all(isinstance(r, dict) and "_section" in r for r in raw):
                    return None, None, "ERP observable reader returned malformed records; fell back to unit5a-v2."
                return raw, "ppc_erpnext_observable_reader", None
            except Exception as exc:
                return None, None, f"ERP observable reader rejected/failed ({type(exc).__name__}); using unit5a-v2."

        if not self.live_ppc_url:
            return None, None, None
        if not self.ppc_session_token:
            return None, None, "Missing PPC_SESSION_TOKEN for live PPC ERP API; serving verified unit5a-v2 projection."

        try:
            resp = httpx.get(
                f"{self.live_ppc_url}/api/v1/observable/query",
                headers={"Authorization": f"Bearer {self.ppc_session_token}"},
                params={
                    "schema": "evidence",
                    "unit_id": "5A",
                    "dataset": "erp",
                    "requested_role": self.ppc_role,
                    "as_of_utc": cutoff_ts,
                },
                timeout=self._http_timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                records = data
            elif isinstance(data, dict):
                if (
                    data.get("schema") != "evidence"
                    or data.get("unit_id") != "5A"
                    or data.get("dataset") != "erp"
                    or not isinstance(data.get("records"), list)
                ):
                    return None, None, "Live PPC ERP envelope failed schema/unit/dataset validation."
                records = data["records"]
            else:
                return None, None, "Live PPC ERP endpoint returned malformed payload."
            if not all(isinstance(r, dict) and "_section" in r for r in records):
                return None, None, "Live PPC ERP records missing _section metadata."
            return records, "ppc_erpnext_v15_live", None
        except Exception as exc:
            return None, None, f"Live PPC ERP endpoint unavailable ({type(exc).__name__}); serving unit5a-v2 projection."

    def get_materials_readiness(self, *, as_of_month: str = "T-0") -> dict[str, Any]:
        """Return cutoff-accurate PO lifecycle states, long-lead feasibility, kitting, and substitutions."""
        if as_of_month not in VALID_MONTH_LABELS:
            raise ValueError(f"Invalid as_of_month {as_of_month!r}; expected one of {VALID_MONTH_LABELS}")

        ot_doc = self._v2_loader.ot
        erp_doc = self._v2_loader.erp
        timeline = ot_doc["timeline_months"]
        cutoff_idx = VALID_MONTH_LABELS.index(as_of_month)
        cutoff_ts = timeline[cutoff_idx]["timestamp_utc"]
        cutoff_dt = _parse_aware_utc(cutoff_ts)
        if cutoff_dt is None:
            raise ValueError(f"Corrupt cutoff timestamp: {cutoff_ts!r}")

        items_by_code = {it["item_code"]: copy.deepcopy(it) for it in erp_doc.get("items", [])}
        live_configured = bool(self.live_ppc_url or self._observable_reader is not None)
        live_records, live_source_system, live_err = self._try_fetch_live_erp(cutoff_ts)

        if live_records is not None:
            raw_pos = [r for r in live_records if r.get("_section") == "purchase_orders"]
            raw_subs = [r for r in live_records if r.get("_section") == "substitutions"]
            actual_mode: DataMode = "ppc_live"
            source_system = live_source_system or "ppc_erpnext_v15_live"
            live_status = "connected"
        else:
            raw_pos = erp_doc.get("purchase_orders", [])
            raw_subs = erp_doc.get("substitutions", [])
            actual_mode = "ppc_projection_v2"
            source_system = "ppc_unit5a_v2_erp_projection"
            live_status = "fallback_to_projection" if live_configured else "projection_configured"

        # Filter substitutions strictly by published_at_utc <= cutoff_dt
        visible_subs: list[dict[str, Any]] = []
        pending_tech_sub_pos: set[str] = set()
        for sub in raw_subs:
            pub_dt = _parse_aware_utc(sub.get("published_at_utc"))
            if pub_dt is None or pub_dt > cutoff_dt:
                continue
            is_tech = sub.get("kind") == "technical" or bool(sub.get("engineering_review_required"))
            routing_roles = (
                ["Lead Inspection Engineer", "Process Safety Lead"]
                if is_tech
                else ["Materials & Logistics Lead"]
            )
            enriched = copy.deepcopy(sub)
            enriched.pop("_section", None)
            enriched["routing_roles"] = routing_roles
            enriched["blocks_cold_eyes"] = is_tech and str(sub.get("metallurgy_signoff_status", "")).lower() != "approved"
            if enriched["blocks_cold_eyes"]:
                pending_tech_sub_pos.add(str(sub.get("po_number", "")))
            visible_subs.append(enriched)

        # Resolve each PO's status & kitting strictly from lifecycle_events with published_at_utc <= cutoff_dt
        weeks_until_tar = round((TAR_START_DT - cutoff_dt).total_seconds() / (7 * 86400), 1)
        resolved_pos: list[dict[str, Any]] = []
        for po in raw_pos:
            events = po.get("lifecycle_events", [])
            visible_events: list[tuple[datetime, dict[str, Any]]] = []
            for ev in events:
                ev_dt = _parse_aware_utc(ev.get("published_at_utc"))
                if ev_dt is not None and ev_dt <= cutoff_dt:
                    visible_events.append((ev_dt, copy.deepcopy(ev)))
            if not visible_events:
                continue
            visible_events.sort(key=lambda pair: pair[0])
            latest_ev = visible_events[-1][1]
            status_as_of = str(latest_ev["status"])
            kitting_as_of = str(latest_ev["kitting_status"])

            eta_dt = _parse_aware_utc(po.get("promised_eta_utc"))
            days_slack = int(round((TAR_START_DT - eta_dt).total_seconds() / 86400)) if eta_dt is not None else None
            item_meta = items_by_code.get(po["item_code"], {})

            if po["po_number"] in pending_tech_sub_pos or kitting_as_of == "Substitution Pending":
                feasibility = "pending_technical_substitution"
            elif status_as_of == "On Hand" and kitting_as_of == "Kitted":
                feasibility = "feasible_on_hand"
            elif (days_slack is not None and days_slack < 0) or status_as_of == "At Risk":
                feasibility = "critical_slip_past_tar_start"
            elif status_as_of == "In Transit":
                feasibility = "feasible_in_transit"
            else:
                feasibility = "ordered_tracking"

            resolved_pos.append(
                {
                    "po_number": po["po_number"],
                    "item_code": po["item_code"],
                    "item_name": item_meta.get("item_name", po["item_code"]),
                    "item_group": item_meta.get("item_group", "Unit 5A Material"),
                    "unit_cost_usd": float(item_meta.get("unit_cost_usd", 0.0)),
                    "equipment_tag": po["equipment_tag"],
                    "supplier": po["supplier"],
                    "warehouse": po["warehouse"],
                    "ordered_at_utc": po["ordered_at_utc"],
                    "promised_eta_utc": po["promised_eta_utc"],
                    "lead_time_weeks": int(po["lead_time_weeks"]),
                    "is_long_lead": int(po["lead_time_weeks"]) >= 40,
                    "days_slack_to_tar_start": days_slack,
                    "status": status_as_of,
                    "kitting_status": kitting_as_of,
                    "status_as_of_utc": latest_ev["published_at_utc"],
                    "feasibility_status": feasibility,
                }
            )

        resolved_pos.sort(
            key=lambda r: (
                r["days_slack_to_tar_start"] if r["days_slack_to_tar_start"] is not None else 99999,
                r["po_number"],
            )
        )

        envelope: ConnectorEnvelope = self._v2_loader.make_envelope(
            source_system=source_system,
            source_record_id=f"unit5a-erp-materials:{as_of_month}",
            source_updated_at=cutoff_ts,
            data_mode=actual_mode,
        )

        return {
            "unit_id": "5A",
            "site_code": "SITE-REF-A",
            "erp_system": erp_doc.get("erp_system", "ERPNext v15.58.0"),
            "as_of_month": as_of_month,
            "as_of_timestamp_utc": cutoff_ts,
            "tar_start_utc": TAR_START_UTC_STR,
            "weeks_until_tar_start": weeks_until_tar,
            "live_source_status": live_status,
            "live_source_error": live_err,
            "envelope": envelope.model_dump(),
            "summary": {
                "po_count": len(resolved_pos),
                "long_lead_po_count": sum(1 for p in resolved_pos if p["is_long_lead"]),
                "kitted_count": sum(1 for p in resolved_pos if p["kitting_status"] == "Kitted"),
                "at_risk_slip_count": sum(
                    1 for p in resolved_pos if p["feasibility_status"] == "critical_slip_past_tar_start"
                ),
                "pending_technical_substitution_count": sum(
                    1 for s in visible_subs if s["blocks_cold_eyes"]
                ),
            },
            "items": list(items_by_code.values()),
            "purchase_orders": resolved_pos,
            "substitutions": visible_subs,
        }


class JobPackRegistry:
    """Manages versioned immutable WorkPackageRevisions, role-owned Cold Eyes gates, and EPG contractor review lane."""

    def __init__(self, *, data_dir: Path, plant_store: Any, erp_client: ErpClient) -> None:
        self.data_dir = Path(data_dir)
        self.plant_store = plant_store
        self.erp_client = erp_client
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")
        self._lock = threading.Lock()
        self._packages_by_exercise: dict[str, dict[str, dict[str, Any]]] = {}

    def _compute_scope_fingerprint(self, equipment_tag: str, scope_edit_seq: int, scope_items: list[dict[str, Any]]) -> str:
        relevant = sorted(
            [
                {
                    "request_id": str(it.get("request_id") or it.get("id") or ""),
                    "title": str(it.get("title") or ""),
                    "hours": float(it.get("estimated_hours") or it.get("hours") or 0.0),
                    "status": str(it.get("status") or ""),
                }
                for it in scope_items
                if equipment_tag in {it.get("resolved_tag"), it.get("equipment_tag"), it.get("tag")}
            ],
            key=lambda x: x["request_id"],
        )
        raw = json.dumps({"tag": equipment_tag, "edit_seq": scope_edit_seq, "items": relevant}, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def _ensure_exercise_packages(self, exercise_id: str, scope_items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        if exercise_id in self._packages_by_exercise:
            return self._packages_by_exercise[exercise_id]
        target_specs = [
            ("WP-5A-R5102", "R-5102", "R-5102 Main Reactor Catalyst Reload & HTHA Inspection"),
            ("WP-5A-E5101B", "E-5101B", "E-5101B Feed/Effluent Bundle Replacement & Weld Overlay"),
            ("WP-5A-H5101", "H-5101", "H-5101 Charge Heater Decoke & P91 Radiant Coil Repair"),
            ("WP-5A-C5101", "C-5101", "C-5101 Product Stripper Top-6 Monel Tray Deck Replacement"),
            ("WP-5A-K5101", "K-5101", "K-5101 Recycle H2 Compressor Dry Gas Seal Cartridge Swap"),
            ("WP-5A-R5101", "R-5101", "R-5101 Guard Reactor Catalyst Screen & Quench Internals"),
            ("WP-5A-E5101A", "E-5101A", "E-5101A/C Feed/Effluent Exchanger Hydroblast & ASME PCC-1 Closure"),
            ("WP-5A-D5102", "D-5102", "D-5102 Cold HP Separator Boot Repair & Temporary-Repair Closure"),
        ]
        pkgs: dict[str, dict[str, Any]] = {}
        for pkg_id, eq_tag, title in target_specs:
            eq = self.plant_store.get_equipment(eq_tag) or {}
            eq_class = str(eq.get("equipment_class", "vessel"))
            area = str(eq.get("area", "510-B"))
            fp = self._compute_scope_fingerprint(eq_tag, 0, scope_items)
            rev1 = {
                "revision_id": f"{pkg_id}-REV1",
                "revision_number": 1,
                "issued_at_utc": "2028-02-01T00:00:00Z",
                "issued_by": "Lead Inspection Engineer",
                "scope_fingerprint": fp,
                "status": "current",
                "revision_note": "Initial frozen-list engineering job pack baseline.",
                "redlines": [
                    {
                        "redline_id": f"RL-{eq_tag}-01",
                        "sheet": str(eq.get("sheet", "U5A-PID-001")),
                        "summary": f"Marked positive isolation blind points and NDE weld zones for {eq_tag}.",
                    }
                ],
            }
            pkgs[pkg_id] = {
                "package_id": pkg_id,
                "equipment_tag": eq_tag,
                "equipment_class": eq_class,
                "area": area,
                "sheet": str(eq.get("sheet", "")),
                "title": title,
                "standards": list(_EQUIPMENT_STANDARDS.get(eq_class, ["API 510", "ASME PCC-1"])),
                "scope_edit_seq": 0,
                "scope_edits": [],
                "revisions": [rev1],
                "contractor_reviews": [],
            }
        self._packages_by_exercise[exercise_id] = pkgs
        return pkgs

    def _authority_map(self) -> dict[str, dict[str, Any]]:
        people = self._v2_loader.people
        return {a["role"]: a for a in people.get("authorities", [])}

    def _contractor_map(self) -> dict[str, dict[str, Any]]:
        people = self._v2_loader.people
        return {c["contractor_id"]: c for c in people.get("contractors", [])}

    def _build_package_view(
        self,
        pkg: dict[str, Any],
        *,
        erp_snap: dict[str, Any],
        scope_items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        eq_tag = pkg["equipment_tag"]
        auths = self._authority_map()
        live_fp = self._compute_scope_fingerprint(eq_tag, pkg["scope_edit_seq"], scope_items)
        revs = copy.deepcopy(pkg["revisions"])
        current_rev = revs[-1]
        # Automatic staleness whenever live scope fingerprint drifts from current revision (via live sync OR scope edit)
        is_stale = current_rev["scope_fingerprint"] != live_fp
        if is_stale:
            current_rev["stale"] = True
            current_rev["status"] = "stale_scope_changed"
        else:
            current_rev["stale"] = False

        pkg_pos = [p for p in erp_snap["purchase_orders"] if p["equipment_tag"] == eq_tag]
        pkg_subs = [s for s in erp_snap["substitutions"] if s["equipment_tag"] == eq_tag]
        active_trs = [
            r
            for r in list_temporary_repairs(scope_items)
            if eq_tag in {r.get("tag"), r.get("parent_equipment")}
        ]

        tech_sub_blocked = any(s["blocks_cold_eyes"] for s in pkg_subs)
        mat_slip_blocked = any(p["feasibility_status"] == "critical_slip_past_tar_start" for p in pkg_pos)
        mat_all_kitted = bool(pkg_pos) and all(p["kitting_status"] == "Kitted" for p in pkg_pos)

        # Four independent role-owned Cold Eyes gates (NEVER collapsed into a single green score)
        eng_status = "blocked" if (is_stale or tech_sub_blocked) else "ready_for_signoff"
        eng_reason = (
            "Work package revision is stale after scope edit; issue a new immutable revision."
            if is_stale
            else (
                "Pending technical metallurgy substitution requires Lead Inspection Engineer sign-off."
                if tech_sub_blocked
                else "Engineering basis, standards, and redlines attached; awaiting named role sign-off."
            )
        )

        if mat_slip_blocked:
            mat_status = "blocked"
            mat_reason = "Long-lead PO promised ETA slips past May 1, 2028 turnaround start window."
        elif tech_sub_blocked:
            mat_status = "blocked"
            mat_reason = "Material kitting held pending technical metallurgy substitution disposition."
        elif mat_all_kitted:
            mat_status = "ready_for_signoff"
            mat_reason = "Required turnaround materials received on hand and kitted in warehouse/laydown."
        elif pkg_pos:
            mat_status = "in_progress"
            mat_reason = "POs ordered or in transit; tracking toward laydown yard kitting milestone."
        else:
            mat_status = "ready_for_signoff"
            mat_reason = "Standard maintenance stock materials only; no long-lead PO blockers."

        ops_status = "pending_field_verification"
        ops_reason = (
            "Graph-derived candidate isolation envelope available; requires Area Operations Authority "
            "field LOTO and blind-list verification prior to execution."
        )

        if active_trs or tech_sub_blocked:
            saf_status = "blocked"
            saf_reason = (
                "Open temporary repair or technical metallurgy change triggers OSHA 29 CFR 1910.119(l) MOC closure "
                "prior to Process Safety Lead clearance."
            )
        else:
            saf_status = "ready_for_signoff"
            saf_reason = "No open temporary repair or metallurgy MOC blocker detected; awaiting Process Safety Lead check."

        gates = [
            {
                "gate_id": "engineering_basis",
                "gate_name": "Engineering basis & revision",
                "owner_role": "Lead Inspection Engineer",
                "owner_name": auths.get("Lead Inspection Engineer", {}).get("display_name", "Lead Inspection Engineer"),
                "status": eng_status,
                "reason": eng_reason,
            },
            {
                "gate_id": "materials_kitting",
                "gate_name": "Materials & long-lead kitting",
                "owner_role": "Materials & Logistics Lead",
                "owner_name": auths.get("Materials & Logistics Lead", {}).get("display_name", "Materials & Logistics Lead"),
                "status": mat_status,
                "reason": mat_reason,
            },
            {
                "gate_id": "operations_isolation",
                "gate_name": "Operations isolation & LOTO",
                "owner_role": "Area Operations Authority",
                "owner_name": auths.get("Area Operations Authority", {}).get("display_name", "Area Operations Authority"),
                "status": ops_status,
                "reason": ops_reason,
            },
            {
                "gate_id": "safety_moc",
                "gate_name": "Process safety & MOC",
                "owner_role": "Process Safety Lead",
                "owner_name": auths.get("Process Safety Lead", {}).get("display_name", "Process Safety Lead"),
                "status": saf_status,
                "reason": saf_reason,
            },
        ]

        eligible_contractors = [
            {
                "contractor_id": c["contractor_id"],
                "name": c["name"],
                "disciplines": list(c["disciplines"]),
                "allowed_actions": list(c["allowed_actions"]),
            }
            for c in self._v2_loader.people.get("contractors", [])
            if pkg["area"] in c.get("assigned_areas", [])
        ]

        return {
            "package_id": pkg["package_id"],
            "equipment_tag": eq_tag,
            "equipment_class": pkg["equipment_class"],
            "area": pkg["area"],
            "sheet": pkg["sheet"],
            "title": pkg["title"],
            "standards": list(pkg["standards"]),
            "current_revision": current_rev,
            "revision_history": revs,
            "scope_edits": copy.deepcopy(pkg["scope_edits"]),
            "materials": pkg_pos,
            "substitutions": pkg_subs,
            "active_temporary_repairs": active_trs,
            "cold_eyes_gates": gates,
            "eligible_contractors": eligible_contractors,
            "contractor_reviews": copy.deepcopy(pkg["contractor_reviews"]),
        }

    def list_packages(
        self,
        *,
        exercise_id: str = "EX-DEMO",
        as_of_month: str = "T-0",
        scope_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        erp_snap = self.erp_client.get_materials_readiness(as_of_month=as_of_month)
        items = scope_items or []
        with self._lock:
            pkgs = self._ensure_exercise_packages(exercise_id, items)
            packages = [
                self._build_package_view(pkg, erp_snap=erp_snap, scope_items=items)
                for pkg in pkgs.values()
            ]
        return {
            "unit_id": "5A",
            "exercise_id": exercise_id,
            "as_of_month": as_of_month,
            "readiness_policy_note": (
                "Cold Eyes readiness is tracked across four independent named role gates; "
                "this view intentionally omits any single collapsed green readiness score."
            ),
            "erp_readiness": erp_snap,
            "contractors": copy.deepcopy(self._v2_loader.people.get("contractors", [])),
            "authorities": copy.deepcopy(self._v2_loader.people.get("authorities", [])),
            "packages": packages,
        }

    def record_scope_edit(
        self,
        *,
        package_id: str,
        payload: ScopeEditPayload,
        exercise_id: str = "EX-DEMO",
        as_of_month: str = "T-0",
        scope_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        items = scope_items or []
        with self._lock:
            pkgs = self._ensure_exercise_packages(exercise_id, items)
            pkg = pkgs.get(package_id)
            if pkg is None:
                raise KeyError(f"Unknown work package: {package_id}")
            pkg["scope_edit_seq"] += 1
            pkg["scope_edits"].append(
                {
                    "edit_seq": pkg["scope_edit_seq"],
                    "edited_by": payload.edited_by,
                    "change_summary": payload.change_summary,
                    "recorded_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
            snap = copy.deepcopy(pkg)
        erp_snap = self.erp_client.get_materials_readiness(as_of_month=as_of_month)
        return self._build_package_view(snap, erp_snap=erp_snap, scope_items=items)

    def create_revision(
        self,
        *,
        package_id: str,
        payload: CreateRevisionPayload,
        exercise_id: str = "EX-DEMO",
        as_of_month: str = "T-0",
        scope_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        items = scope_items or []
        with self._lock:
            pkgs = self._ensure_exercise_packages(exercise_id, items)
            pkg = pkgs.get(package_id)
            if pkg is None:
                raise KeyError(f"Unknown work package: {package_id}")
            for prev in pkg["revisions"]:
                prev["status"] = "superseded"
            next_num = len(pkg["revisions"]) + 1
            fp = self._compute_scope_fingerprint(pkg["equipment_tag"], pkg["scope_edit_seq"], items)
            prior_redlines = copy.deepcopy(pkg["revisions"][-1]["redlines"])
            if payload.redline_summary:
                prior_redlines.append(
                    {
                        "redline_id": f"RL-{pkg['equipment_tag']}-{next_num:02d}",
                        "sheet": pkg["sheet"] or "U5A-PID-001",
                        "summary": payload.redline_summary,
                    }
                )
            pkg["revisions"].append(
                {
                    "revision_id": f"{package_id}-REV{next_num}",
                    "revision_number": next_num,
                    "issued_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "issued_by": payload.issued_by,
                    "scope_fingerprint": fp,
                    "status": "current",
                    "revision_note": payload.revision_note,
                    "redlines": prior_redlines,
                }
            )
            snap = copy.deepcopy(pkg)
        erp_snap = self.erp_client.get_materials_readiness(as_of_month=as_of_month)
        return self._build_package_view(snap, erp_snap=erp_snap, scope_items=items)

    def add_contractor_review(
        self,
        *,
        package_id: str,
        payload: ContractorReviewPayload,
        exercise_id: str = "EX-DEMO",
        as_of_month: str = "T-0",
        scope_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        contractors = self._contractor_map()
        contractor = contractors.get(payload.contractor_id)
        if contractor is None:
            raise KeyError(f"Unknown EPG contractor_id: {payload.contractor_id}")
        items = scope_items or []
        with self._lock:
            pkgs = self._ensure_exercise_packages(exercise_id, items)
            pkg = pkgs.get(package_id)
            if pkg is None:
                raise KeyError(f"Unknown work package: {package_id}")
            if pkg["area"] not in contractor.get("assigned_areas", []):
                raise PermissionError(
                    f"Contractor {payload.contractor_id} is assigned to {contractor.get('assigned_areas')}, "
                    f"not package area {pkg['area']}"
                )
            if payload.action not in contractor.get("allowed_actions", []):
                raise PermissionError(
                    f"Action {payload.action!r} is not permitted for contractor role {contractor.get('review_lane_role')}"
                )
            current_rev_id = pkg["revisions"][-1]["revision_id"]
            pkg["contractor_reviews"].append(
                {
                    "review_id": f"CR-{package_id}-{len(pkg['contractor_reviews']) + 1:03d}",
                    "contractor_id": payload.contractor_id,
                    "contractor_name": contractor["name"],
                    "review_lane_role": contractor["review_lane_role"],
                    "revision_id": current_rev_id,
                    "action": payload.action,
                    "note": payload.note,
                    "recorded_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
            snap = copy.deepcopy(pkg)
        erp_snap = self.erp_client.get_materials_readiness(as_of_month=as_of_month)
        return self._build_package_view(snap, erp_snap=erp_snap, scope_items=items)
